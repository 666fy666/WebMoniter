# 常见问题与排障

[打不开页面](#access) · [登录失败](#login) · [任务没运行](#results) · [收不到通知](#delivery) · [运行变慢](#performance) · [部署与维护](#maintenance)

<a id="access"></a>

## 无法访问 Web

在部署机器上分别检查进程和就绪状态。

```bash
curl -fsS http://127.0.0.1:8866/health/live
curl -fsS http://127.0.0.1:8866/health/ready
```

| 结果 | 下一步 |
|---|---|
| 两个地址都不通 | 核对启动日志、端口和进程。使用 Compose 时运行 `docker compose ps` 和 `docker compose logs --tail=100 web-monitor` |
| 只有 `live` 返回正常 | 检查[目录权限](DEPLOYMENT.md#permissions)、本地 SQLite 与执行服务 |
| 本机正常，远程打不开 | 检查端口映射、允许的访问来源、[SSH 隧道](DEPLOYMENT.md#https)或 [HTTPS 反代](DEPLOYMENT.md#https) |
| 能访问但无法登录 | 检查原账户密码和安全 Cookie 设置，参见[登录问题](#login) |

<a id="login"></a>

## 登录失败

未指定初始密码时，从应用数据目录的 `initial_password.txt` 读取随机密码。改密后该文件自动删除。若只有此文件而没有 `auth.json`，先确认数据目录和备份，优先恢复原凭据。已有账户请使用当前密码，修改初始密码环境变量不会重置账户。启用 `WEBMONITER_SECURE_COOKIE=1` 时须通过 HTTPS 访问。使用 HTTP 或 SSH 隧道时设为 `0` 并重建容器。连续登录失败触发限流时，等待 5 分钟再试。

<a id="results"></a>

## 读取任务结果

| 状态 | 含义与处理 |
|---|---|
| 尚未运行 | 核对启用开关、目标、下次执行时间和运行依赖 |
| 排队中、运行中 | 同一任务只保留一个实例。重复提交会复用已有记录 |
| 已完成 | 核对成功目标数。监控没有发现变化时可以正常结束且不发消息 |
| 部分成功 | 按日志中的目标或账号定位失败项，检查登录状态和平台响应 |
| 失败 | 检查配置、凭据、网络及快照写入错误。不要把采集失败当成下播 |
| 已跳过 | 核对是否停用、目标为空或当天已经成功执行 |
| 超时 | 区分排队超时和执行超时，再检查[各层时间限制](guides/config.md#limits) |
| 已中断 | 服务关闭或重启中断了任务。核实平台端状态，再决定是否手动运行 |

在「任务」打开对应日志，按执行时间检查错误。签到、续期、预约和抽奖中断后，先确认平台是否已完成操作，再决定是否重试。

若配置已保存但任务状态没变，核对[配置来源](guides/config.md#sources)和主日志。雨云、iKuuu 和微博浏览器续期需要 [full 镜像或浏览器依赖](guides/tasks/browser.md)。

<a id="delivery"></a>

## 有数据但没收到通知

1. **确认是否出现新事件。** 核对监控数据的时间、动态 ID 或直播状态。首次建立基线、状态未变或过滤了转发时，可能没有通知。
2. **核对通道名称。** 检查[任务分配](guides/push-channels.md#routing)中的名称、启用状态和接收目标。`demo` 只写日志，青龙的 `qlapi` 需要对应运行环境。
3. **检查免打扰。** [免打扰时段](guides/tasks/checkin.md#quiet-hours)内跳过的通知不会在结束后补发。
4. **检查投递记录。** 监控快照和待发消息一起保存。某个通道失败后单独重试，间隔从 15 秒逐步增加至一小时。排查时保留原通道名称，优先修复凭据或网络。签到结果和 Cookie 提醒直接发送，应查看对应任务日志。

有数据库只读权限时，可在当前主库统计待发量。

```sql
SELECT platform, COUNT(*) AS pending
FROM notification_outbox
WHERE state = 'pending'
GROUP BY platform;
```

<a id="performance"></a>

## 从概览判断瓶颈

| 现象 | 优先检查 |
|---|---|
| 排队数量持续增长，排队 P95 上升 | 是否同时启动过多任务。错开签到时间，适当增大监控间隔 |
| 任务 P95 或 P99 上升，事件循环延迟稳定 | 查看对应平台响应、单账号重试、浏览器运行时间 |
| 事件循环延迟、CPU 和内存同时升高 | 对照媒体处理与浏览器启动时间。检查浏览器启动和回收数量是否在任务结束后趋于一致 |
| 数据库锁等待升高 | 检查磁盘空间、日志和 [MySQL 同步状态](guides/config.md#mysql-sync) |
| 媒体目录接近预算 | 检查 `weibo.media_budget_mb` 和剩余磁盘空间。预算不足时原图下载会暂停 |

P95 表示约 95% 的样本耗时不超过该值。分位数使用最近 1,024 次采样，计数从服务启动时累计。单个峰值不足以判断长期趋势，先观察多个执行周期。

<a id="maintenance"></a>

## 部署与维护

| 问题 | 处理方法 |
|---|---|
| Docker 启动报路径或权限错误 | 确认 `config.yml` 是文件，应用可读写配置、数据和日志。[挂载与权限](DEPLOYMENT.md#permissions) |
| Docker 更新后仍显示旧版 | 核对 `WEBMONITER_IMAGE` 是否固定版本。`restart` 只重启原容器，按[更新步骤](DEPLOYMENT.md#update)重新创建 |
| 更新后数据看起来丢失 | 先停用新实例，核对原部署的仓库目录、挂载、配置文件和 MySQL 设置。保留原数据，再按[备份与恢复](DEPLOYMENT.md#backup-restore)检查 |
| 如何停用服务 | [Docker 停用与卸载](DEPLOYMENT.md#stop-uninstall) · [源码停止与维护](installation.md#source-maintenance) |
| 青龙找不到模块或收不到通知 | 检查[执行目录、Python 环境和 QLAPI](QINGLONG.md) |
