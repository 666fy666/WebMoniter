# 定时任务与微博 Cookie

在[任务索引](../tasks.md#scheduled)查默认时间和各平台示例。多数任务使用 `enable` 启用，`time` 指定每日执行时间，`push_channels` 选择[通知通道](../push-channels.md#routing)。时间按运行环境时区解释，根目录 Compose 默认使用 `Asia/Shanghai`。

<a id="accounts"></a>

## 单账号与多账号

- **单账号**按平台填写凭据，例如 `cookie`。查看[如何获取 Cookie](../config.md#credentials)。
- **多个 Cookie 或令牌**用对应复数字段，每个账号单独一行。已配置列表时，建议移除同一任务的单值字段。
- **多组账号密码**用 `accounts` 列表。各平台字段不同，请沿用平台示例中的字段名。

```yaml
tieba:
  enable: true
  time: "08:10"
  cookies:
    - "BDUSS=第一个账号的值; ..."
    - "BDUSS=第二个账号的值; ..."
  push_channels: ["签到通知"]
```

将 `签到通知` 换成已配置的名称。只使用一个账号时，也可以把 `cookies` 列表换成 `cookie: "BDUSS=xxx; ..."`。

<a id="quiet-hours"></a>

## 免打扰

顶层 `quiet_hours` 支持跨天。启用后，受此设置控制的任务照常执行，期间跳过的通知不补发。先前已进入投递队列的消息仍可能重试。

```yaml
quiet_hours:
  enable: true
  start: "22:00"
  end: "08:00"
```

<a id="weibo"></a>

## 微博 Cookie 刷新

将以下字段合并到已有 `weibo` 节点，保留监控目标。`cookie_refresh_enable` 单独控制每日刷新，区别于监控开关 `enable`。

```yaml
weibo:
  cookie: "SUB=xxx; XSRF-TOKEN=xxx; ..."
  cookie_refresh_enable: true
  cookie_refresh_time: "21:00"
```

配置完整的 CookieCloud 优先。未配置时，浏览器续期需要有效的登录状态、Selenium 和匹配的浏览器驱动。Docker 请选择 `full`。验证失败保留旧值，过期后不会自动扫码登录。静默续期不一定更新核心凭据 `SUB`。

<a id="cookiecloud-sync"></a>
<a id="使用-cookiecloud-自动同步"></a>

### 使用 CookieCloud 自动同步

在自己的 [CookieCloud](https://github.com/easychen/CookieCloud) 实例和桌面浏览器扩展中启用微博域名同步。将以下节点放在 `weibo` 同级，填写应用能访问的服务地址。

```yaml
cookiecloud:
  enabled: true
  url: "https://cookiecloud.example.com"
  uuid: "你的 UUID"
  password: "同步密码"
  domains: ["weibo.com", "sina.com.cn"]
  recovery_cooldown_seconds: 1800
  sub_unchanged_warning_days: 6
```

- **按需恢复**　微博监控或超话签到发现登录失效时尝试同步。冷却期内检测到远端内容变化，可立即重试。
- **写回条件**　验证通过才更新微博 Cookie。缺少 `XSRF-TOKEN` 时会尝试补齐，仍缺失或超话校验未通过时跳过超话写回。
- **更新提醒**　恢复和更新同时发生时合并通知。`SUB` 长期不变时，按提醒打开桌面微博检查登录及同步状态。

<a id="weibo-chaohua"></a>

## 微博超话签到

使用完整登录 Cookie，需包含 `XSRF-TOKEN` 并能识别登录账号。多账号使用 `cookies` 列表。

```yaml
weibo_chaohua:
  enable: true
  cookie: "SUB=xxx; XSRF-TOKEN=xxx; ..."
  time: "23:45"
```

部分签到逻辑参考 [only_for_happly](https://github.com/wd210010/only_for_happly)。
