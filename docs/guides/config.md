# 配置文件与参数

<a id="sources"></a>

## 选择正确的配置文件

| 部署方式 | 配置位置 |
|---|---|
| [Docker Compose](../DEPLOYMENT.md#permissions) | 根目录 `config.yml` 挂载到 `/app/config/config.yml`，启动前必须存在 |
| [Linux 源码](../installation.md#source) | 默认是仓库根目录 `config.yml`，安装脚本首次生成 |
| [Windows](../installation.md#windows-package) | 在程序目录复制 `config.yml.sample` 为 `config.yml` |
| [青龙](../QINGLONG.md) | 使用面板环境变量，定时规则由青龙管理 |

建议用 [Web 配置页](web-ui.md#config-editing)分区保存。任务、通道和数据库设置通常约 5 秒后生效。加载或应用失败时查看主日志，系统下一轮会重试。修改 Compose 的镜像、挂载、端口或环境变量后需重新创建容器。

默认数据在 `data/`，日志在 `logs/`。源码部署可用 `WEBMONITER_CONFIG_FILE`、`WEBMONITER_DATA_DIR`、`WEBMONITER_LOG_DIR` 指定其他路径。配置和备份含凭据，请限制访问，不要提交到仓库。

## 编写 YAML

[按任务名找节点](tasks.md) · [分配通知通道](push-channels.md#routing) · [设置免打扰](tasks/checkin.md#quiet-hours)

同名节点只写一次，将字段合并到已有节点下。监控目标支持列表或英文逗号分隔的字符串。含前导零的 ID、时间和凭据建议加引号。

```yaml
weibo:
  uids: ["123456", "789012"]
huya:
  rooms: "123456,654321"
```

<a id="credentials"></a>

## 更新 Cookie

用自己的账号登录目标网站，打开浏览器开发者工具的「网络」面板，刷新页面。选择该站点已登录的请求，复制请求头 `Cookie` 的完整值，填入对应任务。多账号按[定时任务示例](tasks/checkin.md#accounts)填写。微博可选用 [CookieCloud](tasks/checkin.md#cookiecloud-sync)。

<a id="limits"></a>

## 资源与超时

| 字段 | 默认值 | 取值范围 |
|---|---|---|
| `app.queue_timeout_seconds` | 排队 300 秒 | 1–86400 秒 |
| `app.job_timeout_seconds` | 整个任务 900 秒 | 1–86400 秒 |
| `app.account_timeout_seconds` | 雨云、iKuuu 单账号 420 秒 | 1–86400 秒 |
| 平台 `request_timeout_seconds` | B 站、小红书 15 秒，其余 10 秒 | 1–180 秒 |
| 平台 `monitor_interval_seconds` | 见[平台监控](tasks/monitors.md) | 快手 10–86400 秒，其余 1–86400 秒 |
| 平台 `concurrency` | 各平台不同 | 1–10 |
| `weibo.media_budget_mb` | 1024 MiB | 1–102400 MiB |

多账号串行执行时，整次任务预算要覆盖各账号的预期耗时。单次浏览器操作另有 180 秒限制。

`app.base_url` 用于拼接微博图片地址，要填写接收端可访问的站点地址。`localhost` 只适合本机。达到媒体预算后暂停下载新原图，已有文件保留。缩略图和并行补偿可能让实际占用略高于预算。

<a id="mysql-sync"></a>

## 可选 MySQL 主库

默认使用 `data/data.db`。需要远程主库时，先备份本地和远端数据，创建 MySQL 数据库和账号，授予建表、改表、读写和读取表结构的权限。使用 InnoDB，给本地校准临时库预留一份业务数据的空间。

```yaml
mysql:
  enabled: true
  host: "mysql.example.com"
  port: 3306
  user: "webmoniter"
  password: "change_me"
  database: "webmoniter"
  connect_timeout: 5
  pool_min_size: 1
  pool_max_size: 5
  calibration_seconds: 900
```

在 Web「数据库」模块测试连接后再保存。初次连接时，空库会导入本地业务数据。**只要 MySQL 任一业务表已有数据，就会以远端为准刷新本地镜像。**

断线时回退 SQLite，重连后回放离线变更。本应用的写入即时镜像，外部写入按 `calibration_seconds` 周期核对，可设 30–86400 秒。通过 [数据库状态接口](../API.md#database)查看后端和待回放数量。[同步机制](../ARCHITECTURE.md#database-design)
