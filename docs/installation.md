# 选择安装方式

| 环境 | 适合场景 | 启动前准备 |
|---|---|---|
| [Docker Compose](DEPLOYMENT.md#first-start) | 服务器、NAS 常驻运行 | 先在仓库根目录准备 `config.yml` 和可写目录 |
| [Linux 源码](#source) | 调试或使用未发布的代码 | Git、Bash，安装脚本自动生成初始配置 |
| [Windows 发行包](#windows-package) | 本机运行 | 解压整个发行包，复制配置样例 |
| [青龙面板](QINGLONG.md) | 只运行单次任务，无需 Web | 在面板设置环境变量和 Cron |

<a id="source"></a>

## Linux 源码

```bash
git clone https://github.com/666fy666/WebMoniter.git
cd WebMoniter
bash install.sh source
```

脚本在 `.runtime/` 和 `.venv/` 准备工具、Python 3.11 依赖、前端、浏览器和模型，随后前台运行。首次生成的配置只启用日志清理，已有配置会保留。Ubuntu/Debian 缺少系统库时可能需要 sudo。

- 只用 HTTP 任务，可运行 `bash install.sh source --no-browser`。已有配置里的浏览器任务需先关闭。
- 只安装不启动，追加 `--prepare-only`。
- 自动安装浏览器支持 Linux x64。其他架构可设置 `CHROME_BIN` 和 `CHROMEDRIVER_PATH`。

<a id="windows-package"></a>

## Windows 发行包

从 [Releases](https://github.com/666fy666/WebMoniter/releases/latest) 下载并解压，在程序目录打开 PowerShell。

```powershell
if (-not (Test-Path .\config.yml)) { Copy-Item .\config.yml.sample .\config.yml }
notepad .\config.yml
.\WebMoniter.exe
```

样例中有已启用的监控。启动前替换示例目标和凭据，或先关闭这些任务。浏览器任务需要发行包提供相应依赖。

<a id="login"></a>

## 首次登录

在部署机器打开 <http://127.0.0.1:8866>。首次创建管理员时默认用户名为 `admin`。未指定初始密码时，请从部署主机的 `data/initial_password.txt` 读取随机密码，改密后文件会自动删除。请先限制访问来源，登录后立即到「账户」修改密码，再[运行第一个监控](getting-started/first-monitor.md)。

首次启动前也可用 `WEBMONITER_ADMIN_USERNAME` 和 `WEBMONITER_ADMIN_PASSWORD` 设置初始凭据。已有账户沿用原密码。无法访问时见[登录排障](faq.md#login)。

<a id="source-maintenance"></a>

## 源码更新与卸载

按 `Ctrl+C` 停止服务。若使用进程管理器，先暂停自动重启。备份配置和整个数据目录，以下命令适用于默认路径。

```bash
(
  set -eu
  umask 077
  backup="../webmoniter-$(date +%Y%m%d-%H%M%S)"
  mkdir "$backup"
  cp -a config.yml data "$backup/"
  printf '备份位置 %s
' "$backup"
)
```

确认备份完整后执行 `git pull --ff-only`，再运行原安装命令，保留之前的路径变量和 `--no-browser` 等选项。遇到本地修改冲突时先处理冲突。

仅清理构建环境可删除 `.venv/`、`.runtime/`、`frontend/node_modules/` 和 `frontend/dist/`。彻底卸载前确认外部备份可用，删除仓库会一并删除其中的配置、账户、数据和日志。
