import asyncio
from functools import partial

from aiohttp import ClientSession

from src.jobs.task_outcome import TASK_SKIPPED, TaskResult
from src.monitors.base import BaseMonitor, CookieExpiredError
from src.services.media import MediaBudget, retries
from src.services.notifications import snapshot
from src.settings.config import AppConfig, get_config
from src.storage.database import AsyncDatabase

from .client import WeiboClient
from .cookie import WeiboCookie
from .diff import WeiboDiff
from .media import WeiboMedia
from .models import (
    WEIBO_CONTENT_SEGMENTS_INDEX,
    WEIBO_CONTENT_TYPE_INDEX,
    WEIBO_TAGS_INDEX,
    WEIBO_VIDEO_COVER_INDEX,
    WeiboSnapshot,
)
from .notification import WeiboNotification
from .parser import WeiboParser
from .repository import INSERT_SQL, UPDATE_SQL, WeiboRepository


class WeiboMonitor(
    WeiboClient,
    WeiboParser,
    WeiboDiff,
    WeiboMedia,
    WeiboRepository,
    WeiboNotification,
    WeiboCookie,
    BaseMonitor,
):
    async def read_config(self):
        return await asyncio.to_thread(get_config, reload=False)

    def __init__(self, config: AppConfig, session: ClientSession | None = None):
        super().__init__(config, session)
        self.weibo_config = config.get_weibo_config()
        self.old_data_dict: dict[str, WeiboSnapshot] = {}
        self._is_first_time: bool = False  # 标记是否是首次创建数据库
        self.media = MediaBudget(config.weibo_media_budget_mb)
        self._profiles = set()
        self._cookie_cycle_lock = asyncio.Lock()
        self._cookiecloud_recovery_attempted = False
        self._cookiecloud_recovery_ok = False
        self._cookie_expired_handled = False

    async def close(self):
        if self._profiles:
            await asyncio.wait(self._profiles, timeout=2)
            for task in self._profiles:
                task.cancel()
            await asyncio.gather(*self._profiles, return_exceptions=True)
        await super().close()

    async def initialize(self):
        """初始化数据库和推送服务"""
        await super().initialize()
        # 加载旧数据
        await self.load_old_info()

    async def _save_new_media(self, data):
        # 优先取得通知封面，慢下载留给下一轮的媒体补偿。
        try:
            async with asyncio.timeout(8):
                await self._save_post_images(data)
                await self._save_retweeted_images(data)
                await self._save_video_cover(data)
                await self._save_retweeted_video_cover(data)
        except (TimeoutError, OSError) as exc:
            self.logger.warning("媒体未完整保存 (%s)，继续处理动态", type(exc).__name__)

    @classmethod
    async def _recover_media(cls, data, old_info, budget):
        config = get_config()
        uid = data["UID"]
        if (
            not config.weibo_enable
            or not config.weibo_uids
            or uid not in config.get_weibo_config().uids
        ):
            return
        worker = cls(config)
        worker.media = budget
        try:
            async with AsyncDatabase() as db:
                rows = await db.execute_query(
                    "SELECT mid,转发微博 FROM weibo WHERE UID=:UID", {"UID": uid}
                )
                if not rows or rows[0] != (data["mid"], data["转发微博"]):
                    return
                before = (data["图片"], data["转发微博"], data["视频封面"])
                for check, save in worker._repair_steps():
                    if check(data, old_info):
                        await save(data, keep_existing=True)
                if before != (data["图片"], data["转发微博"], data["视频封面"]):
                    data["previous_repost"] = before[1]
                    if not await db.execute_update(
                        "UPDATE weibo SET 图片=:图片,转发微博=:转发微博,视频封面=:视频封面 "
                        "WHERE UID=:UID AND mid=:mid AND 转发微博=:previous_repost",
                        data,
                    ):
                        raise RuntimeError("微博媒体补偿写入失败")
        finally:
            await worker.close()

    def _repair_steps(self):
        return (
            (self._needs_post_image_retry, self._save_post_images),
            (self._needs_retweeted_image_retry, self._save_retweeted_images),
            (self._needs_video_cover_retry, self._save_video_cover),
            (self._needs_retweeted_video_cover_retry, self._save_retweeted_video_cover),
        )

    @snapshot
    async def process_user(self, uid: str):
        """处理单个用户"""
        old_info = self.old_data_dict.get(uid)
        old_mid = str(old_info[7]) if old_info and len(old_info) > 7 else None
        try:
            new_data = await self._get_info_for_process(uid, old_mid)
            # 成功获取数据，如果之前被标记为过期，现在标记为有效
            await self.mark_cookie_valid()
        except CookieExpiredError as e:
            # Cookie失效：handle_cookie_expired 会先尝试 CookieCloud 恢复
            await self.handle_cookie_expired(e)
            from src.storage.cookie_cache import get_cookie_cache

            if get_cookie_cache().is_valid(self.platform_name):
                try:
                    new_data = await self._get_info_for_process(uid, old_mid)
                    await self.mark_cookie_valid()
                except CookieExpiredError as retry_error:
                    await BaseMonitor.handle_cookie_expired(self, retry_error)
                    return False
                except Exception as retry_exc:
                    self.logger.error(f"获取用户 {uid} 数据失败: {retry_exc}")
                    return False
            else:
                return False
        except Exception as e:
            self.logger.error(f"获取用户 {uid} 数据失败: {e}")
            return False

        from src.core.weibo_dates import _parse_weibo_created_at

        published = _parse_weibo_created_at(new_data.get("文本"))
        new_data["published_at"] = published.timestamp() if published else 0
        new_data.setdefault("转发微博", "{}")
        new_data.setdefault("正文结构", "[]")
        new_data.setdefault("标签", "[]")
        new_data.setdefault("内容类型", "text")
        new_data.setdefault("视频封面", "")
        new_data.setdefault("_retweeted_pic_url_candidates", [])
        new_data.setdefault("_video_cover_url_candidates", [])
        new_data.setdefault("_retweeted_video_cover_url_candidates", [])
        new_data.setdefault("_retweeted_long_text_fetched", False)

        if old_info:
            diff = self.check_info(new_data, old_info)

            if diff == 0:
                if self._is_stale_status_snapshot(new_data, old_info):
                    return True

                old_retweeted_status = old_info[9] if len(old_info) > 9 else "{}"
                text_changed = not self._texts_equivalent(
                    new_data["文本"], old_info[6] if len(old_info) > 6 else ""
                )
                retweeted_changed = not self._retweeted_statuses_equivalent(
                    new_data.get("转发微博"),
                    old_retweeted_status,
                )
                old_segments = (
                    old_info[WEIBO_CONTENT_SEGMENTS_INDEX]
                    if len(old_info) > WEIBO_CONTENT_SEGMENTS_INDEX
                    else "[]"
                )
                old_tags = old_info[WEIBO_TAGS_INDEX] if len(old_info) > WEIBO_TAGS_INDEX else "[]"
                old_content_type = (
                    old_info[WEIBO_CONTENT_TYPE_INDEX]
                    if len(old_info) > WEIBO_CONTENT_TYPE_INDEX
                    else "text"
                )
                metadata_changed = any(
                    [
                        self._dump_rich_text_segments(
                            self._parse_rich_text_segments(new_data.get("正文结构"))
                        )
                        != self._dump_rich_text_segments(
                            self._parse_rich_text_segments(old_segments)
                        ),
                        self._dump_weibo_tags(new_data.get("标签"))
                        != self._dump_weibo_tags(old_tags),
                        str(new_data.get("内容类型") or "text") != str(old_content_type or "text"),
                    ]
                )
                should_push_long_text = (
                    text_changed and self._is_long_text_backfill(new_data, old_info)
                ) or (
                    retweeted_changed
                    and self._is_retweeted_long_text_backfill(
                        new_data,
                        old_retweeted_status,
                    )
                )
                should_update_db = text_changed or retweeted_changed or metadata_changed
                if len(old_info) > 8:
                    new_data["图片"] = old_info[8]
                if len(old_info) > WEIBO_VIDEO_COVER_INDEX:
                    new_data["视频封面"] = old_info[WEIBO_VIDEO_COVER_INDEX]
                if should_update_db:
                    await retries.cancel(uid)
                if retweeted_changed:
                    new_retweeted = self._parse_retweeted_status(new_data.get("转发微博"))
                    old_retweeted = self._parse_retweeted_status(old_retweeted_status)
                    if (
                        new_retweeted
                        and old_retweeted
                        and self._sanitize_path_part(new_retweeted.get("mid") or "0")
                        == self._sanitize_path_part(old_retweeted.get("mid") or "0")
                    ):
                        new_retweeted["images"] = old_retweeted.get("images") or []
                        new_retweeted["video_cover"] = old_retweeted.get("video_cover") or ""
                        new_data["转发微博"] = self._dump_retweeted_status(new_retweeted)
                    await self._save_retweeted_images(new_data, keep_existing=True)
                    await self._save_retweeted_video_cover(new_data, keep_existing=True)
                else:
                    new_data["转发微博"] = old_retweeted_status

                missing = [
                    save for check, save in self._repair_steps() if check(new_data, old_info)
                ]
                if missing and not should_update_db:
                    fields = (
                        "UID",
                        "用户名",
                        "mid",
                        "图片",
                        "转发微博",
                        "视频封面",
                        "_pic_url_candidates",
                        "_retweeted_pic_url_candidates",
                        "_video_cover_url_candidates",
                        "_retweeted_video_cover_url_candidates",
                    )
                    payload = {key: new_data.get(key) for key in fields}
                    if retries.submit(
                        uid, partial(self._recover_media, payload, old_info, self.media)
                    ):
                        return True
                for save in missing:
                    before = (new_data["图片"], new_data["转发微博"], new_data["视频封面"])
                    await save(new_data, keep_existing=True)
                    should_update_db |= before != (
                        new_data["图片"],
                        new_data["转发微博"],
                        new_data["视频封面"],
                    )

                if should_update_db:
                    sql = UPDATE_SQL
                    updated = await self.save_snapshot(sql, new_data)
                    if not updated:
                        self.logger.error("%s 微博数据补偿写入数据库失败", new_data["用户名"])
                        return False
                    else:
                        self.old_data_dict[uid] = self._data_to_old_info_tuple(new_data)
                        if should_push_long_text:
                            self.logger.info("%s 微博长文本已补全并写入数据库", new_data["用户名"])
                            await self.push_notification(
                                new_data, 1, notification_reason="long_text_backfill"
                            )
                self.logger.debug(f"{new_data['用户名']} 最近在摸鱼🐟")
            else:
                await retries.cancel(uid)
                await self._save_new_media(new_data)

                # 更新数据
                sql = UPDATE_SQL
                updated = await self.save_snapshot(sql, new_data)
                if not updated:
                    self.logger.error("更新 %s 微博数据失败，跳过推送", new_data["用户名"])
                    return False

                posts_to_push: list[dict] = []
                if diff > 0:
                    posts_to_push = self._get_posts_to_push(new_data, diff)
                    push_count = len(posts_to_push)
                    if push_count == diff:
                        self.logger.info(f"{new_data['用户名']} 发布了{push_count}条微博😍")
                    else:
                        self.logger.info(
                            "%s 微博数增加 %d，本次识别到 %d 条新微博",
                            new_data["用户名"],
                            diff,
                            push_count,
                        )
                else:
                    self.logger.info(f"{new_data['用户名']} 删除了{abs(diff)}条微博😞")

                self.old_data_dict[uid] = self._data_to_old_info_tuple(new_data)

                if diff > 0:
                    if len(posts_to_push) > 1:
                        self.logger.info(
                            "%s 本次检测到 %d 条新微博，将逐条推送",
                            new_data["用户名"],
                            len(posts_to_push),
                        )
                    for post_data in posts_to_push:
                        await self.push_notification(post_data, 1)
                else:
                    await self.push_notification(new_data, diff)
        else:
            await retries.cancel(uid)
            await self._save_new_media(new_data)

            # 新用户插入
            sql = INSERT_SQL
            inserted = await self.save_snapshot(sql, new_data)
            if not inserted:
                self.logger.error("插入 %s 微博数据失败，跳过推送", new_data["用户名"])
                return False

            if self._is_first_time:
                self.logger.info(f"{new_data['用户名']} 新收录（首次创建数据库，跳过推送）")
            else:
                self.logger.info(f"{new_data['用户名']} 发布了新微博😍 (新收录)")
                await self.push_notification(new_data, 1)

            self.old_data_dict[uid] = self._data_to_old_info_tuple(new_data)
        return True

    @property
    def platform_name(self) -> str:
        """平台名称"""
        return "weibo"

    @property
    def push_channel_names(self) -> list[str] | None:
        """推送通道名称列表"""
        channels = getattr(self.config, "weibo_push_channels", None)
        return channels if channels else None

    async def run(self) -> TaskResult:
        """运行监控"""
        # 热重载：重新加载config.yml文件中的配置（如果文件被修改）
        old_cookie = self.weibo_config.cookie
        new_config = await self.read_config()
        self.config = new_config
        self.weibo_config = new_config.get_weibo_config()
        new_cookie = self.weibo_config.cookie

        # 检测Cookie是否变化
        if old_cookie != new_cookie:
            self.logger.info(
                f"检测到Cookie已更新，使用新的Cookie (旧Cookie长度: {len(old_cookie)}, 新Cookie长度: {len(new_cookie)})"
            )
            # Cookie更新后，重置过期状态和提醒状态
            # mark_valid会自动重置notified标志
            await self.mark_cookie_valid(source="配置更新")
            # 如果session已存在，更新headers中的Cookie
            if self.session is not None:
                self.session.headers["Cookie"] = new_cookie
                self.logger.debug("已更新session headers中的Cookie")
        else:
            self.logger.debug(f"Cookie未变化 (长度: {len(old_cookie)})")

        self.logger.debug("开始执行 %s", self.monitor_name)

        # 在执行任务前检查Cookie状态
        # 如果标记为无效，尝试验证一次（可能Cookie已恢复但缓存未更新）
        from src.storage.cookie_cache import get_cookie_cache

        cookie_cache = get_cookie_cache()
        if not cookie_cache.is_valid(self.platform_name):
            self.logger.warning(f"{self.monitor_name} Cookie标记为过期，尝试验证...")
            async with self._cookie_cycle_lock:
                recovered = await self._try_cookiecloud_recovery()
            if recovered:
                self.logger.info("CookieCloud 已在过期校验阶段恢复微博 Cookie")
            # 尝试获取前几个用户的数据来验证Cookie是否真的无效（改进：不因单个用户失败就跳过所有）
            elif self.weibo_config.uids:
                verification_success = False
                verification_errors = 0
                max_verification_attempts = min(3, len(self.weibo_config.uids))  # 最多尝试3个用户

                for i in range(max_verification_attempts):
                    try:
                        test_uid = self.weibo_config.uids[i]
                        await self.get_info(test_uid)
                        # 如果成功获取数据，说明Cookie实际有效，恢复状态
                        await self.mark_cookie_valid(source="过期状态验证")
                        self.logger.info("Cookie验证成功，已恢复有效状态")
                        verification_success = True
                        break
                    except CookieExpiredError:
                        verification_errors += 1
                        # 如果所有验证都失败，才跳过执行
                        if verification_errors >= max_verification_attempts:
                            async with self._cookie_cycle_lock:
                                recovered_after_verify = await self._try_cookiecloud_recovery()
                            if recovered_after_verify:
                                verification_success = True
                                break
                            self.logger.warning(
                                "%s Cookie验证失败（已尝试%d个用户），跳过本次执行",
                                self.monitor_name,
                                verification_errors,
                            )
                            return TaskResult.targets([], unresolved=len(self.weibo_config.uids))
                    except Exception as e:
                        self.logger.debug(
                            "Cookie验证时发生错误（用户%s）: %s，继续尝试",
                            self.weibo_config.uids[i],
                            e,
                        )
                        verification_errors += 1
                        if verification_errors >= max_verification_attempts:
                            self.logger.warning(
                                "%s Cookie验证失败（已尝试%d个用户），跳过本次执行",
                                self.monitor_name,
                                verification_errors,
                            )
                            return TaskResult.targets([], unresolved=len(self.weibo_config.uids))

                if not verification_success:
                    self.logger.warning("%s Cookie验证未成功，跳过本次执行", self.monitor_name)
                    return TaskResult.targets([], unresolved=len(self.weibo_config.uids))
            else:
                self.logger.warning("%s 无用户ID，跳过本次执行", self.monitor_name)
                return TASK_SKIPPED
        return await self.run_targets(
            self.weibo_config.uids, self.weibo_config.concurrency, self.process_user
        )

    @property
    def monitor_name(self) -> str:
        """监控器名称"""
        return "微博监控🖼️  🖼️  🖼️"
