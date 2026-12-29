import html
import json
import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag

from src.push_channel.rich_text import RichText, RichTextBuilder, RichTextSegment

from .models import (
    WEIBO_CONTENT_TYPES,
    WEIBO_EMOJI_ALT_PATTERN,
)


class WeiboParser:
    def _add_pic_url(self, urls: list[str], url: str | None) -> None:
        """追加去重后的图片 URL，兼容微博返回的 // 开头地址。"""
        if not isinstance(url, str):
            return
        cleaned = url.strip()
        if not cleaned:
            return
        if cleaned.startswith("//"):
            cleaned = f"https:{cleaned}"
        if cleaned not in urls:
            urls.append(cleaned)

    def _collect_pic_candidates_from_info(self, info: dict) -> list[str]:
        """从单张微博图片信息里提取由高清到低清的候选 URL。"""
        candidates: list[str] = []
        if not isinstance(info, dict):
            return candidates

        for key in ("largest", "original", "mw2000", "mw1024", "large", "bmiddle", "thumbnail"):
            value = info.get(key)
            if isinstance(value, dict):
                self._add_pic_url(candidates, value.get("url") or value.get("src"))
            elif isinstance(value, str):
                self._add_pic_url(candidates, value)

        for key in ("url", "pic_url"):
            self._add_pic_url(candidates, info.get(key))

        return candidates

    @staticmethod
    def _looks_like_video_payload(payload: object) -> bool:
        """识别微博普通视频和混合媒体中的视频数据。"""
        if not isinstance(payload, dict):
            return False

        markers = (
            payload.get("type"),
            payload.get("object_type"),
            payload.get("media_type"),
        )
        if any(str(marker or "").strip().lower() == "video" for marker in markers):
            return True

        media_info = payload.get("media_info")
        return isinstance(media_info, dict) and any(
            key in media_info
            for key in (
                "stream_url",
                "stream_url_hd",
                "mp4_hd_url",
                "mp4_sd_url",
                "playback_list",
            )
        )

    def _iter_video_payloads(self, status: dict) -> list[dict]:
        """返回一条微博中所有可用于提取封面的独立视频数据。"""
        if not isinstance(status, dict):
            return []

        payloads: list[dict] = []
        seen: set[int] = set()

        def append(payload: object, *, force: bool = False) -> None:
            if not isinstance(payload, dict):
                return
            marker = id(payload)
            if marker in seen or (not force and not self._looks_like_video_payload(payload)):
                return
            seen.add(marker)
            payloads.append(payload)

        append(status.get("page_info"))
        if isinstance(status.get("media_info"), dict):
            append(status)

        mix_media_info = status.get("mix_media_info")
        if isinstance(mix_media_info, dict):
            items = mix_media_info.get("items")
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    data = item.get("data")
                    is_video = str(item.get("type") or "").strip().lower() == "video"
                    append(data if isinstance(data, dict) else item, force=is_video)

        pic_infos = status.get("pic_infos")
        if isinstance(pic_infos, dict):
            for info in pic_infos.values():
                append(info)

        pics = status.get("pics")
        if isinstance(pics, list):
            for item in pics:
                if not isinstance(item, dict):
                    continue
                data = item.get("data")
                is_video = str(item.get("type") or "").strip().lower() == "video"
                append(data if isinstance(data, dict) else item, force=is_video)

        return payloads

    def _extract_pic_url_candidates(
        self,
        pic_ids: list | None,
        pic_infos: dict | None,
        pics: list | None = None,
        mix_media_info: dict | None = None,
    ) -> list[list[str]]:
        """按微博图片顺序提取每张图的下载候选 URL；视频不参与处理。"""
        result: list[list[str]] = []
        safe_pic_infos = pic_infos if isinstance(pic_infos, dict) else {}
        ordered_ids = [str(pic_id) for pic_id in (pic_ids or []) if pic_id]
        if not ordered_ids and safe_pic_infos:
            ordered_ids = [str(pic_id) for pic_id in safe_pic_infos.keys()]

        for pic_id in ordered_ids:
            info = safe_pic_infos.get(pic_id)
            if self._looks_like_video_payload(info):
                continue
            candidates = self._collect_pic_candidates_from_info(info)
            if candidates:
                result.append(candidates)

        if result:
            return result

        if isinstance(pics, list):
            for pic in pics:
                if not isinstance(pic, dict) or self._looks_like_video_payload(pic):
                    continue
                candidates = self._collect_pic_candidates_from_info(pic)
                if candidates:
                    result.append(candidates)

        if result or not isinstance(mix_media_info, dict):
            return result

        items = mix_media_info.get("items")
        if not isinstance(items, list):
            return result
        for item in items:
            if not isinstance(item, dict):
                continue
            if str(item.get("type") or "").strip().lower() == "video":
                continue
            data = item.get("data")
            if not isinstance(data, dict) or self._looks_like_video_payload(data):
                continue
            candidates = self._collect_pic_candidates_from_info(data)
            if candidates:
                result.append(candidates)
        return result

    @staticmethod
    def _parse_rich_text_segments(raw_segments: object) -> RichText:
        """解析数据库或内存中的结构化正文。"""
        if isinstance(raw_segments, RichText):
            return raw_segments
        if isinstance(raw_segments, list):
            values = raw_segments
        elif isinstance(raw_segments, str) and raw_segments.strip():
            try:
                values = json.loads(raw_segments)
            except json.JSONDecodeError:
                return RichText()
        else:
            return RichText()
        return RichText.from_dicts(values)

    @staticmethod
    def _dump_rich_text_segments(content: RichText | object) -> str:
        if isinstance(content, RichText):
            rich = content
        elif isinstance(content, str) and content.strip():
            try:
                rich = RichText.from_dicts(json.loads(content))
            except json.JSONDecodeError:
                rich = RichText()
        else:
            rich = RichText.from_dicts(content)
        return json.dumps(rich.to_dicts(), ensure_ascii=False)

    @staticmethod
    def _parse_weibo_tags(raw_tags: object) -> list[str]:
        if isinstance(raw_tags, list):
            values = raw_tags
        elif isinstance(raw_tags, str) and raw_tags.strip():
            try:
                values = json.loads(raw_tags)
            except json.JSONDecodeError:
                return []
        else:
            return []
        result: list[str] = []
        for value in values:
            tag = str(value or "").strip()
            if tag and tag not in result:
                result.append(tag)
        return result

    def _dump_weibo_tags(self, raw_tags: object) -> str:
        return json.dumps(self._parse_weibo_tags(raw_tags), ensure_ascii=False)

    def _parse_retweeted_status(self, raw_status: object) -> dict:
        """解析数据库或内存中的转发微博 JSON。"""
        if isinstance(raw_status, dict):
            status = raw_status
        elif isinstance(raw_status, str) and raw_status.strip():
            try:
                status = json.loads(raw_status)
            except json.JSONDecodeError:
                return {}
        else:
            return {}

        if not isinstance(status, dict):
            return {}

        images = status.get("images")
        if not isinstance(images, list):
            images = []
        clean_images = [item.strip() for item in images if isinstance(item, str) and item.strip()]

        content = self._parse_rich_text_segments(status.get("content_segments"))
        text = str(status.get("text") or "").strip()
        if not content and text:
            content = RichText.text(text)
        elif content:
            text = content.plain_text().strip()
        tags = self._parse_weibo_tags(status.get("tags"))
        video_cover = str(status.get("video_cover") or "").strip()
        content_type = str(status.get("content_type") or "").strip().lower()
        if content_type not in WEIBO_CONTENT_TYPES:
            content_type = "video" if video_cover else ("image" if clean_images else "text")

        parsed = {
            "user_id": str(status.get("user_id") or "").strip(),
            "user_name": str(status.get("user_name") or "").strip(),
            "verified": str(status.get("verified") or "").strip(),
            "text": text,
            "content_segments": content.to_dicts(),
            "tags": tags,
            "content_type": content_type,
            "created_at": str(status.get("created_at") or "").strip(),
            "mid": str(status.get("mid") or "").strip(),
            "images": clean_images,
            "video_cover": video_cover,
            "source_unavailable": bool(status.get("source_unavailable")),
        }
        if not any(
            [
                parsed["user_id"],
                parsed["user_name"],
                parsed["text"],
                parsed["created_at"],
                parsed["mid"],
                parsed["images"],
                parsed["video_cover"],
                parsed["source_unavailable"],
            ]
        ):
            return {}
        if not parsed["user_name"]:
            parsed["user_name"] = "未知用户"
        return parsed

    def _dump_retweeted_status(self, status: dict | None) -> str:
        """将转发微博结构序列化为数据库字段。"""
        parsed = self._parse_retweeted_status(status or {})
        return json.dumps(parsed, ensure_ascii=False) if parsed else "{}"

    @staticmethod
    def _is_long_text_status(status: dict) -> bool:
        """长文本标记或超过九图时，详情接口可能包含更完整正文。"""
        value = status.get("isLongText")
        is_long = False
        if isinstance(value, bool):
            is_long = value
        elif isinstance(value, int):
            is_long = value == 1
        elif isinstance(value, str):
            is_long = value.strip().lower() in {"1", "true"}
        if is_long:
            return True
        try:
            return int(status.get("pic_num") or 0) > 9
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _extract_status_body_from_display_text(text: object) -> str:
        """从数据库展示文本中取正文部分，去掉时间和本地追加的图片提示。"""
        value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        if "\n\n" in value:
            value = value.rsplit("\n\n", 1)[0]

        lines = []
        for line in value.split("\n"):
            stripped = line.strip()
            if re.fullmatch(r"\[图片\]\s+\*\s+\d+.*", stripped):
                continue
            lines.append(stripped)
        return "\n".join(lines).strip()

    @staticmethod
    def _strip_long_text_marker(text: str) -> str:
        """去掉微博列表截断文本末尾的省略/展开标记。"""
        return re.sub(r"(?:\.{3}|…|全文|展开全文)+$", "", text).strip()

    @staticmethod
    def _safe_weibo_link_url(value: object) -> str:
        """规范化微博正文链接，仅允许 HTTP(S)，不发起额外网络请求。"""
        raw = html.unescape(str(value or "")).strip()
        if raw.startswith("//"):
            raw = f"https:{raw}"
        if re.search(r"[\x00-\x20\x7f]", raw):
            return ""
        try:
            parsed = urlsplit(raw)
            _ = parsed.port
        except ValueError:
            return ""
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return ""

        if (
            parsed.hostname in {"weibo.cn", "www.weibo.cn"}
            and parsed.path.rstrip("/") == "/sinaurl"
        ):
            target = parse_qs(parsed.query).get("u", [""])[0]
            if target:
                try:
                    target_parsed = urlsplit(target)
                    _ = target_parsed.port
                except ValueError:
                    target_parsed = None
                if (
                    target_parsed
                    and target_parsed.scheme.lower() in {"http", "https"}
                    and target_parsed.hostname
                    and not re.search(r"[\x00-\x20\x7f]", target)
                ):
                    return target
        return raw

    @staticmethod
    def _normalize_rich_text(value: RichText) -> RichText:
        """清理微博 HTML 产生的多余空白，同时保持链接片段边界。"""
        cleaned: list[RichTextSegment] = []
        for segment in value.segments:
            text = segment.text.replace("\r\n", "\n").replace("\r", "\n")
            text = text.replace("\xa0", " ")
            text = re.sub(r"[ \t]+\n", "\n", text)
            text = re.sub(r"\n[ \t]+", "\n", text)
            text = re.sub(r"\n{3,}", "\n\n", text)
            if text:
                cleaned.append(RichTextSegment(text, segment.url, segment.image_url))

        if not cleaned:
            return RichText()
        first = cleaned[0]
        cleaned[0] = RichTextSegment(first.text.lstrip(), first.url, first.image_url)
        last = cleaned[-1]
        cleaned[-1] = RichTextSegment(last.text.rstrip(), last.url, last.image_url)
        return RichText(cleaned)

    def _parse_weibo_html_rich_text(self, value: object) -> RichText:
        """将微博 HTML 解析为安全的文本/链接片段。"""
        raw = str(value or "")
        if not raw:
            return RichText()
        soup = BeautifulSoup(raw, "html.parser")

        def parse_nodes(nodes) -> RichText:
            builder = RichTextBuilder()
            for node in nodes:
                if isinstance(node, NavigableString):
                    builder.text(str(node))
                    continue
                if not isinstance(node, Tag):
                    continue

                name = (node.name or "").lower()
                if name == "br":
                    builder.text("\n")
                    continue
                if name == "img":
                    alt = str(node.get("alt") or "").strip()
                    image_url = self._safe_weibo_link_url(node.get("src") or node.get("data-src"))
                    if alt and image_url and WEIBO_EMOJI_ALT_PATTERN.fullmatch(alt):
                        builder.emoji(alt, image_url)
                    else:
                        builder.text(alt)
                    continue
                if name in {"script", "style"}:
                    continue
                if name == "a":
                    label_rich = parse_nodes(node.children)
                    label = label_rich.plain_text().strip() or "网页链接"
                    href = self._safe_weibo_link_url(node.get("href"))
                    is_topic = label.startswith("#") and label.endswith("#")
                    is_mention = label.startswith("@")
                    if href and not is_topic and not is_mention:
                        label = self._without_visible_urls(label)
                        builder.link(label, href)
                    else:
                        builder.rich(label_rich if label_rich else RichText.text(label))
                    continue

                child_rich = parse_nodes(node.children)
                builder.rich(child_rich)
                if name in {"p", "div"} and not child_rich.plain_text().endswith("\n"):
                    builder.text("\n")
            return builder.build()

        return self._normalize_rich_text(parse_nodes(soup.contents))

    def _apply_url_struct_fallback(self, content: RichText, url_struct: object) -> RichText:
        """用接口元数据还原链接，并确保正文中不留下可见网址。"""
        link_metadata: list[tuple[str, str, str]] = []
        if isinstance(url_struct, list):
            for raw_item in url_struct:
                if not isinstance(raw_item, dict):
                    continue
                short_url = self._safe_weibo_link_url(raw_item.get("short_url"))
                target_url = self._safe_weibo_link_url(
                    raw_item.get("long_url") or raw_item.get("ori_url") or short_url
                )
                if not short_url or not target_url:
                    continue
                label = str(raw_item.get("url_title") or "网页链接").strip() or "网页链接"
                label = self._without_visible_urls(label)
                link_metadata.append((short_url, target_url, label))

        # HTML 中已经存在的链接仍使用 url_struct 的 long_url 和标题回填。
        enriched: list[RichTextSegment] = []
        for segment in content.segments:
            if not segment.is_link:
                enriched.append(segment)
                continue
            target_url = segment.url
            label = self._without_visible_urls(segment.text.strip() or "网页链接")
            for short_url, long_url, metadata_label in link_metadata:
                if target_url in {short_url, long_url}:
                    target_url = long_url
                    if label == "网页链接":
                        label = metadata_label
                    break
            enriched.append(RichTextSegment(label, target_url))

        # HTML 只有纯文本短链时，按原位置替换，不把链接标题额外拼到正文中。
        segments = enriched
        for short_url, target_url, label in link_metadata:
            replaced: list[RichTextSegment] = []
            for segment in segments:
                if segment.is_link or segment.is_emoji or short_url not in segment.text:
                    replaced.append(segment)
                    continue
                parts = segment.text.split(short_url)
                for index, part in enumerate(parts):
                    if part:
                        replaced.append(RichTextSegment(part))
                    if index < len(parts) - 1:
                        replaced.append(RichTextSegment(label, target_url))
            segments = replaced

        # 兼容没有 url_struct 的裸地址：保留点击目标，但可见文字统一为“网页链接”。
        visible_url_pattern = re.compile(r"https?://[^\s<>'\"\]\[）)]+", re.IGNORECASE)
        hidden_urls: list[RichTextSegment] = []
        for segment in segments:
            if segment.is_link or segment.is_emoji:
                hidden_urls.append(segment)
                continue
            cursor = 0
            for match in visible_url_pattern.finditer(segment.text):
                if match.start() > cursor:
                    hidden_urls.append(RichTextSegment(segment.text[cursor : match.start()]))
                safe_url = self._safe_weibo_link_url(match.group(0))
                hidden_urls.append(RichTextSegment("网页链接", safe_url))
                cursor = match.end()
            if cursor < len(segment.text):
                hidden_urls.append(RichTextSegment(segment.text[cursor:]))
        return RichText(hidden_urls)

    def _get_status_rich_text(self, status: dict) -> RichText:
        """读取列表微博正文，优先使用带链接信息的 HTML。"""
        html_text = status.get("text")
        if isinstance(html_text, str) and html_text.strip():
            content = self._parse_weibo_html_rich_text(html_text)
        else:
            content = RichText.text(str(status.get("text_raw") or "").strip())
        if not content:
            content = RichText.text(str(status.get("text_raw") or "").strip())
        return self._apply_url_struct_fallback(content, status.get("url_struct"))

    @staticmethod
    def _extract_weibo_tags(text: object) -> list[str]:
        """从可见正文中提取有序、去重的话题标签。"""
        tags: list[str] = []
        seen: set[str] = set()
        for match in re.finditer(r"#([^#\n]{1,100})#", str(text or "")):
            tag = match.group(1).strip()
            if tag and tag not in seen:
                seen.add(tag)
                tags.append(tag)
        return tags

    def _get_weibo_content_type(self, status: dict) -> str:
        """按转发、视频、图文、文字的优先级识别微博类型。"""
        if isinstance(status.get("retweeted_status"), dict) and status.get("retweeted_status"):
            return "repost"
        if self._iter_video_payloads(status):
            return "video"
        if status.get("pic_ids") or status.get("pics"):
            return "image"
        mix_media_info = status.get("mix_media_info")
        if isinstance(mix_media_info, dict) and mix_media_info.get("items"):
            return "image"
        return "text"

    def _extract_video_cover_candidates(self, status: dict) -> list[str]:
        """提取普通视频或混合媒体视频的封面候选。"""
        candidates: list[str] = []
        seen_objects: set[int] = set()

        def append_cover(value: object, depth: int = 0) -> None:
            if depth > 4:
                return
            if isinstance(value, str):
                self._add_pic_url(candidates, self._safe_weibo_link_url(value))
                return
            if not isinstance(value, dict):
                return

            marker = id(value)
            if marker in seen_objects:
                return
            seen_objects.add(marker)

            raw_url = value.get("url") or value.get("src") or value.get("pic_url")
            safe_url = self._safe_weibo_link_url(raw_url)
            pid = str(value.get("pid") or value.get("pic_id") or "").strip()
            if safe_url and pid:
                parsed = urlsplit(safe_url)
                self._add_pic_url(
                    candidates,
                    f"{parsed.scheme}://{parsed.netloc}/large/{pid}",
                )
            self._add_pic_url(candidates, safe_url)

            for candidate in self._collect_pic_candidates_from_info(value):
                self._add_pic_url(
                    candidates,
                    self._safe_weibo_link_url(candidate),
                )

            for key in (
                "page_pic",
                "pic_info",
                "big_pic_info",
                "pic_big",
                "pic_middle",
                "pic_small",
                "poster",
                "poster_url",
                "cover",
                "cover_url",
                "cover_image",
                "cover_image_url",
                "thumbnail",
            ):
                append_cover(value.get(key), depth + 1)

        for payload in self._iter_video_payloads(status):
            append_cover(payload.get("page_pic"))
            append_cover(payload.get("pic_info"))
            media_info = payload.get("media_info")
            if isinstance(media_info, dict):
                append_cover(media_info.get("big_pic_info"))
                for key in (
                    "poster",
                    "poster_url",
                    "cover",
                    "cover_url",
                    "cover_image",
                    "cover_image_url",
                ):
                    append_cover(media_info.get(key))
        return candidates

    @staticmethod
    def _clean_weibo_html_text(text: object) -> str:
        """兼容旧调用：将微博 HTML 降级为不含链接目标的纯文本。"""
        value = html.unescape(str(text or ""))
        value = re.sub(r"<br\s*/?>", "\n", value, flags=re.IGNORECASE)
        value = re.sub(r"</p\s*>", "\n", value, flags=re.IGNORECASE)
        value = re.sub(r"<[^>]+>", "", value)
        value = re.sub(r"\n{3,}", "\n\n", value)
        return value.strip()

    async def _extract_retweeted_status(
        self, status: dict
    ) -> tuple[dict, list[list[str]], list[str], bool]:
        """解析被转发微博、正文图片候选和视频封面候选。"""
        retweeted_status = status.get("retweeted_status")
        if not isinstance(retweeted_status, dict) or not retweeted_status:
            return {}, [], [], False

        user = retweeted_status.get("user")
        if not isinstance(user, dict):
            user = {}

        mid = str(retweeted_status.get("mid") or "").strip()
        user_name = str(
            user.get("screen_name") or retweeted_status.get("screen_name") or ""
        ).strip()
        content = self._get_status_rich_text(retweeted_status)
        text_raw = content.plain_text().strip()

        source_unavailable = bool(
            retweeted_status.get("deleted")
            or retweeted_status.get("state") == "deleted"
            or (not mid and not text_raw and not user_name)
        )
        if source_unavailable and not text_raw:
            text_raw = "原微博已不可见"
            content = RichText.text(text_raw)

        long_text_content = await self._fetch_long_text_rich(retweeted_status)
        if long_text_content:
            content = long_text_content
            text_raw = content.plain_text().strip()

        pic_ids = retweeted_status.get("pic_ids", [])
        pic_infos = retweeted_status.get("pic_infos", {})
        pics = retweeted_status.get("pics", [])
        candidates = self._extract_pic_url_candidates(
            pic_ids,
            pic_infos,
            pics,
            retweeted_status.get("mix_media_info", {}),
        )
        video_cover_candidates = self._extract_video_cover_candidates(retweeted_status)
        content_type = self._get_weibo_content_type(retweeted_status)

        retweeted = {
            "user_id": str(user.get("idstr") or user.get("id") or "").strip(),
            "user_name": user_name or "未知用户",
            "verified": str(user.get("verified_reason") or "").strip(),
            "text": text_raw,
            "content_segments": content.to_dicts(),
            "tags": self._extract_weibo_tags(text_raw),
            "content_type": content_type,
            "created_at": str(retweeted_status.get("created_at") or "").strip(),
            "mid": mid,
            "images": [],
            "video_cover": "",
            "source_unavailable": source_unavailable,
        }
        return (
            self._parse_retweeted_status(retweeted),
            candidates,
            video_cover_candidates,
            bool(long_text_content),
        )

    def _rich_text_from_long_text_data(self, data: object) -> RichText:
        """从桌面或移动详情响应中解析完整正文。"""
        if not isinstance(data, dict):
            return RichText()
        html_content = data.get("longTextContent")
        if isinstance(html_content, str) and html_content.strip():
            content = self._parse_weibo_html_rich_text(html_content)
        else:
            content = RichText.text(str(data.get("longTextContent_raw") or "").strip())
        return self._apply_url_struct_fallback(content, data.get("url_struct"))

    def _get_timeline_statuses(self, wb_list: list) -> list[dict]:
        """获取用于监控的微博列表，优先跳过置顶微博。"""
        statuses = [
            item for item in wb_list if isinstance(item, dict) and item.get("isTop", 0) != 1
        ]
        if statuses:
            return statuses
        return [item for item in wb_list if isinstance(item, dict)]

    async def _build_status_data(self, base_data: dict, target_wb: dict) -> dict:
        """将微博列表中的单条微博解析成数据库/推送共用结构。"""
        data = dict(base_data)
        content = self._get_status_rich_text(target_wb)
        list_text_raw = content.plain_text().strip()
        long_text_content = await self._fetch_long_text_rich(target_wb)
        if long_text_content:
            content = long_text_content
        text_raw = content.plain_text().strip()

        pic_ids = target_wb.get("pic_ids", [])
        if not isinstance(pic_ids, list):
            pic_ids = []
        pic_infos = target_wb.get("pic_infos", {})
        pics = target_wb.get("pics", [])
        url_struct = target_wb.get("url_struct", [])
        if not isinstance(url_struct, list):
            url_struct = []
        created_at = str(target_wb.get("created_at") or "")
        (
            retweeted_status,
            retweeted_pic_candidates,
            retweeted_video_cover_candidates,
            retweeted_long_text_fetched,
        ) = await self._extract_retweeted_status(target_wb)
        content_type = self._get_weibo_content_type(target_wb)
        tags = self._extract_weibo_tags(text_raw)
        video_cover_candidates = self._extract_video_cover_candidates(target_wb)
        pic_candidates = self._extract_pic_url_candidates(
            pic_ids,
            pic_infos,
            pics,
            target_wb.get("mix_media_info", {}),
        )

        spacing = "\n          "
        prefix = "          "

        text = prefix + text_raw

        if pic_candidates:
            text += f"{spacing}[图片]  *  {len(pic_candidates)}      (详情请点击噢!)"

        text += f"\n\n{created_at}"

        data["文本"] = text
        data["mid"] = str(target_wb.get("mid") or "0")
        data["图片"] = "[]"
        data["转发微博"] = self._dump_retweeted_status(retweeted_status)
        data["正文结构"] = self._dump_rich_text_segments(content)
        data["标签"] = self._dump_weibo_tags(tags)
        data["内容类型"] = content_type
        data["视频封面"] = ""
        data["_text_raw"] = text_raw
        data["_list_text_raw"] = list_text_raw
        data["_long_text_fetched"] = bool(long_text_content)
        data["_content_rich_text"] = content
        data["_pic_ids"] = pic_ids
        data["_pic_url_candidates"] = pic_candidates
        data["_retweeted_pic_url_candidates"] = retweeted_pic_candidates
        data["_video_cover_url_candidates"] = video_cover_candidates
        data["_retweeted_video_cover_url_candidates"] = retweeted_video_cover_candidates
        data["_retweeted_long_text_fetched"] = retweeted_long_text_fetched
        data["_url_struct"] = url_struct
        data["_created_at"] = created_at

        return data
