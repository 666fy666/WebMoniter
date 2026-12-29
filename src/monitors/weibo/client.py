import asyncio
import re
from urllib.parse import unquote

import aiohttp
from aiohttp import ClientSession, ClientTimeout

from src.core.http import create_certifi_connector
from src.core.weibo_http import WEIBO_DESKTOP_USER_AGENT
from src.monitors.base import CookieExpiredError
from src.observability.metrics import http_trace
from src.push_channel.rich_text import RichText


class WeiboClient:
    async def _get_session(self) -> ClientSession:
        """获取或创建session"""
        if self.session is None:
            self.session = aiohttp.ClientSession(
                trace_configs=[http_trace()],
                headers={
                    "User-Agent": WEIBO_DESKTOP_USER_AGENT,
                    "Accept": "application/json, text/plain, */*",
                    "Referer": "https://www.weibo.com/",
                    "Cookie": self.weibo_config.cookie,
                    "X-Requested-With": "XMLHttpRequest",
                },
                timeout=ClientTimeout(total=self.config.weibo_request_timeout_seconds),
                connector=create_certifi_connector(),
                cookie_jar=aiohttp.DummyCookieJar(),
            )
            self._own_session = True
        else:
            # 如果session已存在，更新Cookie（用于热重载）
            self.session.headers["Cookie"] = self.weibo_config.cookie
        return self.session

    async def _refresh_post_pic_url_candidates(self, uid: str, mid: str) -> list[list[str]]:
        """重新请求微博列表，刷新当前 mid 的临时图片链接。"""
        if not uid or not mid or mid == "0":
            return []

        try:
            session = await self._get_session()
            url = f"https://www.weibo.com/ajax/statuses/mymblog?uid={uid}&page=1&feature=0"
            async with session.get(url) as resp:
                resp.raise_for_status()
                result = await resp.json()

            if result.get("ok") == -100:
                self.logger.warning("刷新微博正文图片链接失败：微博 Cookie 已失效")
                return []

            wb_list = result.get("data", {}).get("list", [])
            for item in wb_list:
                if str(item.get("mid") or "") != str(mid):
                    continue
                return self._extract_pic_url_candidates(
                    item.get("pic_ids", []),
                    item.get("pic_infos", {}),
                    item.get("pics", []),
                    item.get("mix_media_info", {}),
                )
        except Exception as e:
            self.logger.debug("刷新微博正文图片链接失败（已忽略）: %s", e)

        return []

    async def _refresh_retweeted_pic_url_candidates(
        self, uid: str, mid: str, retweeted_mid: str
    ) -> list[list[str]]:
        """重新请求微博列表，刷新被转发微博图片的临时链接。"""
        if not uid or not mid or mid == "0" or not retweeted_mid or retweeted_mid == "0":
            return []

        try:
            session = await self._get_session()
            url = f"https://www.weibo.com/ajax/statuses/mymblog?uid={uid}&page=1&feature=0"
            async with session.get(url) as resp:
                resp.raise_for_status()
                result = await resp.json()

            if result.get("ok") == -100:
                self.logger.warning("刷新被转发微博图片链接失败：微博 Cookie 已失效")
                return []

            wb_list = result.get("data", {}).get("list", [])
            for item in wb_list:
                if str(item.get("mid") or "") != str(mid):
                    continue
                retweeted_status = item.get("retweeted_status")
                if not isinstance(retweeted_status, dict):
                    return []
                if str(retweeted_status.get("mid") or "") != str(retweeted_mid):
                    return []
                return self._extract_pic_url_candidates(
                    retweeted_status.get("pic_ids", []),
                    retweeted_status.get("pic_infos", {}),
                    retweeted_status.get("pics", []),
                    retweeted_status.get("mix_media_info", {}),
                )
        except Exception as e:
            self.logger.debug("刷新被转发微博图片链接失败（已忽略）: %s", e)

        return []

    def _get_weibo_xsrf_token(self) -> str:
        """从微博 Cookie 中提取 XSRF-TOKEN，用于部分 ajax 接口。"""
        match = re.search(r"(?:^|;\s*)XSRF-TOKEN=([^;]+)", self.weibo_config.cookie or "")
        return unquote(match.group(1)) if match else ""

    async def _fetch_mobile_long_text_rich(self, status: dict) -> RichText | None:
        """使用移动端详情接口作为桌面 longtext 的非鉴权降级。"""
        status_id = status.get("mid") or status.get("id")
        if not status_id:
            self.logger.debug("微博长文本缺少 mid/id，无法使用移动端详情降级")
            return None
        try:
            session = await self._get_session()
            async with session.get(
                "https://m.weibo.cn/statuses/extend",
                params={"id": str(status_id)},
                headers={
                    "Referer": f"https://m.weibo.cn/detail/{status_id}",
                    "MWeibo-Pwa": "1",
                    "X-Requested-With": "XMLHttpRequest",
                },
            ) as resp:
                resp.raise_for_status()
                result = await resp.json()

            if result.get("ok") == -100:
                raise CookieExpiredError("微博Cookie已失效，需要重新登录")
            if result.get("ok") != 1:
                self.logger.debug("微博移动端长文本接口未成功: %s", status_id)
                return None
            content = self._rich_text_from_long_text_data(result.get("data"))
            return content or None
        except CookieExpiredError:
            raise
        except Exception as e:
            self.logger.debug("微博移动端长文本降级失败（id=%s）: %s", status_id, e)
            return None

    async def _fetch_long_text_rich(self, status: dict) -> RichText | None:
        """补取完整正文；桌面端优先，移动端用于非鉴权降级。"""
        if not self._is_long_text_status(status):
            return None

        long_text_id = status.get("mblogid")
        if long_text_id:
            try:
                session = await self._get_session()
                headers: dict[str, str] = {}
                xsrf_token = self._get_weibo_xsrf_token()
                if xsrf_token:
                    headers["X-XSRF-TOKEN"] = xsrf_token

                async with session.get(
                    "https://www.weibo.com/ajax/statuses/longtext",
                    params={"id": str(long_text_id)},
                    headers=headers or None,
                ) as resp:
                    resp.raise_for_status()
                    result = await resp.json()

                if result.get("ok") == -100:
                    raise CookieExpiredError("微博Cookie已失效，需要重新登录")
                content = self._rich_text_from_long_text_data(result.get("data"))
                if content:
                    return content
                self.logger.debug("微博桌面长文本接口未返回正文: %s", long_text_id)
            except CookieExpiredError:
                raise
            except Exception as e:
                self.logger.debug("微博桌面长文本接口失败（id=%s）: %s", long_text_id, e)
        else:
            self.logger.debug("微博列表项标记为长文本但缺少 mblogid，尝试移动端详情")

        return await self._fetch_mobile_long_text_rich(status)

    async def _fetch_long_text_content(self, status: dict) -> str | None:
        """兼容旧调用，返回不显示实际 URL 的完整正文纯文本。"""
        content = await self._fetch_long_text_rich(status)
        return content.plain_text() if content else None

    async def get_info(self, uid: str, old_mid: str | None = None) -> dict:
        """获取微博信息"""
        session = await self._get_session()
        info_url = f"https://www.weibo.com/ajax/profile/info?uid={uid}"
        con_url = f"https://www.weibo.com/ajax/statuses/mymblog?uid={uid}&page=1&feature=0"

        # 并发请求两个接口
        async with session.get(info_url) as info_resp, session.get(con_url) as con_resp:
            info_resp.raise_for_status()
            con_resp.raise_for_status()

            res_info = await info_resp.json()
            res_list = await con_resp.json()

            # 检测cookie是否失效
            if res_info.get("ok") == -100 or res_list.get("ok") == -100:
                raise CookieExpiredError("微博Cookie已失效，需要重新登录")

        # 解析用户信息
        user_info = res_info["data"]["user"]

        # 在链接仍然有效时，尝试将头像图片保存到本地 data/weibo/<用户名>/ 目录
        if len(self._profiles) < 8 and self._own_session:
            task = asyncio.create_task(self._save_user_images(user_info))
            self._profiles.add(task)
            task.add_done_callback(self._profiles.discard)
        else:
            await self._save_user_images(user_info)

        verified_reason = user_info.get("verified_reason", "人气博主")
        user_description = (
            user_info["description"] if user_info["description"] else "peace and love"
        )
        data = {
            "UID": user_info["idstr"],
            "用户名": user_info["screen_name"],
            "认证信息": verified_reason,
            "简介": user_description,
            "粉丝数": user_info["followers_count_str"],
            "微博数": str(user_info["statuses_count"]),
        }

        # 解析最新微博内容
        wb_list = res_list["data"]["list"]
        if not wb_list:
            data["文本"] = "无内容"
            data["mid"] = "0"
            data["图片"] = "[]"
            data["转发微博"] = "{}"
            data["正文结构"] = "[]"
            data["标签"] = "[]"
            data["内容类型"] = "text"
            data["视频封面"] = ""
            data["_candidate_new_posts"] = []
            data["_old_mid_found"] = False
            return data

        statuses = self._get_timeline_statuses(wb_list)
        if not statuses:
            data["文本"] = "无内容"
            data["mid"] = "0"
            data["图片"] = "[]"
            data["转发微博"] = "{}"
            data["正文结构"] = "[]"
            data["标签"] = "[]"
            data["内容类型"] = "text"
            data["视频封面"] = ""
            data["_candidate_new_posts"] = []
            data["_old_mid_found"] = False
            return data

        candidate_statuses, old_mid_found = self._collect_candidate_new_statuses(statuses, old_mid)
        parsed_by_mid: dict[str, dict] = {}

        async def parse_status(status: dict) -> dict:
            cache_key = str(status.get("mid") or id(status))
            if cache_key not in parsed_by_mid:
                parsed_by_mid[cache_key] = await self._build_status_data(data, status)
            return parsed_by_mid[cache_key]

        latest_data = await parse_status(statuses[0])
        candidate_posts = [await parse_status(status) for status in candidate_statuses]
        latest_data["_candidate_new_posts"] = candidate_posts
        latest_data["_old_mid_found"] = old_mid_found

        return latest_data

    async def _get_info_for_process(self, uid: str, old_mid: str | None = None) -> dict:
        """获取用户信息；兼容测试或扩展中旧签名的 get_info monkeypatch。"""
        if not old_mid:
            return await self.get_info(uid)
        try:
            return await self.get_info(uid, old_mid=old_mid)
        except TypeError as e:
            if "old_mid" not in str(e) or "unexpected keyword" not in str(e):
                raise
            return await self.get_info(uid)
