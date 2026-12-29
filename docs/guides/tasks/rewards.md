# 会员、积分与抽奖

[任务索引](../tasks.md#scheduled) · [多账号写法](checkin.md#accounts) · [推送设置](../push-channels.md#routing)

<a id="smzdm"></a>

## 什么值得买签到

使用[什么值得买](https://www.smzdm.com/)的登录 Cookie。多账号用 `cookies`。

```yaml
smzdm:
  enable: true
  cookie: "xxx"
  time: "00:30"
```

<a id="zdm-draw"></a>

## 值得买每日抽奖

可使用与签到相同的凭据，但需在 `zdm_draw` 中单独填写 `cookie` 或 `cookies`。

```yaml
zdm_draw:
  enable: true
  cookie: "xxx"
  time: "07:30"
```

<a id="lenovo"></a>

## 联想乐豆签到

`access_token` 对应联想 App 请求头的 `accesstoken`。多账号用 `access_tokens`。

```yaml
lenovo:
  enable: true
  access_token: "xxx"
  time: "05:30"
```

<a id="lbly"></a>

## 丽宝乐园签到

将 `GetRewardList` 的完整请求体作为 JSON 字符串，保留 `MallID` 和 `Header.Token`。多账号用 `request_bodies` 字符串列表。

```yaml
lbly:
  enable: true
  request_body: '{"MallID":11192,"Header":{"Token":"xxx"}}'
  time: "05:30"
```

<a id="dml"></a>

## 达美乐任务

使用达美乐小程序账号的 `openid`。多账号用 `openids`。

```yaml
dml:
  enable: true
  openid: "xxx"
  time: "06:00"
```

<a id="xiaomao"></a>

## 小茅预约（i茅台）

整条记录作为一个字符串，字段顺序见示例。多账号用 `tokens` 列表。`mt_version` 留空时尝试自动获取。**启用后可能提交实际预约。**

```yaml
xiaomao:
  enable: true
  token: "省份,城市,经度,纬度,设备ID,token,MT-Token-Wap"
  time: "09:00"
```

<a id="ydwx"></a>

## 一点万象签到

同一账号的 `deviceParams` 和令牌分别填入 `device_params`、`token`。多账号用 `accounts`。

```yaml
ydwx:
  enable: true
  device_params: "xxx"
  token: "xxx"
  time: "06:00"
```

<a id="nine-nine-nine"></a>

## 999 会员中心健康任务

填写 `mc.999.com.cn` 请求头中的完整 `Authorization` 值，保留原有前缀。每个账号占一行。

```yaml
nine_nine_nine:
  enable: true
  tokens:
    - "Bearer xxx"
  time: "15:15"
```

<a id="zgfc"></a>

## 中国福彩抽奖

使用 `Authorization` 值列表，单账号也用 `tokens`。手动重跑前确认当天的抽奖记录。

```yaml
zgfc:
  enable: true
  tokens:
    - "xxx"
  time: "08:00"
```
