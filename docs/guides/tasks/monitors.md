# 平台监控

先填目标，再开启 `enable`。下表列出程序默认值，已有配置优先。目标支持列表或逗号分隔的字符串。调整 `monitor_interval_seconds`、`concurrency` 和 `request_timeout_seconds` 前查看[范围限制](../config.md#limits)。

| 平台 | 目标字段 | 间隔（秒） | 并发 |
|---|---|---:|---:|
| [微博](#weibo-monitor) | `uids` | 300 | 3 |
| [虎牙](#huya-monitor) | `rooms` | 65 | 7 |
| [哔哩哔哩](#bilibili-monitor) | `uids` | 60 | 2 |
| [抖音](#douyin-monitor) | `douyin_ids` | 30 | 2 |
| [快手](#kuaishou-monitor) | `targets` | 60 | 2 |
| [斗鱼](#douyu-monitor) | `rooms` | 300 | 2 |
| [小红书](#xhs-monitor) | `profile_ids` | 300 | 2 |

每个示例只展示该平台的设置。需要限定接收方时，在同一节点加上 [`push_channels`](../push-channels.md#routing)。

<a id="weibo-monitor"></a>

## 微博动态

使用[微博网页版](https://weibo.com)的[登录 Cookie](../config.md#credentials)。主页 `weibo.com/u/1234567890` 中的数字是 UID。续期和自动同步见[微博 Cookie](checkin.md#weibo)。

```yaml
weibo:
  enable: true
  cookie: "SUB=xxx; SUBP=xxx; ..."
  uids: ["1234567890", "9876543210"]
```

图片缓存在 `data/weibo/`。新动态最多等待媒体 8 秒，之后先处理动态，缺图可在后续轮询补偿。外部渠道看不到封面时检查 [`app.base_url` 和媒体预算](../config.md#limits)。

<a id="huya-monitor"></a>

## 虎牙直播

从 `huya.com/123456` 取数字房间号。首次使用可按[完整示例](../../getting-started/first-monitor.md)验证开播提醒。

```yaml
huya:
  enable: true
  rooms: "123456,654321"
```

<a id="bilibili-monitor"></a>

## 哔哩哔哩动态与直播

取 `space.bilibili.com/1795147802` 中的 UID。默认跳过转发动态，要接收转发请将 `skip_forward` 改为 `false`。可选填登录 Cookie。

```yaml
bilibili:
  enable: true
  uids: ["1795147802"]
  skip_forward: true
  cookie: ""
```

<a id="douyin-monitor"></a>

## 抖音直播

取直播地址 `live.douyin.com/ASOULjiaran` 最后一段。

```yaml
douyin:
  enable: true
  douyin_ids: "ASOULjiaran"
```

<a id="kuaishou-monitor"></a>

## 快手直播

默认关闭。填写主播 ID、主页、直播间或直播分享短链，不支持作品链接。短链可能失效，建议优先使用 ID。同一主播的多个链接只采集一次。

```yaml
kuaishou:
  enable: true
  targets:
    - "example_id"
    - "https://live.kuaishou.com/u/another_id"
  cookie: ""
```

`WEBMONITER_KUAISHOU_COOKIE` 优先于 YAML，Web 不回显该环境变量。首次采集只记状态。访问受限、主播不匹配或数据冲突时保留旧状态，不据此判定下播。完整真实开播与下播转换仍需实测。

<a id="douyu-monitor"></a>

## 斗鱼直播

取 `douyu.com/307876` 中的数字房间号。

```yaml
douyu:
  enable: true
  rooms: "307876,12306"
```

<a id="xhs-monitor"></a>

## 小红书笔记

取 `xiaohongshu.com/user/profile/` 后的 Profile ID。可选填登录 Cookie。

```yaml
xhs:
  enable: true
  profile_ids: "52d8c541b4c4d60e6c867480"
  cookie: ""
```
