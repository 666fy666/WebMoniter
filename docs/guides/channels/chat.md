# Telegram 与 QQ

[全部通道与任务分配](../push-channels.md#routing) · [通知排障](../../faq.md#delivery)

<a id="telegram-bot"></a>

## Telegram 机器人

用 [@BotFather](https://core.telegram.org/bots#botfather) 创建机器人，取得 `api_token`。先私聊机器人，或把机器人加入目标群并发消息，再从 [Bot API](https://core.telegram.org/bots/api) 的 `getUpdates` 响应读取 `chat.id`。群 ID 若含负号须保留。

```yaml
push_channel:
  - name: Telegram机器人
    type: telegram_bot
    api_token: "123456789:ABCdefGHIxxxxxxxxxxxxxxxx"
    chat_id: "-1001234567890"
```

<a id="qq-bot"></a>

## QQ 频道机器人

在 [QQ 开放平台](https://q.qq.com/#/app/create-bot)创建机器人并授权发言。`guild_name` 填频道名称，`channel_name_list` 填目标文字子频道名称。参见[机器人文档](https://bot.q.qq.com/wiki/)。

```yaml
push_channel:
  - name: QQ机器人
    type: qq_bot
    base_url: https://api.sgroup.qq.com
    app_id: "123456789"
    app_secret: "xxxxxxxxxxxxxxxx"
    push_target_list:
      - guild_name: "我的频道"
        channel_name_list:
          - "通知"
          - "日志"
```

<a id="napcat-qq"></a>

## NapCatQQ

使用 [NapCatQQ](https://github.com/NapNeko/NapCatQQ) 的 HTTP 服务地址。群聊填 `group_id`，私聊填 `user_id`，两者只选一个。服务启用鉴权时填 `token`。群聊可用 `at_qq` 指定提醒对象，`all` 会提醒全群。

```yaml
push_channel:
  - name: NapCatQQ
    type: napcat_qq
    api_url: http://napcat:3000
    token: "your_napcat_token"
    group_id: "123456789"
```
