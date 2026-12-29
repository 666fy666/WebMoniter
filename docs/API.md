# API v1

以下业务路径均以 `/api/v1` 为前缀。除会话查询、登录和健康检查外，接口要求登录。请求体上限 2 MiB，管理响应禁止缓存。

## 建立会话

1. `GET /session` 取得 `authenticated` 和 `csrf_token`，保留 HttpOnly 会话 Cookie。
2. `POST /login` 提交 `{"username":"…","password":"…"}`。所有写请求都要携带会话 Cookie 和 `X-CSRF-Token`，浏览器请求需同源。
3. 登录成功后使用返回的新令牌和 Cookie。会话有效期 7 天，活动时续期。登录按来源地址限制为 5 分钟内 5 次。

`POST /password` 接收 `old_password` 和 `new_password`（1–1024 字符），成功后撤销其他会话。`POST /logout` 注销当前会话。

## 任务与执行记录

| 方法与路径 | 返回内容 |
|---|---|
| `GET /metrics` | 登录后读取当前进程的分路由延迟、任务事件、线程池等待、数据库和头像缓存统计 |
| `GET /tasks?version=…` | `version`、`reset`、`tasks`，含启用状态、可用性、下次执行和最新记录 |
| `GET /overview?version=…` | 同一增量协议，附 `metrics`。版本变化时返回最近 8 条 `runs` |
| `POST /tasks/{job_id}/runs` | `202` 和 `{run_id, duplicate}`。已在排队或运行时复用原 ID |
| `GET /runs/{run_id}` | 单次执行记录。未找到返回 404 |
| `GET /runs?limit=50` | `{runs: [...]}`，最多 200 条 |

首次请求省略 `version`。收到 `reset=true` 时替换整个列表，否则按 `job_id` 合并变化项。空增量保留原列表。服务保留最近 12 个版本，重启或版本过期后返回全量。

`202` 只表示已受理。轮询 `run_id`，直到 `status` 离开 `queued`、`running`。终态包括 `success`、`partial`、`failed`、`skipped`、`timeout` 和 `interrupted`。见[状态说明](faq.md#results)。

| 记录字段 | 含义 |
|---|---|
| `run_id`、`job_id`、`source`、`status`、`message` | 执行 ID、任务 ID、触发来源、状态和摘要 |
| `created_at`、`started_at`、`finished_at` | Unix 时间戳，单位秒，未开始或未完成时对应值为空 |
| `duration_ms` | 执行耗时，单位毫秒 |
| `total`、`succeeded`、`failed`、`skipped` | 监控目标数及各结果计数 |

<a id="database"></a>

## 配置与数据库

| 方法与路径 | 请求或返回值 |
|---|---|
| `GET /config/metadata` | 默认值、字段提示、任务与通道元数据 |
| `GET /config` | `{version, config}`，敏感字段返回保留标记 |
| `PUT /config` | 分区更新用 `{version, config: {section: {...}}}`，完整替换用 `{version, content}`，两者二选一 |
| `POST /config/reveal` | `{version, content}`，含明文凭据的完整 YAML |
| `GET /database/status` | 实际后端、SQLite 健康状态和待回放数量 |
| `POST /database/test` | `{mysql: {...}}`，测试未保存的连接设置，支持原样提交密码保留标记 |

此处 `version` 是配置文件摘要，与任务列表版本分开使用。冲突时重新读取并合并修改。保留密钥应原样回传 `__KEEP_SECRET__:` 标记，显式空字符串会清除凭据。不要持久化明文 YAML 或将配置响应写入日志。

## 监控数据

`GET /data/{platform}?page=1&page_size=50` 返回 `{data, page, page_size, total, total_pages}`。页码从 1 开始，每页 1–200 条。按目标筛选时使用对应参数。

| `platform` | 筛选参数 |
|---|---|
| `weibo`、`bilibili_dynamic`、`bilibili_live` | `uid` |
| `huya`、`douyu` | `room` |
| `douyin`、`kuaishou`、`xhs` | `id` |

单条快照用 `GET /data/{platform}/{item_id}`。虎牙列表可用 `include_media=false` 省略头像和封面，再用 `GET /data/huya/images?rooms=1,2` 批量获取，去重后最多 200 个房间。

## 增量日志

`GET /logs?task=log_cleanup&lines=200` 返回 `{lines, cursor, reset}`，省略 `task` 读取主日志。首次从文件尾部读取，后续附上上次返回的 `cursor`。切换来源时丢弃旧游标，收到 `reset=true` 时清空旧窗口。单次最多 1,000 行、256 KiB，未写完的末行留待下次读取。

## 健康与错误

健康检查位于根路径。`GET /health/live` 检查进程，`GET /health/ready` 检查本地 SQLite 和执行服务，就绪返回 200，未就绪返回 503。

错误说明见 `error` 或 `detail`。401 表示未登录，403 表示来源或 CSRF 校验失败，409 表示配置冲突，413 表示请求体过大，422 表示字段错误，429 表示登录限流。校验错误可按 `fields[].path` 和 `message` 定位。503 可能表示队列已满、服务尚未就绪或浏览器依赖缺失，重试时参考 `Retry-After`。

## 性能指标

`/api/v1/metrics` 仅供已登录管理员使用。数据保存在当前进程内，重启后清零。没有向外部监控提供商发送数据。

- `routes` 按 HTTP 方法与路由模板统计。每组 P50、P95、P99 使用最近 1024 个请求的完整处理耗时。状态码和 5xx 比例累计统计，`qps_60s` 使用最近 60 个秒桶的请求数除以 60。启动未满一分钟时包含空桶。
- `jobs` 记录触发、提交、去重、拒绝、错过触发窗口及实际任务终态。运行中同步操作超时后，`sync_draining` 表示仍待线程退出的数量。此时同任务仍会去重。
- `mysql_pool` 未启用时为 null。数据库锁持有、连接获取、查询和同步任务线程等待使用最近 1024 个样本，单位为毫秒。无样本返回 null。API 响应的 `X-Request-ID` 可与慢请求日志关联。
- `/overview` 原有 `p95_ms` 仍为任务耗时。网页与调度服务一同启动时，`/health/ready` 还检查调度器、执行服务和实际数据查询。独立 UI 测试服务器不要求调度器。
