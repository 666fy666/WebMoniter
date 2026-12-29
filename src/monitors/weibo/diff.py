import html
import json
import re
from datetime import UTC, datetime, timedelta, timezone


class WeiboDiff:
    def _retweeted_content_signature(self, raw_status: object) -> tuple:
        """生成转发微博内容签名；图片本地路径不参与内容变化判断。"""
        status = self._parse_retweeted_status(raw_status)
        if not status:
            return ()
        return (
            status.get("user_id", ""),
            status.get("user_name", ""),
            status.get("verified", ""),
            self._normalize_weibo_text_for_compare(status.get("text", "")),
            json.dumps(status.get("content_segments") or [], ensure_ascii=False, sort_keys=True),
            tuple(status.get("tags") or []),
            status.get("content_type", "text"),
            status.get("created_at", ""),
            status.get("mid", ""),
            bool(status.get("source_unavailable")),
        )

    def _retweeted_statuses_equivalent(self, left: object, right: object) -> bool:
        """判断两个转发微博结构是否为同一份展示内容。"""
        return self._retweeted_content_signature(left) == self._retweeted_content_signature(right)

    @staticmethod
    def _normalize_weibo_text_for_compare(text: object) -> str:
        """归一化微博文本，避免不可见字符或 HTML 转义造成重复补偿。"""
        value = html.unescape(str(text or ""))
        value = value.replace("\r\n", "\n").replace("\r", "\n")
        value = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", value)
        value = re.sub(r"[ \t]+", " ", value)
        value = "\n".join(line.strip() for line in value.split("\n"))
        value = re.sub(r"\n{3,}", "\n\n", value)
        return value.strip()

    def _texts_equivalent(self, left: object, right: object) -> bool:
        """判断两段微博展示文本是否等价。"""
        return self._normalize_weibo_text_for_compare(
            left
        ) == self._normalize_weibo_text_for_compare(right)

    @staticmethod
    def _parse_created_at_value(value: object) -> datetime | None:
        """解析微博接口或数据库文本里的 created_at，用于判断微博新旧。"""
        if isinstance(value, datetime):
            return value

        raw = str(value or "").strip()
        if not raw:
            return None

        normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
        if "\n\n" in normalized:
            raw = normalized.rsplit("\n\n", 1)[-1].strip()

        formats = (
            "%a %b %d %H:%M:%S %z %Y",
            "%b %d %H:%M:%S %z %Y",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
        )
        for fmt in formats:
            try:
                return datetime.strptime(raw, fmt)
            except (ValueError, TypeError):
                continue

        match = re.match(
            r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+"
            r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+"
            r"(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\s+([+-]\d{4})\s+(\d{4})$",
            raw,
        )
        if not match:
            return None

        months = {
            "Jan": 1,
            "Feb": 2,
            "Mar": 3,
            "Apr": 4,
            "May": 5,
            "Jun": 6,
            "Jul": 7,
            "Aug": 8,
            "Sep": 9,
            "Oct": 10,
            "Nov": 11,
            "Dec": 12,
        }
        try:
            month, day, hour, minute, second, tz, year = match.groups()
            sign = 1 if tz.startswith("+") else -1
            offset_hours = int(tz[1:3])
            offset_minutes = int(tz[3:5])
            offset = timezone(sign * timedelta(hours=offset_hours, minutes=offset_minutes))
            return datetime(
                int(year),
                months[month],
                int(day),
                int(hour),
                int(minute),
                int(second),
                tzinfo=offset,
            )
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _as_naive_utc(value: datetime) -> datetime:
        """统一 datetime 可比较性；无时区值按原值比较。"""
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            return value
        return value.astimezone(UTC).replace(tzinfo=None)

    def _created_at_relation_to_old(self, data: dict, old_info: tuple) -> int | None:
        """比较新旧微博发布时间：1 新于旧，0 相同，-1 早于旧，None 表示无法判断。"""
        new_created_at = self._parse_created_at_value(data.get("_created_at") or data.get("文本"))
        old_created_at = self._parse_created_at_value(old_info[6] if len(old_info) > 6 else "")
        if not new_created_at or not old_created_at:
            return None

        new_value = self._as_naive_utc(new_created_at)
        old_value = self._as_naive_utc(old_created_at)
        if new_value > old_value:
            return 1
        if new_value < old_value:
            return -1
        return 0

    def _mid_relation_to_old(self, data: dict, old_info: tuple) -> int | None:
        """比较微博 mid：1 新于旧，0 相同，-1 早于旧，None 表示无法判断。"""
        old_mid = self._sanitize_path_part(old_info[7] if len(old_info) > 7 else "")
        new_mid = self._sanitize_path_part(data.get("mid", ""))
        if not old_mid.isdigit() or not new_mid.isdigit():
            return None

        old_value = int(old_mid)
        new_value = int(new_mid)
        if new_value > old_value:
            return 1
        if new_value < old_value:
            return -1
        return 0

    def _is_stale_status_snapshot(self, data: dict, old_info: tuple) -> bool:
        """判断接口返回的最新微博是否并不比数据库中已记录的微博更新。"""
        old_mid = old_info[7] if len(old_info) > 7 else ""
        new_mid = data.get("mid", "")
        if self._same_mid(old_mid, new_mid):
            return False
        relation = self._created_at_relation_to_old(data, old_info)
        if relation is None:
            return False
        if relation < 0:
            return True
        if relation > 0:
            return False
        mid_relation = self._mid_relation_to_old(data, old_info)
        return mid_relation is None or mid_relation <= 0

    def _is_long_text_backfill(self, new_data: dict, old_info: tuple) -> bool:
        """判断本次文本变化是否为同一条微博从截断正文补成完整长文本。"""
        if not new_data.get("_long_text_fetched"):
            return False
        old_mid = old_info[7] if len(old_info) > 7 else ""
        if not self._same_mid(old_mid, new_data.get("mid")):
            return False

        old_body = self._normalize_weibo_text_for_compare(
            self._extract_status_body_from_display_text(old_info[6] if len(old_info) > 6 else "")
        )
        new_body = self._normalize_weibo_text_for_compare(
            self._extract_status_body_from_display_text(new_data.get("文本", ""))
        )
        if not old_body or not new_body or old_body == new_body:
            return False

        old_prefix = self._strip_long_text_marker(old_body)
        old_has_marker = old_prefix != old_body
        prefixes = [old_prefix] if old_has_marker else []

        list_body = self._normalize_weibo_text_for_compare(new_data.get("_list_text_raw", ""))
        list_prefix = self._strip_long_text_marker(list_body)
        list_has_marker = bool(list_body and list_prefix and list_prefix != list_body)
        old_matches_list_text = bool(
            list_body
            and (
                old_body == list_body
                or old_body.startswith(list_body)
                or list_body.startswith(old_prefix)
            )
        )
        if list_has_marker and old_matches_list_text:
            prefixes.append(list_prefix)

        return any(
            prefix and len(new_body) > len(prefix) and new_body.startswith(prefix)
            for prefix in prefixes
        )

    def _is_retweeted_long_text_backfill(self, new_data: dict, old_status: object) -> bool:
        """判断被转发原微博是否从同一条截断正文补成完整长文。"""
        if not new_data.get("_retweeted_long_text_fetched"):
            return False
        current = self._parse_retweeted_status(new_data.get("转发微博"))
        previous = self._parse_retweeted_status(old_status)
        if (
            not current
            or not previous
            or not self._same_mid(current.get("mid"), previous.get("mid"))
        ):
            return False

        old_text = self._normalize_weibo_text_for_compare(previous.get("text"))
        new_text = self._normalize_weibo_text_for_compare(current.get("text"))
        old_prefix = self._strip_long_text_marker(old_text)
        return bool(
            old_prefix
            and old_prefix != old_text
            and len(new_text) > len(old_prefix)
            and new_text.startswith(old_prefix)
        )

    def _collect_candidate_new_statuses(
        self, statuses: list[dict], old_mid: str | None
    ) -> tuple[list[dict], bool]:
        """收集旧 mid 之前的新微博候选，返回顺序为最新到最旧。"""
        if not old_mid or self._sanitize_path_part(old_mid) == "0":
            return [], False

        candidate_statuses: list[dict] = []
        for status in statuses:
            if self._same_mid(status.get("mid"), old_mid):
                return candidate_statuses, True
            candidate_statuses.append(status)
        return candidate_statuses, False

    def check_info(self, data: dict, old_info: tuple) -> int:
        """
        比对信息
        返回差值：正数表示新增，负数表示删除，0表示无变化
        """
        if len(old_info) < 7:
            return 1  # 数据不完整，默认有变化

        old_mid = old_info[7] if len(old_info) > 7 else ""
        new_mid = data.get("mid", "")
        mid_changed = self._sanitize_path_part(old_mid) != self._sanitize_path_part(new_mid)

        if mid_changed:
            relation = self._created_at_relation_to_old(data, old_info)
            try:
                old_count = int(old_info[5]) if len(old_info) > 5 else 0
                new_count = int(data["微博数"])
                diff = new_count - old_count
            except (ValueError, TypeError):
                diff = 1

            if relation is not None:
                mid_relation = self._mid_relation_to_old(data, old_info)
                if relation > 0 or (relation == 0 and mid_relation == 1):
                    return diff if diff > 0 else 1
                return diff if diff < 0 else 0
            return diff if diff != 0 else 1

        return 0

    def _get_posts_to_push(self, data: dict, diff: int) -> list[dict]:
        """根据接口候选与差值生成逐条推送列表，返回顺序为旧到新。"""
        candidates = [
            post for post in data.get("_candidate_new_posts", []) if isinstance(post, dict)
        ]
        if diff <= 0 or not candidates:
            return [data]

        if data.get("_old_mid_found"):
            selected = candidates
        else:
            selected = candidates[:diff]
        return list(reversed(selected)) or [data]
