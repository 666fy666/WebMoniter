# 选择与分配推送通道

点击通道名称查看凭据和配置示例。图片列表示通道是否处理任务提供的封面图，实际展示取决于客户端和图片地址。

| 通道 | `type` | 图片 | 使用条件 |
|---|---|---|---|
| [企业微信群聊机器人](channels/work.md#wecom-bot) | `wecom_bot` | 支持 | 群内添加自定义机器人 |
| [钉钉群聊机器人](channels/work.md#dingtalk-bot) | `dingtalk_bot` | 支持 | 可选加签 |
| [飞书群聊机器人](channels/work.md#feishu-bot) | `feishu_bot` | 不支持 | 群内添加自定义机器人 |
| [企业微信自建应用](channels/work.md#wecom-apps) | `wecom_apps` | 支持 | 需企业微信后台创建应用，新应用需配置可信 IP |
| [飞书自建应用](channels/work.md#feishu-apps) | `feishu_apps` | 支持 | 可创建个人版应用 |
| [Telegram 机器人](channels/chat.md#telegram-bot) | `telegram_bot` | 支持 | 需能访问 Telegram Bot API |
| [QQ 频道机器人](channels/chat.md#qq-bot) | `qq_bot` | 支持 | 需创建 QQ 机器人并开通频道发言 |
| [NapCatQQ](channels/chat.md#napcat-qq) | `napcat_qq` | 不支持 | 需自建 NapCatQQ 服务 |
| [Bark](channels/mobile.md#bark) | `bark` | 不支持 | 需设备 Key |
| [WxPusher](channels/mobile.md#wxpusher) | `wxpusher` | 不支持 | 需应用令牌和用户或主题 ID |
| [Server酱 Turbo](channels/mobile.md#serverchan-turbo) | `serverChan_turbo` | 支持 | 额度以服务商当前套餐为准 |
| [Server酱 3](channels/mobile.md#serverchan-3) | `serverChan_3` | 支持 | 需 SendKey 和 UID |
| [PushPlus](channels/mobile.md#pushplus) | `pushplus` | 支持 | 支持微信/邮件/Webhook 等 |
| [Webhook](channels/services.md#webhook) | `webhook` | 不支持 | 通用 HTTP 回调 |
| [Gotify](channels/services.md#gotify) | `gotify` | 不支持 | 自建推送服务 |
| [电子邮件](channels/services.md#email) | `email` | 支持 | 用 SMTP 发送，图片以链接嵌入 |
| [青龙内置通知](#qlapi) | `qlapi` | 不支持 | 使用青龙内置通知 |
| [Demo 日志通道](#demo) | `demo` | 不支持 | 仅记录日志，供联调使用 |

<a id="routing"></a>

## 分配给任务

1. 在「配置」中添加通道，设置唯一的 `name` 和正确的 `type`。编辑 YAML 时，将多条通道放进同一个 `push_channel` 列表。
2. 在任务的 `push_channels` 中填写通道名称。**空列表会使用全部已启用的通道。** 需要停用某个通道时，给它设置 `enable: false`。
3. 监控通知重试时按通道类型和名称查找当前配置。更换凭据请保留名称，避免原有待发消息找不到接收方。

```yaml
push_channel:
  - name: 开播提醒
    type: wecom_bot
    key: "机器人密钥"
  - name: 本地测试
    type: demo

huya:
  push_channels: ["开播提醒"]
tieba:
  push_channels: ["本地测试"]
```

将示例字段合并到已有任务，保留目标与登录凭据。未收到通知时查[免打扰](tasks/checkin.md#quiet-hours)和[投递状态](../faq.md#delivery)。

<a id="qlapi"></a>

## 青龙内置通知

[青龙面板](../QINGLONG.md)自动注入 `qlapi`，在面板的「系统设置 → 通知设置」中选择接收方式。

<a id="demo"></a>

## 本地测试

`demo` 只记录日志，不发送外部消息。可以用它验证通道选择。
