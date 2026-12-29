# 系统架构

WebMoniter 在一个 Python 进程内运行 FastAPI、APScheduler 和配置监听器。FastAPI 同时提供 Vue 静态页面和 [API v1](API.md)。**同一套数据只运行一个调度和投递实例**，任务去重与并发控制都在进程内完成。

```mermaid
flowchart LR
  UI[Vue 页面] --> API[FastAPI /api/v1]
  API --> Q[有界执行队列]
  Cron[APScheduler / 启动任务] --> Q
  Q --> Jobs[监控与签到]
  Q --> Runs[(本地 runs.db)]
  Jobs --> Browser[账号级浏览器子进程]
  Jobs --> DB[(SQLite / 可选 MySQL)]
  DB --> Events[监控通知 Outbox]
  Events --> Push[按渠道投递]
  Jobs --> Media[媒体下载与后台补偿]
```

## 模块与入口

| 关注点 | 代码位置 |
|---|---|
| 启动、退出与浏览器子进程 | `main.py`、`src/core/` |
| 配置模型、读写、热重载 | `src/settings/`、`src/web/config_service.py` |
| 注册、调度、执行与历史 | `src/jobs/metadata.py`、`registry.py`、`lifecycle.py`、`execution.py` |
| 平台采集、签到和推送 | `src/monitors/`、`src/tasks/`、`src/push_channel/` |
| 媒体处理、通知重试与指标 | `src/services/`、`src/observability/` |
| 业务数据与同步 | `src/storage/database.py`、`mysql_backend.py` |
| 路由与前端 | `src/web/routers/`、`frontend/src/views/`、`frontend/src/api.ts` |

## 从提交到完成

1. 启动、手动和定时入口按任务 ID 去重。最多 100 个任务等待，监控、普通任务、浏览器任务各限 3、2、1 个并发，共享 4 个执行名额。
2. 平台会话按实例隔离。公共请求、媒体下载和推送分别复用无 Cookie 的连接池。浏览器任务通过标准输入向子进程传递凭据，结束或超时时回收进程组。
3. 媒体下载并发上限 3，图片处理使用 2 个专用线程。单文件上限 16 MiB，解码上限 2,400 万像素。后台补偿按 UID 去重，写回前检查动态 ID。
4. `runs.db` 单独保存执行历史、每个任务的最新结果和每日统计。启动时以及每完成 100 次任务后清理最近 10,000 条以外的终态记录。重启将未完成任务标为中断，不自动重放。

<a id="database-design"></a>

## 数据一致性

默认使用 SQLite WAL 和共享写入连接。启用 [MySQL](guides/config.md#mysql-sync) 后，查询借用连接池，切换后端时等待在途读取结束。写入先提交 MySQL，再更新 SQLite 镜像。两库之间没有分布式事务。

| 表 | 解决的问题 | 失败后如何恢复 |
|---|---|---|
| `mysql_sync_outbox` | 仅在 SQLite 记录离线业务变更 | 每批读取 500 条，按 ID 顺序回放。全部批次在一个 MySQL 事务提交后才清理本地记录 |
| `notification_outbox` | 在权威库中与监控快照一起提交待发消息 | 分通道重试。成功后清空正文，事件 ID 保留 30 天。动态按业务 ID 去重，直播按每次状态变化生成事件 |

镜像校准从同一个只读可重复读快照分批读取，在临时库比对后一次应用新增、变更和删除。期间若发生本地写入或后端切换，丢弃旧快照并重试。

通知采用至少一次投递。渠道已收到消息但确认尚未写回时，进程中断可能造成重复。待发正文可能包含个人信息，排查积压请用[只读统计](faq.md#delivery)。

## 配置与日志

配置写入在锁内完成版本检查、密钥保留和校验。优先原子替换，单文件挂载不支持替换时回退到原位写入。监听器按文件指纹和内容检测变化，应用失败时下轮读取最新版本重试。任务复用已校验配置。

应用日志按天和文件大小轮转，单文件 10 MiB，保留两个轮转副本。总量超过约 100 MiB 时优先清理最旧的非活动文件。保留天数由[日志清理](guides/tasks/utilities.md#log-cleanup)控制。
