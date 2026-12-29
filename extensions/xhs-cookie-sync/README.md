# 小红书 / 微博 Cookie 同步扩展

本地 MV3 扩展，读取当前 Chrome 已登录的小红书与微博 Cookie，发送到本机 `127.0.0.1:8766` 接收口。接收口逐站点只读探测验证通过后，才原子替换 `config.yml` 对应站点的 `cookie`；失败保留旧值，日志与状态不记录 Cookie 值。

- 权限只有 `cookies`、`alarms`。
- host 只有 `*.xiaohongshu.com`、`*.weibo.com`、`*.weibo.cn`、`127.0.0.1`。
- Cookie 变化后防抖同步，另每 5 分钟定时同步。
- `config.local.js` 保存本地 token，已忽略，不能提交或截图。
