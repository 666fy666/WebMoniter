"""推送通道注册一致性测试。"""

import inspect
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientResponseError

from src.jobs.log_manager import _current_job_id
from src.jobs.metadata import MONITOR_SPECS
from src.push_channel import _channel_type_to_class, get_push_channel
from src.push_channel._push_channel import PushChannel
from src.push_channel.dingtalk_bot import DingtalkBot
from src.push_channel.email import Email
from src.push_channel.gotify import Gotify
from src.push_channel.pushplus import PushPlus
from src.push_channel.rich_text import RichTextBuilder
from src.push_channel.server_chan_3 import ServerChan3
from src.push_channel.server_chan_turbo import ServerChanTurbo
from src.push_channel.telegram_bot import TelegramBot
from src.push_channel.wxpusher import WxPusher
from src.services import notifications
from src.storage import database
from src.storage.mysql_backend import NOTIFY_INSERT


def test_push_channel_types_count() -> None:
    assert len(_channel_type_to_class) == 18


def test_each_push_channel_class_is_concrete() -> None:
    for channel_type, channel_cls in _channel_type_to_class.items():
        assert channel_type == channel_type.strip(), channel_type
        assert not inspect.isabstract(channel_cls), channel_type


def test_get_push_channel_rejects_unknown_type() -> None:
    try:
        get_push_channel({"type": "__not_a_real_channel__"})
        raised = False
    except ValueError as exc:
        raised = True
        assert "不支持的通道类型" in str(exc)
    assert raised


def test_dingtalk_sign_is_not_pre_url_encoded(monkeypatch) -> None:
    monkeypatch.setattr("src.push_channel.dingtalk_bot.time.time", lambda: 1_700_000_000.123)
    channel = DingtalkBot({"name": "dingtalk", "type": "dingtalk_bot", "secret": "secret"})

    timestamp, sign = channel._calculate_sign()

    assert timestamp == "1700000000123"
    assert "%" not in sign
    assert "+" in sign or "/" in sign or sign.endswith("=")


class _ConcretePushChannel(PushChannel):
    async def push(self, title, content, jump_url=None, pic_url=None, extend_data=None):
        return None


class _FakeResponse:
    def __init__(self, payload: dict, http_exc: Exception | None = None) -> None:
        self.payload = payload
        self.http_exc = http_exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False

    def raise_for_status(self) -> None:
        if self.http_exc:
            raise self.http_exc

    async def json(self) -> dict:
        return self.payload


