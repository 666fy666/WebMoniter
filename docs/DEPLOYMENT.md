# Docker 部署与维护

[首次启动](#first-start) · [访问与 HTTPS](#https) · [备份与恢复](#backup-restore) · [更新](#update) · [回退](#rollback) · [停用](#stop-uninstall)

以下命令使用仓库根目录的 `compose.yaml`。已有部署请沿用原来的 `-f`、`-p` 和 `--env-file` 参数。切换版本前用 `docker compose config --quiet` 检查配置，核对实际挂载路径。不要同时启动多个调度实例操作同一份数据。

<a id="first-start"></a>

## 首次启动

### 1. 准备配置

```bash
git clone https://github.com/666fy666/WebMoniter.git
cd WebMoniter
[ -e config.yml ] || cp config/config.yml.sample config.yml
mkdir -p data logs
```

根目录的 `config.yml` 必须在启动容器前存在。**先编辑样例，关闭不用的任务，替换示例目标和凭据。** 需要自定义初始密码时，在根目录 `.env` 设置 `WEBMONITER_ADMIN_PASSWORD`。

<a id="permissions"></a>

### 2. 检查写入权限

容器以 `10001:10001` 运行。默认挂载关系如下。

| 宿主机 | 容器内 | 内容 |
|---|---|---|
| `./config.yml` | `/app/config/config.yml` | 任务、凭据和通知设置 |
| `./data/` | `/app/data/` | SQLite、账户、会话和媒体 |
| `./logs/` | `/app/logs/` | 主日志和任务日志 |

普通 Linux Docker 新部署可在编辑完配置后执行以下命令。已有数据、NAS、rootless Docker 或启用了用户映射的环境，请按实际 UID 和 ACL 授权，确保应用可读写，避免向所有用户开放权限。

```bash
sudo chown 10001:10001 config.yml data logs
sudo chmod 600 config.yml
sudo chmod 700 data logs
```

### 3. 启动并登录

默认镜像 `fengyu666/webmoniter:full` 包含浏览器、驱动、Xvfb 和模型。只运行 HTTP 任务时，可在 `.env` 设置 `WEBMONITER_IMAGE=fengyu666/webmoniter:latest` 使用精简版。

默认仅在 `127.0.0.1:8866` 发布服务。升级前若需继续通过内网地址直连，请在 `.env` 设置 `WEBMONITER_BIND_IP` 为指定的宿主机内网地址，限制防火墙来源。容器内部仍监听全部接口。有 Docker Compose 时执行以下命令。

```bash
docker compose up -d --pull always --wait --wait-timeout 180
docker compose ps
```

Ubuntu 22.04、24.04、26.04 缺少 Docker 时，可改用 `bash install.sh docker` 安装并启动，需要 root 或 sudo。启动后按[首次登录](installation.md#login)修改密码。等待超时先[查看日志](faq.md#access)。

## HTTPS

使用宿主机反代时保持默认端口绑定。将域名解析到服务器，允许 80 和 443 端口。在 `/etc/caddy/Caddyfile` 中用自己的域名替换示例。

```caddyfile
monitor.example.com {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8866
}
```

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

保持代理后的 Host 与浏览器 Origin 一致。确认 HTTPS 可用后，在 `.env` 设置 `WEBMONITER_SECURE_COOKIE=1` 并执行 `docker compose up -d --wait`。使用仓库的 `docker/Caddyfile` 时，需向 Caddy 服务提供 `WEBMONITER_DOMAIN`。

临时访问可在本机运行 `ssh -N -L 8866:127.0.0.1:8866 用户@服务器`，保持终端打开并访问 <http://127.0.0.1:8866>。HTTP 隧道使用 `WEBMONITER_SECURE_COOKIE=0`。

<a id="backup-restore"></a>

## 备份与恢复

### 停机备份

以下示例适用于正在运行的默认部署。归档包含敏感凭据，保存在仓库外。使用外部 MySQL 时应在停机期间另行备份主库。自定义挂载、Compose 覆盖文件和日志需按实际路径另存。

```bash
(
  set -eu
  umask 077
  backup="../webmoniter-backup-$(date +%Y%m%d-%H%M%S)"
  mkdir "$backup"
  id=$(docker compose ps -q web-monitor)
  test -n "$id"
  image=$(docker inspect --format '{{.Image}}' "$id")
  printf '%s
' "$image" > "$backup/image-id.txt"
  docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$image" > "$backup/digests.txt"
  docker compose stop
  set -- compose.yaml config.yml data
  if [ -f .env ]; then set -- "$@" .env; fi
  sudo tar -czf - "$@" > "$backup/state.tar.gz"
  tar -tzf "$backup/state.tar.gz" > "$backup/files.txt"
  docker compose start
  printf '备份位置 %s
' "$backup"
)
```

检查 `files.txt` 和归档大小。若复制失败，服务可能仍处于停止状态，处理错误后用 `docker compose start` 恢复。备份整个数据目录可保留 SQLite 的 WAL 等配套文件。

### 恢复

在**空的恢复目录**中使用自己验证过的归档。先停原服务，避免重复运行任务。示例适用于默认 Linux 挂载，先替换备份路径。

```bash
backup="../webmoniter-backup-实际时间戳"
tar -tzf "$backup/state.tar.gz"
sudo tar -xzpf "$backup/state.tar.gz"
```

核对 `.env`、镜像版本、文件权限和端口。若归档内的 `.env` 由 root 持有，应使用有读取权限的账户操作。恢复配套 MySQL 数据后执行 `docker compose up -d --wait`，用原账户检查任务、历史记录和媒体。不要向运行中的数据库覆盖文件。

<a id="update"></a>

## 更新版本

先[备份](#backup-restore)。如固定了版本或 digest，先调整 `.env` 中的 `WEBMONITER_IMAGE`。以下操作会短暂中断服务。

```bash
git pull --ff-only
docker compose up -d --pull always --wait --wait-timeout 180
docker compose logs --tail=100 web-monitor
curl -fsS http://127.0.0.1:8866/health/ready
```

逐条执行，遇错先排查。`git pull` 更新仓库，`up --pull always` 拉取并应用镜像。只重启容器仍使用原镜像。若宿主机编辑器替换了挂载的配置文件，容器仍读到旧内容时可执行 `docker compose up -d --force-recreate --wait`。

<a id="rollback"></a>

## 版本回退

停止服务。根据 `digests.txt` 在 `.env` 指定原镜像的完整引用，配合原版本的 Compose 设置重新启动。若存储格式发生变化，先恢复配套备份。

本地镜像没有 digest 时，可用 `image-id.txt` 中保留的镜像 ID 重新打标签，按[本地构建](#build)方式启动。确认升级成功前保留旧镜像。

<a id="stop-uninstall"></a>

## 停止与卸载

| 目的 | 命令 |
|---|---|
| 暂停和恢复 | `docker compose stop`、`docker compose start` |
| 重启原容器 | `docker compose restart` |
| 移除容器和项目网络 | `docker compose down` |
| 重新创建容器 | `docker compose up -d --wait` |

默认部署的配置、数据和日志保存在宿主机。`down` 后这三个路径仍在。彻底卸载时，先确认备份可用，再按需移除它们、`.env`、源码和反代配置。**删除仓库也会删除仓库内的数据。** 旧部署若使用命名卷，`down -v` 可能永久删除卷，勿用它更新或排障。

## 资源限制

根目录 Compose 默认限制 1.75 CPU、1,536 MiB 内存、256 个 PID 和 256 MiB 共享内存。软预留 512 MiB，内存与 Swap 合计上限 2,048 MiB，额外 Swap 依赖宿主机配置。停止宽限期为 30 秒。Docker 日志按 10 MB × 3 轮转。资源紧张时先看[性能指标](faq.md#performance)。

<a id="build"></a>

## 本地构建

未发布的代码需自行构建。任选一个目标，再将 `.env` 的 `WEBMONITER_IMAGE` 设为对应本地标签。

```bash
docker build --target slim -f docker/Dockerfile -t webmoniter:local-slim .
docker build --target full -f docker/Dockerfile -t webmoniter:local-full .
```

未指定 `--target` 时构建 slim。已有模型镜像可通过 `--build-arg MODEL_SOURCE=镜像名` 复用 `/app/models`，仍需通过完整性校验。更新本地镜像后运行 `docker compose up -d --pull never --wait --wait-timeout 180`。

<a id="container-checks"></a>

## 本机 API 回归

在已安装开发依赖的仓库根目录执行 `python -m scripts.api_benchmark`。脚本在临时目录中创建独立配置、200 条无头像微博记录和随机凭据，调度器暂停。三个本机客户端预热后，每条路由分别请求 334 次，共 1002 个样本，任何非成功响应都会导致命令失败。输出含 P50/P95/P99、混合 QPS、服务进程 CPU 和采样峰值 RSS。可用 `--rounds 15` 快速检查。冷缓存和混合头像命中率另用 `python -m scripts.performance_regression` 测试。

## 容器验证

在安装了 Docker 和 Python 3.11 的机器上执行。基准脚本使用临时容器、随机密码和模拟数据。短测用 `60` 秒，24 小时长测改为 `86400`。

```bash
python scripts/container_benchmark.py --image webmoniter:local-full --seconds 60 --output /tmp/webmoniter-benchmark.json
python scripts/image_report.py 旧镜像 新镜像 --output /tmp/webmoniter-sizes.json
```

第二条命令中的两个镜像名需替换为实际标签。

## 性能调优和回滚

使用一个应用进程和一个调度器。容器默认时区为 Asia/Shanghai，源码启动时使用宿主机本地时区。任务触发器和当日执行标记应使用相同业务时区。调度触发错过 1 秒的默认行为保持不变，先观察 `/api/v1/metrics` 的 misfire 与排队数据。已开始并以中断或超时结束的业务定时任务会跳过重启首轮，核实外部执行结果后可手动触发，下次计划时间仍正常执行。

- `WEBMONITER_AVATAR_CACHE=0` 可关闭微博列表头像缓存。默认最多 2048 个目录，存在和缺失分别缓存 300 和 30 秒。单条记录实时查询。目录配额仍以实际扫描为准。
- `WEBMONITER_PRIVATE_MEDIA=1` 限制本地微博媒体仅登录用户访问，返回 private, no-store。默认值 0 保留公开链接兼容性。切换前确认外部通知图片引用，并处理此前缓存的公开图片。
- Docker 通过 `.env` 设置开关后执行 `docker compose up -d --wait`。源码启动时通过进程环境设置并重启。首次启动请保护数据目录，读取随机密码后立即改密。已有弱密码不会自动轮换。
- 升级前保存当前镜像摘要、配置及一致性数据库备份。先在隔离数据上验证。回滚时将 `WEBMONITER_IMAGE` 指向已验证的旧镜像摘要，保留强密码与本机绑定，确认旧 Compose 文件仍限制端口，再重新启动单实例。不要用旧备份覆盖升级后的业务写入。
- 观察 5xx、延迟分位、线程排队、任务事件和容器内存。分路由基准按固定数据量、相同并发和相同资源重复三轮，长测使用 86400 秒。容器脚本每分钟采样 cgroup 内存，占用含文件缓存，不等同进程 RSS。
