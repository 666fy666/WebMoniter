import re
from datetime import datetime
from pathlib import Path

from src.push_channel.rich_text import RichText, RichTextBuilder, RichTextSegment
from src.services.media import media_io
from src.settings.config import is_in_quiet_hours


class WeiboNotification:
    def _has_wecom_apps_channel(self) -> bool:
        """检查是否有企业微信应用推送通道"""
        if not self.push:
            return False
        # 检查 UnifiedPushManager 中是否有企业微信应用推送通道
        for channel in getattr(self.push, "push_channels", []):
            if channel.type == "wecom_apps":
                return True
        return False

    @staticmethod
    def _without_visible_urls(value: object) -> str:
        """兼容旧数据：任何裸露 URL 在推送可见文本中都只显示统一标题。"""
        return re.sub(
            r"(?:https?:)?//[^\s<>'\"\]\[）)]+",
            "网页链接",
            str(value or ""),
            flags=re.IGNORECASE,
        )

    def _get_push_content(self, data: dict) -> RichText:
        """读取主微博正文；新数据保留链接，旧数据安全降级为标题文本。"""
        rich = data.get("_content_rich_text")
        if not isinstance(rich, RichText):
            rich = self._parse_rich_text_segments(data.get("正文结构"))
        if not rich:
            body = self._extract_status_body_from_display_text(data.get("文本", ""))
            rich = RichText.text(body)
        return self._apply_url_struct_fallback(rich, data.get("_url_struct"))

    def _get_retweeted_push_content(self, retweeted: dict) -> RichText:
        rich = self._parse_rich_text_segments(retweeted.get("content_segments"))
        if not rich:
            rich = RichText.text(retweeted.get("text", ""))
        return self._apply_url_struct_fallback(rich, [])

    def _strip_push_tags(self, content: RichText, tags: list[str]) -> RichText:
        """从推送正文移除已单独展示的话题，保留链接片段与其原有顺序。"""
        clean_tags = [tag.strip() for tag in tags if str(tag or "").strip()]
        if not content or not clean_tags:
            return content

        pattern = re.compile(
            "|".join(
                rf"#{re.escape(tag)}#" for tag in sorted(set(clean_tags), key=len, reverse=True)
            )
        )
        segments: list[RichTextSegment] = []
        for segment in content.segments:
            text = pattern.sub("", segment.text)
            text = re.sub(r"[ \t]{2,}", " ", text)
            text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
            if text:
                segments.append(RichTextSegment(text, segment.url, segment.image_url))
        return self._normalize_rich_text(RichText(segments))

    def _append_push_profile(self, builder: RichTextBuilder, data: dict) -> None:
        verified = self._without_visible_urls(data.get("认证信息")).strip()
        intro = self._without_visible_urls(data.get("简介")).strip()
        if verified:
            builder.text(f"\n\n✨ 认证：{verified}")
        if intro:
            builder.text(f"\n🌱 简介：{intro}")

    def _build_description_for_channel(
        self,
        channel,
        data: dict,
        diff: int = 1,
        notification_reason: str = "status",
    ) -> RichText:
        """构建不暴露实际网址的结构化推送正文。"""
        del channel  # 渲染格式由 UnifiedPushManager 根据通道统一选择。
        builder = RichTextBuilder()
        username = self._without_visible_urls(data.get("用户名") or "这位博主")

        if diff < 0:
            builder.text(f"🍃 看起来 {username} 收起了 {abs(diff)} 条微博，先悄悄记下来啦～")
            self._append_push_profile(builder, data)
            return builder.build()

        retweeted = self._parse_retweeted_status(data.get("转发微博"))
        content = self._get_push_content(data)
        tags = self._parse_weibo_tags(data.get("标签"))
        content = self._strip_push_tags(content, tags)
        if retweeted:
            repost_text = self._normalize_weibo_text_for_compare(content.plain_text())
            if repost_text in {"转发微博", "转发"}:
                repost_text = ""
            if repost_text:
                builder.text("💬 转发时说：\n　　").rich(content)
            else:
                builder.text("💬 悄悄转发，没有留下文字～")
            if tags:
                visible_tags = " ".join(f"#{self._without_visible_urls(tag)}#" for tag in tags)
                builder.text(f"\n🏷️ {visible_tags}")

            builder.text(
                "\n\n────────\n"
                f"🌷 原微博来自 @{self._without_visible_urls(retweeted.get('user_name') or '未知用户')}\n"
            )
            original_tags = self._parse_weibo_tags(retweeted.get("tags"))
            original = self._strip_push_tags(
                self._get_retweeted_push_content(retweeted),
                original_tags,
            )
            original_images = retweeted.get("images") or []
            original_image_count = max(
                len(original_images),
                len(data.get("_retweeted_pic_url_candidates") or []),
            )
            original_type = retweeted.get("content_type") or "text"
            if retweeted.get("source_unavailable"):
                builder.text("这条原微博暂时看不到啦～")
            elif original:
                builder.text("　　").rich(original)
            elif original_image_count:
                builder.text(f"原微博没有写正文，留下了 {original_image_count} 张图片～")
            else:
                builder.text("原微博没有留下正文～")

            if original_type == "video" or retweeted.get("video_cover"):
                builder.text("\n🎬 原微博带了一个视频，点“阅读全文”就能看～")
            if original_image_count:
                builder.text(f"\n🖼️ 原微博有 {original_image_count} 张图片")
            if original_tags:
                visible_tags = " ".join(
                    f"#{self._without_visible_urls(tag)}#" for tag in original_tags
                )
                builder.text(f"\n🏷️ {visible_tags}")
        else:
            if notification_reason == "long_text_backfill":
                builder.text("📝 正文已经补完整啦：\n")
            elif content:
                builder.text("💬 Ta说：\n")
            if content:
                builder.text("　　").rich(content)
            elif data.get("内容类型") == "video":
                builder.text("🎬 新视频已经准备好啦，点“阅读全文”就能看～")
            else:
                builder.text("这条微博没有留下正文～")

            image_count = max(
                len(self._parse_post_image_urls(data.get("图片"))),
                len(data.get("_pic_url_candidates") or []),
            )
            if image_count:
                builder.text(f"\n🖼️ * {image_count}")
            if tags:
                visible_tags = " ".join(f"#{self._without_visible_urls(tag)}#" for tag in tags)
                builder.text(f"\n🏷️ {visible_tags}")

        self._append_push_profile(builder, data)
        return builder.build()

    def _build_push_title(
        self,
        data: dict,
        diff: int,
        notification_reason: str = "status",
    ) -> str:
        username = self._without_visible_urls(data.get("用户名") or "这位博主")
        if notification_reason == "long_text_backfill":
            return f"📝 {username} 的微博正文补充完整啦"
        if diff < 0:
            return f"🍃 {username} 悄悄收起了 {abs(diff)} 条微博"
        content_type = str(data.get("内容类型") or "").strip().lower()
        titles = {
            "repost": f"✨ {username} 转发了一条微博～",
            "video": f"🎬 {username} 分享了一条新视频～",
            "image": f"🖼️ {username} 发来一条新图文～",
            "text": f"💬 {username} 发了条微博～",
        }
        return titles.get(content_type, f"🌟 {username} 有一条新微博～")

    def _public_weibo_image_url(self, image_path: Path) -> str:
        """将微博本地图片路径转换为配置的公开地址。"""
        base_url = (self.config.base_url or "").rstrip("/")
        if not base_url:
            return ""
        try:
            relative = image_path.resolve().relative_to(self._get_weibo_data_dir().resolve())
        except ValueError:
            return ""
        return f"{base_url}{self._build_weibo_img_url(*relative.parts)}"

    def _select_push_cover(self, data: dict) -> tuple[str, Path | None]:
        """按当前视频、原微博视频、主页封面顺序选择推送封面。"""
        retweeted = self._parse_retweeted_status(data.get("转发微博"))
        sources = [
            (
                data.get("视频封面"),
                data.get("_video_cover_url_candidates") or [],
            ),
            (
                retweeted.get("video_cover") if retweeted else "",
                data.get("_retweeted_video_cover_url_candidates") or [],
            ),
        ]
        has_base_url = bool((self.config.base_url or "").strip())
        for stored_url, remote_candidates in sources:
            local_path = self._get_local_post_image_path(str(stored_url or ""))
            if local_path and (not local_path.is_file() or local_path.stat().st_size <= 0):
                local_path = None
            if has_base_url and local_path:
                return self._public_weibo_image_url(local_path), local_path
            if not has_base_url:
                remote_url = next(
                    (
                        safe_url
                        for candidate in remote_candidates
                        if (safe_url := self._safe_weibo_link_url(candidate))
                    ),
                    "",
                )
                if local_path or remote_url:
                    return remote_url, local_path

        safe_username = self._sanitize_username(data.get("用户名", "unknown_user"))
        profile_cover = self._get_weibo_data_dir() / safe_username / "cover_image_phone.jpg"
        if profile_cover.is_file() and profile_cover.stat().st_size > 0:
            return self._public_weibo_image_url(profile_cover), profile_cover
        return "", None

    async def push_notification(
        self,
        data: dict,
        diff: int,
        notification_reason: str = "status",
    ):
        """发送推送通知"""
        # 检查是否在免打扰时段内
        if is_in_quiet_hours(self.config):
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            action = "发布" if diff > 0 else "删除"
            count = abs(diff)
            self.logger.info(
                f"[免打扰时段] {data['用户名']} {action}了{count}条weibo（{timestamp}），已跳过推送"
            )
            return

        if not self.push and not self.config.push_channel_list:
            return

        retweeted = self._parse_retweeted_status(data.get("转发微博"))
        action = "发布" if diff > 0 else "删除"
        count = abs(diff)

        # 为方案一/方案二准备封面图信息：
        # - 方案一：如果配置了 base_url，则优先构造对外可访问的封面图 URL 供大部分通道使用；
        # - 方案二：同时将本地路径通过 extend_data.local_pic_path 传给支持本地上传的通道（如 Telegram）。
        # 同时，为 Bark 等通道准备头像 icon（extend_data.avatar_url）。
        cover_pic_url = ""
        local_pic_path: Path | None = None
        avatar_url = None
        wecom_pic_url = None
        try:
            safe_username = self._sanitize_username(data.get("用户名", "unknown_user"))
            user_dir = self._get_weibo_data_dir() / safe_username
            cover_pic_url, local_pic_path = self._select_push_cover(data)
            if local_pic_path and self._has_wecom_apps_channel():
                wecom_path = local_pic_path.with_name(f"{local_pic_path.stem}_wecom.jpg")
                if await media_io(self._resize_cover_for_wecom, local_pic_path, wecom_path):
                    wecom_pic_url = self._public_weibo_image_url(wecom_path)

            # 头像（用于 Bark icon）
            profile_path = user_dir / "profile_image.jpg"
            if profile_path.is_file():
                avatar_url = self._public_weibo_image_url(profile_path) or None
        except Exception as e:
            self.logger.debug("构造本地封面图路径失败（已忽略）: %s", e)

        try:
            extend_data: dict = {"hide_visible_jump_url": True}
            # 将本地封面图路径传递给支持本地上传图片的通道
            if local_pic_path:
                extend_data["local_pic_path"] = str(local_pic_path)
            # 为 Bark 等通道传递头像 URL，用作 icon
            if avatar_url:
                extend_data["avatar_url"] = avatar_url
            # 为企业微信通道传递 resize 后的封面 URL（1068×455，符合企微图文消息推荐尺寸）
            if wecom_pic_url:
                extend_data["wecom_pic_url"] = wecom_pic_url

            description = self._build_description_for_channel(
                None,
                data,
                diff=diff,
                notification_reason=notification_reason,
            )
            safe_retweeted = None
            if retweeted:
                original = self._get_retweeted_push_content(retweeted)
                safe_retweeted = {
                    "user_name": self._without_visible_urls(retweeted.get("user_name")),
                    "text": original.plain_text(),
                    "tags": [
                        self._without_visible_urls(tag)
                        for tag in self._parse_weibo_tags(retweeted.get("tags"))
                    ],
                    "content_type": retweeted.get("content_type") or "text",
                    "mid": retweeted.get("mid") or "",
                    "source_unavailable": bool(retweeted.get("source_unavailable")),
                }

            await self.send_push_news(
                title=self._build_push_title(data, diff, notification_reason),
                description=description,
                description_func=lambda channel: self._build_description_for_channel(
                    channel,
                    data,
                    diff=diff,
                    notification_reason=notification_reason,
                ),
                picurl=cover_pic_url
                or "https://cn.bing.com/th?id=OHR.DubrovnikHarbor_ZH-CN8590217905_1920x1080.jpg",
                to_url=f"https://m.weibo.cn/detail/{data['mid']}",
                btntxt="阅读全文",
                extend_data=extend_data,
                event_type="weibo",
                event_key=[
                    data["mid"],
                    notification_reason,
                    action,
                    data.get("微博数") if diff < 0 else None,
                ],
                event_data={
                    "username": data.get("用户名"),
                    "text": description.plain_text()[:500],
                    "verified": data.get("认证信息"),
                    "intro": data.get("简介"),
                    "mid": data.get("mid"),
                    "action": action,
                    "count": count,
                    "is_repost": bool(retweeted),
                    "content_type": data.get("内容类型") or "text",
                    "tags": [
                        self._without_visible_urls(tag)
                        for tag in self._parse_weibo_tags(data.get("标签"))
                    ],
                    "retweeted_status": safe_retweeted,
                },
            )
        except Exception as e:
            self.logger.error(f"推送失败: {e}")
            raise
