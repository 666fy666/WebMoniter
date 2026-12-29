# 社区与内容平台

[任务索引](../tasks.md#scheduled) · [多账号写法](checkin.md#accounts) · [推送设置](../push-channels.md#routing)

除帆软外，使用 [Cookie](../config.md#credentials) 的任务都支持 `cookies` 列表。只填单账号时用 `cookie`。

<a id="tieba"></a>

## 百度贴吧签到

[百度贴吧](https://tieba.baidu.com)的登录 Cookie 必须包含 `BDUSS`。

```yaml
tieba:
  enable: true
  cookie: "BIDUPSID=xxx; BDUSS=xxx; ..."
  time: "08:10"
```

<a id="enshan"></a>

## 恩山论坛签到

填写[恩山论坛](https://www.right.com.cn/forum/)登录后的 Cookie。

```yaml
enshan:
  enable: true
  cookie: "xxx"
  time: "02:00"
```

<a id="fg"></a>

## 富贵论坛签到

使用富贵论坛的登录 Cookie。

```yaml
fg:
  enable: true
  cookie: "xxx"
  time: "00:01"
```

<a id="miui"></a>

## 小米社区签到

`account` 可填手机号或账号，多账号用 `accounts`，每项包含 `account` 和 `password`。**自动签到可能触发账号限制。**

```yaml
miui:
  enable: true
  account: "手机号"
  password: "密码"
  time: "08:30"
```

<a id="iqiyi"></a>

## 爱奇艺签到

[爱奇艺](https://www.iqiyi.com/)的 Cookie 需含 `P00001`、`P00003`、`QC005` 和 `__dfp`。

```yaml
iqiyi:
  enable: true
  cookie: "P00001=xxx; P00003=xxx; QC005=xxx; __dfp=xxx; ..."
  time: "06:00"
```

<a id="qtw"></a>

## 千图网签到

使用千图网的登录 Cookie。

```yaml
qtw:
  enable: true
  cookie: "xxx"
  time: "01:30"
```

<a id="kjwj"></a>

## 科技玩家签到

单账号也用 `accounts` 列表，每项填 `username` 和 `password`。

```yaml
kjwj:
  enable: true
  accounts:
    - username: "user1@example.com"
      password: "pass1"
  time: "07:30"
```

<a id="fr"></a>

## 帆软社区签到

社区签到和摇摇乐使用同一个 `cookie`，此任务只接收单值。

```yaml
fr:
  enable: true
  cookie: "xxx"
  time: "06:30"
```
