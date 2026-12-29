"""本机隔离 API 基准，使用 python -m scripts.api_benchmark 运行。"""

import argparse
import asyncio
import json
import os
import secrets
import socket
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir
from pathlib import Path

import httpx
import psutil

from scripts.container_benchmark import distribution
from scripts.ui_test_server import prepare_runtime

PATHS = ("overview", "tasks", "data/weibo?page_size=50", "logs", "data/weibo?page_size=200")


def load(port: int, rounds: int):
    url = f"http://127.0.0.1:{port}/api/v1/"
    clients = [httpx.Client(base_url=url, trust_env=False, timeout=15) for _ in range(3)]

    def visitor(client):
        samples = {path: [] for path in PATHS}
        for _ in range(rounds):
            for path in PATHS:
                start = time.perf_counter()
                client.get(path).raise_for_status()
                samples[path].append((time.perf_counter() - start) * 1000)
        return samples

    try:
        for client in clients:
            token = client.get("session").raise_for_status().json()["csrf_token"]
            client.post(
                "login",
                headers={"X-CSRF-Token": token},
                json={"username": "admin", "password": os.environ["WEBMONITER_ADMIN_PASSWORD"]},
            ).raise_for_status()
            for path in PATHS:
                client.get(path).raise_for_status()
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(visitor, clients))
        duration = time.perf_counter() - started
        return {
            "requests": rounds * 3 * len(PATHS),
            "qps": round(rounds * 3 * len(PATHS) / duration, 2),
            "routes": {path: distribution(t for r in results for t in r[path]) for path in PATHS},
            "avatar_cache": clients[0].get("metrics").raise_for_status().json()["avatar_cache"],
        }
    finally:
        for client in clients:
            client.close()


async def benchmark(rounds: int):
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    from src.jobs import lifecycle
    from src.jobs.scheduler import TaskScheduler
    from src.settings.config import get_config, use_published_config
    from src.storage import database
    from src.web.app import create_web_app

    app = create_web_app()
    config = get_config()
    use_published_config(True)
    scheduler = app.state.scheduler = TaskScheduler(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = lifecycle.build_uvicorn_server(app, host="127.0.0.1", port=port)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("基准服务未启动")
                await asyncio.sleep(0.01)
            await database.reconfigure_database(config)
            db = await database._ensure_shared_connection()
            await db.executemany(
                "INSERT INTO weibo(UID,用户名,文本,published_at) VALUES(?,?,?,?)",
                [(str(i), f"User{i}", f"Sample post {i}", i) for i in range(200)],
            )
            await db.commit()
            lifecycle._add_interval_jobs(scheduler, config)
            lifecycle._add_cron_jobs(scheduler, config)
            scheduler.scheduler.start(paused=True)
            lifecycle._pause_monitors_disabled_in_config(scheduler, config)
            lifecycle._pause_tasks_disabled_in_config(scheduler, config)
            proc = psutil.Process()
            proc.cpu_percent()
            peak = proc.memory_info().rss
            with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
                future = asyncio.get_running_loop().run_in_executor(pool, load, port, rounds)
                while not future.done():
                    peak = max(peak, proc.memory_info().rss)
                    await asyncio.sleep(0.02)
                result = await future
            result.update(server_cpu_percent=proc.cpu_percent(), sampled_peak_rss_bytes=peak)
            print(json.dumps(result, indent=2))
        finally:
            if scheduler.scheduler.running:
                scheduler.shutdown(wait=False)
            server.should_exit = True
            await task
            await database.close_shared_connection()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=334)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    with tempfile.TemporaryDirectory(prefix="wm-bench-") as directory, chdir(directory):
        prepare_runtime(Path(directory))
        os.environ["WEBMONITER_ADMIN_PASSWORD"] = secrets.token_urlsafe(24)
        from src.core.runtime import run_async_app

        run_async_app(benchmark(args.rounds))