class _FakeSession:
    def __init__(self, response: _FakeResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    def post(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


@pytest.mark.asyncio
async def test_bark_outbox_groups_survive_concurrent_delivery_and_retry(tmp_path, monkeypatch):
    session = _FakeSession(_FakeResponse({"code": 500}))
    monkeypatch.setattr("src.push_channel.manager.anonymous_session", lambda _: (session, False))
    monkeypatch.setattr(database, "_ensure_hybrid_runtime", AsyncMock())
    db = database.AsyncDatabase()
    db.db_path = tmp_path / "outbox.db"
    db._use_shared = False
    dest = {"type": "bark", "name": "test", "key": "dummy"}
    config = SimpleNamespace(push_channel_list=[dest])
    cases = [(spec.config_section, {}, spec.job_id) for spec in MONITOR_SPECS]
    cases.extend(
        [
            ("weibo", {"query_task_config": {"name": "青龙"}}, "青龙"),
            ("huya", {"bark_group": "直播", "query_task_config": {"name": "青龙"}}, "直播"),
        ]
    )
    expected = {}
    async with db:
        for platform, extra, group in cases:
            url = f"https://example.test/{len(expected)}"
            expected[url] = group
            change = notifications.Change(platform, "target", [dest])
            change.enqueue(dict(title="动态", description="正文", to_url=url, extend_data=extra))
            assert await db.execute_insert(NOTIFY_INSERT, change.events[0])

        for code in (500, 200):
            session.response.payload = {"code": code}
            session.calls.clear()
            await notifications.drain(db, config)
            payloads = [kwargs["json"] for _, kwargs in session.calls]
            assert len(payloads) == len(expected)
            assert {p["url"]: p.get("group") for p in payloads} == expected
            if code == 500:
                assert await db.execute_update("UPDATE notification_outbox SET due=0")
        states = await db.execute_query("SELECT DISTINCT state,attempts FROM notification_outbox")
        assert states == [("sent", 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize("job_id", ["weather_push", "weibo_cookie_refresh"])
async def test_bark_direct_group_uses_current_job(job_id):
    session = _FakeSession(_FakeResponse({"code": 200}))
    channel = get_push_channel({"type": "bark", "key": "dummy"}, session)
    token = _current_job_id.set(job_id)
    try:
        await channel.push("标题", "正文")
    finally:
        _current_job_id.reset(token)
    assert session.calls[0][1]["json"]["group"] == job_id


@pytest.mark.asyncio
@pytest.mark.parametrize("template", ["html", "markdown", "txt"])
async def test_pushplus_matches_template_and_preserves_rich_text(template):
    session = _FakeSession(_FakeResponse({"code": 200}))
    channel = PushPlus({"template": template, "token": "dummy"}, session)
    rich = RichTextBuilder().link("正文", "https://example.test/link").build()
    await channel.push(
        "<标题>",
        rich.render(channel.rich_text_format),
        jump_url="https://example.test/post",
        extend_data={"_rich_text_format": channel.rich_text_format, "hide_visible_jump_url": True},
    )
    body = session.calls[0][1]["json"]["content"]
    if template == "html":
        assert "&lt;标题&gt;" in body and '<a href="https://example.test/link">正文</a>' in body
    elif template == "markdown":
        assert body == "[正文](https://example.test/link)\n\n[阅读全文](https://example.test/post)"
    else:
        assert body == "正文"


@pytest.mark.asyncio
async def test_telegram_plain_content_survives_markup_and_size_limits():
    session = _FakeSession(_FakeResponse({"ok": True}))
    channel = TelegramBot({"api_token": "dummy", "chat_id": "1"}, session)
    await channel.push("A&B", "<原文> ` # " + "字" * 5000, "https://example.test")
    body = json.loads(session.calls[0][1]["data"])
    assert body["parse_mode"] == "HTML"
    assert "<b>A&amp;B</b>" in body["text"]
    assert "&lt;原文&gt; ` #" in body["text"]
    assert len(channel._strip_html(body["text"])) <= 4096
    caption = channel._build_rich_message("字" * 1050, "content", "https://example.test", 1024)
    assert len(channel._strip_html(caption)) <= 1024


@pytest.mark.asyncio
async def test_html_channels_keep_plain_text_visible(monkeypatch):
    session = _FakeSession(_FakeResponse({"success": True}))
    channel = WxPusher({"app_token": "dummy", "uids": "1", "content_type": 2}, session)
    await channel.push("A&B", "<正文>")
    assert "&lt;正文&gt;" in session.calls[0][1]["json"]["content"]
    smtp = AsyncMock()
    monkeypatch.setattr("src.push_channel.email.aiosmtplib.SMTP", lambda **kwargs: smtp)
    await Email(
        {
            "smtp_host": "example.test",
            "sender_email": "from@example.test",
            "sender_password": "dummy",
            "receiver_email": "to@example.test",
        }
    ).push("title", "<正文>\n第二行")
    message = smtp.send_message.await_args.args[0]
    assert message.get_payload(0).get_payload(decode=True).decode() == "&lt;正文&gt;<br>第二行"


@pytest.mark.asyncio
async def test_post_json_success_uses_json_body_and_business_code() -> None:
    session = _FakeSession(_FakeResponse({"errcode": 0}))
    channel = _ConcretePushChannel({"name": "fake", "type": "demo"}, session=session)

    result = await channel._post_json(
        "https://example.test",
        {"hello": "世界"},
        code_key="errcode",
    )

    assert result == {"errcode": 0}
    assert session.calls[0][0] == "https://example.test"
    assert session.calls[0][1]["data"].decode("utf-8") == '{"hello": "\\u4e16\\u754c"}'
    assert session.calls[0][1]["headers"] == {"Content-Type": "application/json"}


@pytest.mark.asyncio
async def test_post_json_raises_for_business_error() -> None:
    session = _FakeSession(_FakeResponse({"errcode": 40001, "errmsg": "bad token"}))
    channel = _ConcretePushChannel({"name": "fake", "type": "demo"}, session=session)

    with pytest.raises(Exception, match="bad token"):
        await channel._post_json(
            "https://example.test",
            {"hello": "world"},
            code_key="errcode",
        )


@pytest.mark.asyncio
async def test_post_json_raises_for_http_error() -> None:
    http_exc = ClientResponseError(
        SimpleNamespace(real_url="https://example.test"),
        (),
        status=500,
        message="server error",
    )
    session = _FakeSession(_FakeResponse({}, http_exc=http_exc))
    channel = _ConcretePushChannel({"name": "fake", "type": "demo"}, session=session)

    with pytest.raises(ClientResponseError):
        await channel._post_json("https://example.test", {"hello": "world"})


@pytest.mark.asyncio
async def test_wxpusher_plain_mode_can_hide_visible_jump_url() -> None:
    session = _FakeSession(_FakeResponse({"success": True}))
    channel = WxPusher(
        {
            "name": "wx",
            "type": "wxpusher",
            "app_token": "token",
            "uids": "uid",
            "content_type": "1",
        },
        session=session,
    )

    await channel.push(
        "标题",
        "正文只有网页链接标题",
        jump_url="https://example.com/detail",
        extend_data={"hide_visible_jump_url": True},
    )

    payload = session.calls[0][1]["json"]
    assert "https://" not in payload["content"]
    assert payload["url"] == "https://example.com/detail"


def test_wxpusher_accepts_string_markdown_content_type() -> None:
    channel = WxPusher(
        {
            "name": "wx",
            "type": "wxpusher",
            "app_token": "token",
            "uids": "uid",
            "content_type": "3",
        }
    )

    assert channel.content_type == 3
    assert channel.rich_text_format == "markdown"


def test_only_capable_channels_enable_inline_weibo_emoji() -> None:
    pushplus_html = PushPlus(
        {"name": "pushplus", "type": "pushplus", "token": "token", "template": "html"}
    )
    pushplus_text = PushPlus(
        {"name": "pushplus", "type": "pushplus", "token": "token", "template": "txt"}
    )
    wx_html = WxPusher({"name": "wx", "type": "wxpusher", "app_token": "token", "content_type": 2})
    wx_markdown = WxPusher(
        {"name": "wx", "type": "wxpusher", "app_token": "token", "content_type": 3}
    )
    wx_plain = WxPusher({"name": "wx", "type": "wxpusher", "app_token": "token", "content_type": 1})

    assert Email.supports_inline_emoji is True
    assert ServerChanTurbo.supports_inline_emoji is True
    assert ServerChan3.supports_inline_emoji is True
    assert Gotify.supports_inline_emoji is True
    assert pushplus_html.supports_inline_emoji is True
    assert pushplus_text.supports_inline_emoji is False
    assert wx_html.supports_inline_emoji is True
    assert wx_markdown.supports_inline_emoji is True
    assert wx_plain.supports_inline_emoji is False
    assert TelegramBot.supports_inline_emoji is False


@pytest.mark.asyncio
async def test_gotify_declares_markdown_for_rich_content_without_jump_url() -> None:
    session = _FakeSession(_FakeResponse({}))
    channel = Gotify(
        {
            "name": "gotify",
            "type": "gotify",
            "web_server_url": "https://gotify.example/message?token=token",
        },
        session=session,
    )

    await channel.push(
        "标题",
        "![表情](https://example.com/emoji.png)",
        extend_data={"_rich_text_format": "markdown"},
    )

    payload = session.calls[0][1]["json"]
    assert payload["extras"] == {"client::display": {"contentType": "text/markdown"}}

    await channel.push("标题", "普通任务文本")

    assert "extras" not in session.calls[1][1]["json"]
