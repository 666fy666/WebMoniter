# 网盘与网络服务

[任务索引](../tasks.md#scheduled) · [多账号写法](checkin.md#accounts) · [推送设置](../push-channels.md#routing)

<a id="tyyun"></a>

## 天翼云盘签到

`username` 填手机号。多账号用 `accounts`，每项包含 `username` 和 `password`。

```yaml
tyyun:
  enable: true
  username: "13800138000"
  password: "xxx"
  time: "04:30"
```

<a id="aliyun"></a>

## 阿里云盘签到

填写 `refresh_token`，多账号用 `refresh_tokens` 列表。可参考[令牌获取说明](https://github.com/bighammer-link/Common-scripts/wiki)。

```yaml
aliyun:
  enable: true
  refresh_token: "your_refresh_token"
  time: "05:30"
```

<a id="kuake"></a>

## 夸克网盘签到

使用[夸克网盘](https://pan.quark.cn/)网页端的完整 Cookie。多账号用 `cookies`。

```yaml
kuake:
  enable: true
  cookie: "quark_xxx=..."
  time: "02:00"
```

<a id="pinzan"></a>

## 品赞代理签到

`account` 填登录账号。多账号用 `accounts`，每项包含 `account` 和 `password`。

```yaml
pinzan:
  enable: true
  account: "手机号"
  password: "密码"
  time: "08:00"
```

<a id="xingkong"></a>

## 星空代理签到

多账号用 `accounts`，每项包含 `username` 和 `password`。

```yaml
xingkong:
  enable: true
  username: "user"
  password: "pass"
  time: "07:30"
```

<a id="task-freenom"></a>

## Freenom 免费域名续期

**会执行续期操作。** 对剩余时间少于 14 天的域名，任务会尝试续期 12 个月。启用前请在[域名续期页](https://my.freenom.com/domains.php?a=renewals)核对目标。单账号也用 `accounts`。

```yaml
freenom:
  enable: true
  accounts:
    - email: "user1@example.com"
      password: "pass1"
  time: "07:33"
```
