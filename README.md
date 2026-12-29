<div align="center">

# WebMoniter

**多平台监控签到 · 开播提醒 · 多渠道推送**

<sub>监控 · 签到 · 开播提醒 · 推送 · 定时任务 · 配置热重载</sub>

[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](LICENSE)
[![FastAPI](https://img.shields.io/badge/FastAPI-Web%20UI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Docker](https://img.shields.io/badge/Docker-multi--arch-2496ED?style=flat-square&logo=docker&logoColor=white)](https://hub.docker.com/r/fengyu666/webmoniter)
[![APScheduler](https://img.shields.io/badge/APScheduler-scheduler-blueviolet?style=flat-square)](https://apscheduler.readthedocs.io/)
[![uv](https://img.shields.io/badge/uv-package%20manager-DE5FE9?style=flat-square)](https://docs.astral.sh/uv/)
[![docs](https://img.shields.io/badge/docs-online-1997B5?style=flat-square&logo=readme&logoColor=white)](https://666fy666.github.io/WebMoniter/)
[![GitHub Stars](https://img.shields.io/github/stars/666fy666/WebMoniter?style=flat-square&logo=github)](https://github.com/666fy666/WebMoniter/stargazers)
[![GitHub Forks](https://img.shields.io/github/forks/666fy666/WebMoniter?style=flat-square&logo=github)](https://github.com/666fy666/WebMoniter/forks)
[![GitHub Last Commit](https://img.shields.io/github/last-commit/666fy666/WebMoniter?style=flat-square&logo=github)](https://github.com/666fy666/WebMoniter/commits/main)
[![Docker Pulls](https://img.shields.io/docker/pulls/fengyu666/webmoniter?style=flat-square&logo=docker)](https://hub.docker.com/r/fengyu666/webmoniter)
[![Docker Image Version](https://img.shields.io/docker/v/fengyu666/webmoniter/latest?style=flat-square&logo=docker&label=latest)](https://hub.docker.com/r/fengyu666/webmoniter/tags)
[![Docker Image Size (latest)](https://img.shields.io/docker/image-size/fengyu666/webmoniter/latest?style=flat-square&logo=docker&label=latest%20size)](https://hub.docker.com/r/fengyu666/webmoniter/tags)
[![Docker Image Size (full)](https://img.shields.io/docker/image-size/fengyu666/webmoniter/full?style=flat-square&logo=docker&label=full%20size)](https://hub.docker.com/r/fengyu666/webmoniter/tags)
[![GitHub Release](https://img.shields.io/github/v/release/666fy666/WebMoniter?style=flat-square&logo=github&label=EXE)](https://github.com/666fy666/WebMoniter/releases/latest)

**中文** · [English](docs/README.en-US.md) · [Español](docs/README.es-ES.md) · [日本語](docs/README.ja-JP.md) · [한국어](docs/README.ko-KR.md)

[文档站](https://666fy666.github.io/WebMoniter/) ·
[安装](docs/installation.md) ·
[配置](docs/guides/config.md) ·
[API](docs/API.md) ·
[二次开发](docs/SECONDARY_DEVELOPMENT.md) ·
[Releases](https://github.com/666fy666/WebMoniter/releases/latest)

**代码仓库**：[GitHub](https://github.com/666fy666/WebMoniter) · [GitCode](https://gitcode.com/qq_35720175/WebMoniter)

</div>

---

## 简介

WebMoniter 是一个基于 Python、FastAPI 和 APScheduler 的任务系统，用于统一管理：

- 平台监控：虎牙、微博、哔哩哔哩、抖音、快手、斗鱼、小红书。
- 定时任务：微博 Cookie 刷新、iKuuu、贴吧、微博超话、雨云、阿里云盘、Freenom、天气推送等 **30 个**签到/提醒任务（另含 `demo_task` 示例；清单见 `src/jobs/metadata.py` 的 `TASK_SPECS`）。
- 多渠道推送：企业微信、钉钉、飞书、Telegram、Bark、WxPusher、邮件等 **18 种** type。
- Web 管理：配置、任务、数据、日志、账户与外观；桌面侧栏与顶部路径导航，移动端底部导航。支持明暗主题、键盘操作和系统减少动效偏好，详见 [Web 管理界面](docs/guides/web-ui.md)。

配置支持热重载，修改 `config.yml` 后通常约 5 秒内生效。

---

## 功能一览

界面与功能说明见 [文档首页](docs/index.md) 和 [Web 管理界面](docs/guides/web-ui.md)。

<details>
<summary><strong>展开更多项目展示</strong></summary>

### 支持平台

| 平台 | type | 动态 | 开播/下播 |
|:--:|:--:|:--:|:--:|
| 虎牙 | `huya` | 否 | 是 |
| 微博 | `weibo` | 是 | 否 |
| 哔哩哔哩 | `bilibili` | 是 | 是 |
| 抖音 | `douyin` | 否 | 是 |
| 快手（待实测） | `kuaishou` | 否 | 是 |
| 斗鱼 | `douyu` | 否 | 是 |
| 小红书 | `xhs` | 是 | 否 |

### 定时任务节选

| 任务 | 配置节点 | 默认时间 |
|:--:|:--:|:--:|
| 日志清理 | `log_cleanup` | 02:10 |
| 微博 Cookie 刷新 | `weibo` | 21:00 |
| iKuuu 签到 | `checkin` | 08:00 |
| 雨云签到 | `rainyun` | 08:30 |
| 贴吧签到 | `tieba` | 08:10 |
| 微博超话 | `weibo_chaohua` | 23:45 |
| 阿里云盘 | `aliyun` | 05:30 |
| 天气推送 | `weather` | 07:30 |

### 推送通道节选

| 通道 | type | 图文 |
|:--:|:--:|:--:|
| 企业微信群机器人 | `wecom_bot` | 是 |
| 钉钉机器人 | `dingtalk_bot` | 是 |
| 飞书机器人 | `feishu_bot` | 否 |
| Telegram | `telegram_bot` | 是 |
| WxPusher | `wxpusher` | 是 |
| Bark | `bark` | 否 |
| PushPlus | `pushplus` | 是 |

</details>

---

## 快速开始

需要 Docker 与 Compose。默认使用 **full** 镜像（含浏览器与 OCR）；仅 HTTP 任务可改用精简镜像，见 [镜像选择](docker/README.md#image-selection)。

### Docker Compose

<a id="docker-first-deploy"></a>

```bash
git clone https://github.com/666fy666/WebMoniter.git
cd WebMoniter
cp config/config.yml.sample config.yml
mkdir -p data logs
docker compose up -d
```

<a id="docker-first-use"></a>

1. 在部署主机打开 <http://127.0.0.1:8866>，远程访问请使用 HTTPS 反代或 SSH 隧道。
2. 首次使用 `admin` 登录。未设置 `WEBMONITER_ADMIN_PASSWORD` 时，从部署主机的 `data/initial_password.txt` 读取随机初始密码，改密后该文件自动删除。已有账户沿用原密码。
3. 在「配置管理」填写推送渠道、账号或 Cookie、监控目标，启用需要的任务后保存。修改约 5 秒生效。

样例里部分监控默认开启，请换成真实 Cookie / 目标，或先关闭暂不使用的任务。微博 Cookie：登录 [微博网页版](https://weibo.com) → F12 → Network → 复制请求头 Cookie，填入 `weibo.cookie`。也可启用 CookieCloud 自动同步，见 [Cookie 说明](docs/guides/tasks/monitors.md) 与 [CookieCloud](docs/guides/tasks/checkin.md#使用-cookiecloud-自动同步)。

升级后端口默认仅绑定本机，需直接访问时请显式设置 `WEBMONITER_BIND_IP`，并限制允许的来源。HTTPS、SSH 隧道与目录权限见 [部署指南](docs/DEPLOYMENT.md)。Ubuntu 缺少 Docker 时，准备好 `config.yml` 后可运行 `bash install.sh docker`。

常用命令均在仓库根目录执行：

| 目的 | 命令 |
|---|---|
| 查看状态 | `docker compose ps` |
| 查看日志 | `docker compose logs --tail=100 -f web-monitor` |
| 更新 | `git pull --ff-only && docker compose up -d --pull always` |
| 停止 | `docker compose stop` |
| 删除容器（保留数据） | `docker compose down` |

<a id="docker-update"></a>
<a id="docker-stop"></a>
<a id="docker-uninstall"></a>

配置与数据在仓库根目录的 `config.yml`、`data/`、`logs/`。彻底删除前先备份，再执行 `docker compose down` 并移除这三个路径。备份与回退见 [部署指南](docs/DEPLOYMENT.md)；未发布源码见 [本地构建](docker/README.md#local-build)。

### 其他方式

**Windows EXE**：从 [Releases](https://github.com/666fy666/WebMoniter/releases/latest) 下载压缩包，复制 `config.yml.sample` 为 `config.yml`，运行 `WebMoniter.exe`。

**源码运行（Linux）**：

```bash
git clone https://github.com/666fy666/WebMoniter.git
cd WebMoniter
bash install.sh source
```

仅 HTTP 任务可用 `bash install.sh source --no-browser`。详见 [安装说明](docs/installation.md)。

**青龙面板**：用环境变量配置，执行 `python -m src.ql <task_id>`。详见 [青龙指南](docs/QINGLONG.md)。

---

## 配置

首次部署请复制 `config/config.yml.sample` 为根目录 `config.yml`。源码安装脚本会自动生成该文件。Docker Compose 挂载根目录的 `config.yml`、`data/` 与 `logs/`。已有配置不会被覆盖，也可在 Web 配置页编辑。

配置项说明见：

- [配置说明](docs/guides/config.md)
- [监控与定时任务](docs/guides/tasks.md)
- [推送通道](docs/guides/push-channels.md)

---

## 功能入口

| 功能 | 文档 |
|---|---|
| 安装部署 | [docs/installation.md](docs/installation.md) |
| Web 管理界面 | [docs/guides/web-ui.md](docs/guides/web-ui.md) |
| 任务配置 | [docs/guides/tasks.md](docs/guides/tasks.md) |
| 监控任务 | [docs/guides/tasks/monitors.md](docs/guides/tasks/monitors.md) |
| 签到任务 | [docs/guides/tasks/checkin.md](docs/guides/tasks/checkin.md) |
| 推送通道 | [docs/guides/push-channels.md](docs/guides/push-channels.md) |
| REST API | [docs/API.md](docs/API.md) |
| 架构说明 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| 二次开发 | [docs/SECONDARY_DEVELOPMENT.md](docs/SECONDARY_DEVELOPMENT.md) |
| 常见问题 | [docs/faq.md](docs/faq.md) |

---

<details>
<summary><strong>开发说明</strong></summary>

开发环境、格式与类型检查、关键测试命令统一见 [开发指南](docs/SECONDARY_DEVELOPMENT.md#development-checks)。Node 仅用于前端构建与测试，生产不运行 Node 服务。

新增监控、定时任务或推送通道见 [二次开发指南](docs/SECONDARY_DEVELOPMENT.md)，模块边界、数据流和存储恢复见 [架构说明](docs/ARCHITECTURE.md)。任务、通道和配置节以 `src/jobs/metadata.py` 及运行时代码为准，关键测试检查注册完整性、配置映射及执行行为。

</details>

---

## 致谢

部分签到与推送思路参考了以下项目：

- [aio-dynamic-push](https://github.com/nfe-w/aio-dynamic-push)
- [only_for_happly](https://github.com/wd210010/only_for_happly)
- [RainyunCheckIn](https://github.com/FalseHappiness/RainyunCheckIn)
- [Rainyun-Qiandao](https://github.com/Jielumoon/Rainyun-Qiandao)

---

## 贡献者

- [666fy666](https://github.com/666fy666) — 维护者
- **Grok Bot** — AI 协作助手 / Contributor Bot

<p>
  <a href="https://github.com/666fy666/WebMoniter/graphs/contributors">
    <img src="https://contrib.rocks/image?repo=666fy666/WebMoniter" alt="Contributors" height="64" />
  </a>
  <img src="docs/assets/grok-bot-avatar.png" alt="Grok Bot" width="64" height="64" />
</p>

---

## 许可证

[MIT License](LICENSE)

<div align="center">

**如果这个项目对你有帮助，请给个 ⭐ Star！**

Made with ❤️ by [FY](https://github.com/666fy666)

</div>
