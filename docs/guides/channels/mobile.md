# 手机与微信通知

[全部通道与任务分配](../push-channels.md#routing) · [通知排障](../../faq.md#delivery)

## Bark

在 [Bark](https://apps.apple.com/cn/app/id1403753865) 查看设备 Key。`server_url` 默认使用公共服务，自建时改为自己的服务地址。

默认按任务 ID 分组，例如微博动态为 `weibo_monitor`，微博 Cookie 刷新为 `weibo_cookie_refresh`，天气为 `weather_push`。后台投递和重试沿用原监控任务的分组。消息历史保留时间设为 24 小时。更新后可在下一条新消息到达时检查分组，已送达的消息不会重新归组。

```yaml
push_channel:
  - name: Bark
    type: bark
    server_url: https://api.day.app
    key: "xxxxxxxxxxxxxxxxxxxxxxxx"
```

## WxPusher

在 [WxPusher](https://wxpusher.zjiecode.com/docs/) 创建应用，获得 `app_token`。接收人 `uids` 和主题 `topic_ids` 至少填一项，多个 ID 用英文逗号分隔。`content_type` 可设为 1（文本）、2（HTML）或 3（Markdown）。

```yaml
push_channel:
  - name: WxPusher
    type: wxpusher
    app_token: "AT_xxxxxxxxxxxxxxxx"
    uids: "UID_xxx,UID_yyy"
    # topic_ids: "123,456"
    content_type: 1
```

<a id="serverchan-turbo"></a>

## Server酱 Turbo

从 [Server酱 Turbo](https://sct.ftqq.com/) 复制 SendKey。注意 `type` 的大小写。

```yaml
push_channel:
  - name: Server酱_Turbo
    type: serverChan_turbo
    send_key: "SCTxxxxxxxxxxxxxxxx"
```

<a id="serverchan-3"></a>

## Server酱 3

在 [Server酱 3](https://sc3.ft07.com/) 获取 `send_key` 和 `uid`，两项都必填。可用 `tags` 附加标签。

```yaml
push_channel:
  - name: Server酱_3
    type: serverChan_3
    send_key: "xxx"
    uid: "你的 UID"
    tags: ""
```

## PushPlus

填写 [PushPlus](https://www.pushplus.plus/) 的 `token`。`channel` 默认微信，`template` 默认 HTML。群组推送填 `topic`，好友消息填 `to`。

```yaml
push_channel:
  - name: PushPlus
    type: pushplus
    token: "xxxxxxxxxxxxxxxx"
    channel: wechat
    template: html
```
