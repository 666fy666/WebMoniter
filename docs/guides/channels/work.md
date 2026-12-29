# 企业微信、钉钉与飞书

[全部通道与任务分配](../push-channels.md#routing) · [通知排障](../../faq.md#delivery)

<a id="wecom-bot"></a>

## 企业微信群聊机器人

在[企业微信群设置](https://developer.work.weixin.qq.com/document/path/99110)添加机器人，将 Webhook 地址中 `key=` 后的值填入 `key`。

```yaml
push_channel:
  - name: 企业微信机器人
    type: wecom_bot
    key: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
```

<a id="dingtalk-bot"></a>

## 钉钉群聊机器人

通过[钉钉群的智能群助手](https://open.dingtalk.com/document/robots/custom-robot-access)添加自定义机器人，取 Webhook 的 `access_token`。启用加签时填写 `secret`，使用关键词时确保消息能匹配。

```yaml
push_channel:
  - name: 钉钉机器人
    type: dingtalk_bot
    access_token: "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    secret: "SECxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"  # 可选，加签时必填
```

<a id="feishu-bot"></a>

## 飞书群聊机器人

添加[飞书自定义机器人](https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot)，从 Webhook 地址末尾取 `webhook_key`。启用签名校验时填写 `sign_secret`。

```yaml
push_channel:
  - name: 飞书机器人
    type: feishu_bot
    webhook_key: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
    # sign_secret: "xxx"  # 可选
```

<a id="feishu-apps"></a>

## 飞书自建应用

在[飞书开放平台](https://open.feishu.cn/app?lang=zh-CN)获取应用凭证，开通[发送消息](https://open.feishu.cn/document/server-docs/im-v1/message/create)所需权限。`receive_id_type` 必须与 `receive_id` 对应，下例发送到群聊。

```yaml
push_channel:
  - name: 飞书自建应用
    type: feishu_apps
    app_id: "cli_xxxxxxxx"
    app_secret: "xxxxxxxxxxxxxxxx"
    receive_id_type: "chat_id"
    receive_id: "oc_xxxxxxxxxxxxxxxx"
```

<a id="wecom-apps"></a>

## 企业微信自建应用

在[企业微信后台](https://work.weixin.qq.com/wework_admin/frame#apps/createApiApp)获取企业 ID、应用 AgentId 和 Secret，按要求配置出口 IP。`touser` 用竖线分隔成员 ID，省略时默认 `@all`。首次测试建议只填自己的 ID。参见[应用消息](https://developer.work.weixin.qq.com/document/path/90236)。

```yaml
push_channel:
  - name: 企业微信应用
    type: wecom_apps
    corp_id: "wwxxxxxxxx"
    agent_id: "1000002"
    corp_secret: "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    touser: "成员ID"
```
