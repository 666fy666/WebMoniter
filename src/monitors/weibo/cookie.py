from src.monitors.base import CookieExpiredError
from src.push_channel.rich_text import RichText


class WeiboCookie:
    async def mark_cookie_valid(
        self,
        *,
        source: str = "监控验证",
        cookie_updated: bool = False,
        sub_rotated: bool | None = None,
    ) -> None:
        """标记微博 Cookie 有效；仅在 expired -> valid 时发送恢复通知。"""
        from src.storage.cookie_cache import get_cookie_cache
        from src.tasks.weibo_cookie_notify import notify_weibo_cookie_transition

        cache = get_cookie_cache()
        was_expired = not cache.is_valid(self.platform_name)
        if was_expired:
            await notify_weibo_cookie_transition(
                self.config,
                source=source,
                cookie_updated=cookie_updated,
                sub_rotated=sub_rotated,
                push=self.push,
            )
            if cache.is_valid(self.platform_name):
                self.logger.info("%s Cookie已恢复有效", self.monitor_name)
            return
        if cookie_updated:
            await notify_weibo_cookie_transition(
                self.config,
                source=source,
                cookie_updated=True,
                sub_rotated=sub_rotated,
                push=self.push,
                mark_valid=False,
            )

    async def _reload_cookie_after_recovery(
        self,
        result: object | None = None,
        *,
        previous_cookie: str = "",
        source: str = "CookieCloud 按需恢复",
    ) -> None:
        """CookieCloud 写回后热重载监控 Cookie，并恢复有效状态。"""
        from src.tasks.weibo_cookie_notify import notify_after_cookiecloud_sync

        new_config = await self.read_config()
        self.config = new_config
        self.weibo_config = new_config.get_weibo_config()
        if self.session is not None:
            self.session.headers["Cookie"] = self.weibo_config.cookie
        if result is None:
            await self.mark_cookie_valid(source=source)
            return
        await notify_after_cookiecloud_sync(
            self.config,
            result,
            source=source,
            previous_cookie=previous_cookie,
            push=self.push,
        )
        from src.storage.cookie_cache import get_cookie_cache

        if get_cookie_cache().is_valid(self.platform_name):
            self.logger.info("%s Cookie已恢复有效", self.monitor_name)

    async def _try_cookiecloud_recovery(self) -> bool:
        """登录失效时按需从 CookieCloud 恢复；同一监控周期内只执行一次。"""
        from src.core.cookiecloud import cookiecloud_ready
        from src.tasks.weibo_cookie_sync import try_recover_weibo_cookie_from_cookiecloud

        if self._cookiecloud_recovery_attempted:
            return self._cookiecloud_recovery_ok
        if not cookiecloud_ready(self.config):
            self._cookiecloud_recovery_attempted = True
            self._cookiecloud_recovery_ok = False
            return False
        previous_cookie = str(self.weibo_config.cookie or "")
        result = await try_recover_weibo_cookie_from_cookiecloud(self.config, reason="Cookie 失效")
        self._cookiecloud_recovery_attempted = True
        if not result.success:
            if result.skipped_cooldown:
                self.logger.info("CookieCloud 按需恢复冷却中，继续按原流程处理失效 Cookie")
            else:
                self.logger.warning("CookieCloud 按需恢复失败：%s", result.error)
            self._cookiecloud_recovery_ok = False
            return False
        await self._reload_cookie_after_recovery(result, previous_cookie=previous_cookie)
        self._cookiecloud_recovery_ok = True
        self.logger.info("CookieCloud 已恢复微博 Cookie，跳过本次失效告警")
        return True

    async def handle_cookie_expired(self, error: CookieExpiredError) -> None:
        """先尝试 CookieCloud 恢复，失败后再走统一过期告警。"""
        async with self._cookie_cycle_lock:
            if self._cookiecloud_recovery_ok or self._cookie_expired_handled:
                return
            if await self._try_cookiecloud_recovery():
                return
            await super().handle_cookie_expired(error)
            self._cookie_expired_handled = True

    async def push_cookie_expired_notification(self) -> bool:
        """发送Cookie失效提醒"""
        if not self.push:
            self.logger.warning("推送服务未初始化，无法发送Cookie失效提醒")
            return False

        try:
            await self.send_push_news(
                title="🍪 微博 Cookie 失效啦",
                description=RichText.text(
                    "微博的登录状态悄悄过期啦～\n\n"
                    "请重新登录并更新 config.yml 里的微博 Cookie，监控就能继续工作啦。"
                ),
                picurl="https://cn.bing.com/th?id=OHR.DubrovnikHarbor_ZH-CN8590217905_1920x1080.jpg",
                to_url="https://weibo.com/login.php",
                btntxt="前往登录",
                extend_data={"hide_visible_jump_url": True},
            )
            self.logger.info("已发送Cookie失效提醒")
            return True
        except Exception as e:
            self.logger.error(f"发送Cookie失效提醒失败: {e}")
            return False
