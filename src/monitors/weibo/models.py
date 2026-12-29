"""微博快照的列顺序与旧数据兼容。"""

import re
from typing import NamedTuple


class WeiboSnapshot(NamedTuple):
    uid: str
    name: str | None
    verified: str | None
    intro: str | None
    followers: str | None
    count: str
    text: str
    mid: str
    images: str
    retweeted: str
    segments: str
    tags: str
    content_type: str
    video_cover: str


WEIBO_CONTENT_TYPES = {"repost", "video", "image", "text"}
WEIBO_EMOJI_ALT_PATTERN = re.compile(r"^\[[^\[\]\r\n]{1,50}\]$")
WEIBO_CONTENT_SEGMENTS_INDEX = 10
WEIBO_TAGS_INDEX = 11
WEIBO_CONTENT_TYPE_INDEX = 12
WEIBO_VIDEO_COVER_INDEX = 13
