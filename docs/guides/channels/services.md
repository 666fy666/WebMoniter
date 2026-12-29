# 邮件、Webhook 与自建服务

[全部通道与任务分配](../push-channels.md#routing) · [通知排障](../../faq.md#delivery)

## Webhook

默认 GET。地址支持 `{{title}}` 和 `{{content}}` 占位符。POST 会将任务提供的 `extend_data` 作为 JSON 请求体发送，需要标题或正文时仍应在地址中配置相应占位符。注意 URL 可能被访问日志记录。

```yaml
push_channel:
  - name: Webhook
    type: webhook
    webhook_url: "https://notify.example.com/notify?title={{title}}&content={{content}}"
    request_method: GET
```

## Gotify

在 [Gotify](https://gotify.net/) 创建应用，将包含应用令牌的完整消息地址填入 `web_server_url`。

```yaml
push_channel:
  - name: Gotify
    type: gotify
    web_server_url: "https://gotify.example.com/message?token=your_app_token"
```

<a id="email"></a>

## 电子邮件

以 QQ 邮箱为例，先启用 SMTP 并申请授权码，填入 `sender_password`。默认使用 465 端口和 SSL。若服务要求 STARTTLS，将 `smtp_ssl` 设为 `false`、`smtp_tls` 设为 `true`，并使用服务指定的端口。

```yaml
push_channel:
  - name: Email
    type: email
    smtp_host: smtp.qq.com
    smtp_port: 465
    smtp_ssl: true
    smtp_tls: false
    sender_email: "your@qq.com"
    sender_password: "授权码"
    receiver_email: "receiver@example.com"
```
