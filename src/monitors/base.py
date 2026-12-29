"""监控任务基类 - 提供可扩展的监控框架"""

import asyncio
import logging
from abc import ABC, abstractmethod

import aiohttp
from aiohttp import ClientSession

from src.core.http import anonymous_session, platform_trace
from src.jobs.task_outcome import TaskResult
from src.push_channel.manager import UnifiedPushManager, build_push_manager
from src.services.notifications import current_change, flush_standalone
from src.settings.config import AppConfig
from src.storage.cookie_cache import get_cookie_cache
from src.storage.database import AsyncDatabase

cookie_cache = get_cookie_cache()


class CookieExpiredError(Exception):
    """Cookie 失效异常，由各平台监控在检测到需重新登录时抛出。"""

    pass


class BaseMonitor(ABC):
    """监控任务基类 - 所有监控任务都应该继承此类"""

    def __init__(self, config: AppConfig, session: ClientSession | None = None):
        """
        初始化监控器

        Args:
            config: 应用配置
            session: 可选的HTTP会话（用于共享连接）
        """
        self.config = config
        self.session = session
        self._own_session = False
        self._anonymous: dict[str, tuple[ClientSession, bool]] = {}
        self.db: AsyncDatabase | None = None
        self.push: UnifiedPushManager | None = None
        self.logger = logging.getLogger(self.__class__.__name__)

    async def _get_session(self) -> ClientSession:
        """获取或创建HTTP会话"""
        if self.session is None:
            self.session = aiohttp.ClientSession(
                trace_configs=[platform_trace()],
                timeout=aiohttp.ClientTimeout(
                    total=getattr(self.config, f"{self.platform_name}_request_timeout_seconds", 10)
                ),
            )
            self._own_session = True
        return self.session

    def media_session(self) -> ClientSession:
        if "media" not in self._anonymous:
            self._anonymous["media"] = anonymous_session("media")
        return self._anonymous["media"][0]

    async def initialize(self):
        """初始化数据库和推送服务"""
        self.db = AsyncDatabase()
        await self.db.initialize()

        # 初始化推送通道，按任务配置的通道名称过滤
        self.push = await build_push_manager(
            self.config.push_channel_list,
            None,
            self.logger,
            channel_names=self.push_channel_names,
        )
        if self.push is None:
            self.logger.warning("未配置任何推送通道，推送功能将不可用")

    async def run_targets(
        self, targets: list[str], concurrency: int, process, *, unresolved: int = 0
    ) -> TaskResult:
        """单轮目标去重。固定数量的协程消费迭代器，避免为大列表创建等量任务。"""
        ids = list(dict.fromkeys(targets))
        pending = iter(ids)
        results = []

        async def worker():
            for target in pending:
                try:
                    results.append(await process(target))
                except Exception as exc:
                    self.logger.warning(
                        "%s 处理目标 %s 失败 (%s)", self.monitor_name, target, type(exc).__name__
                    )
                    results.append(False)

        async with asyncio.TaskGroup() as group:
            for _ in range(min(concurrency, len(ids))):
                group.create_task(worker())
        return TaskResult.targets(results, unresolved=unresolved)

    async def read_targets(self, sql: str, key: str, targets) -> list[tuple]:
        """表和列来自平台常量，仅将目标作为绑定参数。"""
        ids = list(dict.fromkeys(targets))
        rows = []
        for start in range(0, len(ids), 500):
            params = {f"id{i}": value for i, value in enumerate(ids[start : start + 500])}
            placeholders = ",".join(f":{name}" for name in params)
            rows.extend(
                await self.db.execute_query(f"{sql} WHERE {key} IN ({placeholders})", params)
            )
        return rows

    async def save_snapshot(self, sql: str, params: dict) -> None:
        change = current_change.get()
        if change and change.destinations:
            if change.sql:
                raise RuntimeError("单次变化包含多个快照写入")
            change.sql, change.params = sql, params
        else:
            write = (
                self.db.execute_insert
                if sql.lstrip().upper().startswith("INSERT")
                else self.db.execute_update
            )
            if not await write(sql, params):
                raise RuntimeError("监控快照保存失败")

    async def send_push_news(self, **kwargs) -> None:
        """发送推送消息；未配置推送通道时静默跳过。"""
        change = current_change.get()
        if change and change.sql:
            change.enqueue(kwargs)
            return
        if self.push:
            result = await self.push.send_news(**kwargs)
            if result and result.get("errors"):
                raise RuntimeError("通知发送失败")

    def skip_if_no_targets(self, targets: list[str] | None, target_label: str) -> bool:
        """监控目标列表为空时记录警告；返回 True 表示应跳过后续执行。"""
        if targets:
            return False
        self.logger.warning("%s 没有配置%s，跳过本次执行", self.monitor_name, target_label)
        return True

    async def close(self):
        """关闭资源"""
        for session, owned in self._anonymous.values():
            if owned:
                await session.close()
        self._anonymous.clear()
        if self.db:
            await self.db.close()
        if self.push:
            await self.push.close()
        if self._own_session and self.session:
            await self.session.close()

    @abstractmethod
    async def run(self):
        """
        运行监控任务 - 子类必须实现此方法

        此方法应该包含监控的核心逻辑
        """
        pass

    @property
    @abstractmethod
    def monitor_name(self) -> str:
        """
        监控器名称 - 用于日志和标识

        Returns:
            监控器名称，如 "虎牙直播监控"、"微博监控"
        """
        pass

    @property
    @abstractmethod
    def platform_name(self) -> str:
        """
        平台名称 - 用于Cookie缓存标识

        Returns:
            平台名称，如 "huya"、"weibo"
        """
        pass

    @property
    def push_channel_names(self) -> list[str] | None:
        """
        推送通道名称列表 - 用于过滤要使用的推送通道

        子类应重写此属性以返回任务配置中的 push_channels 列表。
        返回 None 或空列表时使用所有已配置的通道。

        Returns:
            推送通道名称列表，如 ["企业微信机器人", "Telegram机器人"]
        """
        return None

    async def handle_cookie_expired(self, error: CookieExpiredError) -> None:
        """
        处理Cookie过期 - 统一处理逻辑，子类可重写以自定义行为

        Args:
            error: Cookie过期异常
        """
        platform = self.platform_name

        # 如果Cookie已经被标记为过期，跳过重复处理（避免并发任务产生大量重复日志）
        if not cookie_cache.is_valid(platform):
            self.logger.debug("Cookie已标记为过期，跳过重复处理: %s", error)
            return

        # 首次检测到Cookie失效，记录日志并标记
        self.logger.error("检测到Cookie失效: %s", error)
        await cookie_cache.mark_expired(platform)

        # 只有在未发送过提醒时才发送
        if not cookie_cache.is_notified(platform):
            await self.push_cookie_expired_notification()
            await cookie_cache.mark_notified(platform)

    async def mark_cookie_valid(self) -> None:
        """标记Cookie为有效状态"""
        platform = self.platform_name
        if not cookie_cache.is_valid(platform):
            await cookie_cache.mark_valid(platform)
            self.logger.info("%s Cookie已恢复有效", self.monitor_name)

    async def push_cookie_expired_notification(self) -> None:
        """
        发送Cookie失效提醒 - 子类应重写此方法以提供平台特定的通知内容

        默认实现为空，子类应提供具体的通知标题、描述和链接
        """
        if not self.push:
            self.logger.warning("推送服务未初始化，无法发送Cookie失效提醒")
            return

        # 默认实现，子类应重写
        self.logger.warning("%s Cookie失效提醒未实现", self.monitor_name)

    async def __aenter__(self):
        """异步上下文管理器入口"""
        try:
            await self.initialize()
            return self
        except BaseException:
            await self.close()
            raise

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """异步上下文管理器出口"""
        try:
            await flush_standalone(self)
        finally:
            await self.close()
