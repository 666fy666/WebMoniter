"""仅连接 CI 内全新、无业务表的本机 MySQL 测试库。"""

import asyncio
import os
import socket
import tempfile
from pathlib import Path

from src.settings.config import AppConfig
from src.storage import database as db
from src.storage.mysql_backend import (
    MySQLSettings,
    close_mysql_pool,
    create_mysql_pool,
    mysql_query,
    mysql_update,
)


async def main():
    config = AppConfig(
        mysql_enabled=True,
        mysql_user="wm_ci",
        mysql_password=os.environ["WM_CI_MYSQL_PASSWORD"],
        mysql_database="wm_ci_only",
        mysql_host="127.0.0.1",
        mysql_port=int(os.environ["WM_CI_MYSQL_PORT"]),
    )
    pool = await create_mysql_pool(MySQLSettings.from_config(config))
    try:
        if await mysql_query(pool, "SHOW TABLES"):
            raise RuntimeError("需要空的临时测试库")
        with tempfile.TemporaryDirectory() as temp:
            db.DB_PATH = Path(temp) / "test.db"
            try:
                status = await db.reconfigure_database(config)
                assert status["active_backend"] == "mysql", status
                async with db.AsyncDatabase() as store:
                    event = dict(
                        event_id="event",
                        channel="demo",
                        target="1",
                        payload="{}",
                        platform="douyu",
                        due=1,
                    )
                    assert await store.execute_update(
                        "INSERT INTO douyu(room,name) VALUES (:room,:name)",
                        {"room": "1", "name": "before"},
                        notifications=(event,),
                    )
                    reads = await asyncio.gather(
                        *(store.execute_query("SELECT name FROM douyu") for _ in range(8))
                    )
                    assert all(row == [("before",)] for row in reads)
                    assert await mysql_query(pool, "SELECT event_id FROM notification_outbox") == [
                        ("event",)
                    ]
                    await mysql_update(pool, "UPDATE douyu SET name='external' WHERE room='1'")
                    assert await db.calibrate_sqlite_mirror()
                    assert await db._sqlite_query(store._conn, "SELECT name FROM douyu") == [
                        ("external",)
                    ]
                    await mysql_update(pool, "DELETE FROM douyu")
                    assert await db.calibrate_sqlite_mirror()
                    assert not await db._sqlite_query(store._conn, "SELECT name FROM douyu")
                    # 已绑定但未监听的本机端口，验证真实连接拒绝后的回退和回放。
                    with socket.socket() as unavailable:
                        unavailable.bind(("127.0.0.1", 0))
                        offline = config.model_copy(
                            update={
                                "mysql_port": unavailable.getsockname()[1],
                                "mysql_connect_timeout": 1,
                            }
                        )
                        status = await db.reconfigure_database(offline, force=True)
                        assert (
                            status["active_backend"] == "sqlite"
                            and status["sync_state"] == "fallback"
                        )
                    assert await store.execute_insert(
                        "INSERT INTO douyu(room,name) VALUES (:room,:name)",
                        {"room": "2", "name": "offline"},
                    )
                    assert (await db.reconfigure_database(config, force=True))[
                        "active_backend"
                    ] == "mysql"
                    assert await mysql_query(pool, "SELECT name FROM douyu") == [("offline",)]
                    assert not await db._load_outbox(store._conn)
            finally:
                await db.close_shared_connection()
    finally:
        await close_mysql_pool(pool)


if __name__ == "__main__":
    asyncio.run(main())
