# 测试与验证

从仓库根目录运行。后端使用 Python 3.11，前端使用 Node 24。完整浏览器签到依赖由 `rainyun` 依赖组安装。真实平台的账号、Cookie 和推送密钥不要写入测试夹具或提交到仓库。

## 后端与性能

```bash
uv sync --locked --extra dev --extra rainyun
uv run --no-sync ruff check .
uv run --no-sync pytest -q
uv run --no-sync python -m scripts.performance_regression
```

测试将配置、数据库、Cookie、会话和默认日志隔离在临时目录。Shell 安装和发布流程测试需要 Bash 和 jq。Windows 上可将 Git Bash 的 `bin` 和 jq 所在目录放入当前终端的 PATH。

性能脚本使用模拟监控目标、1 万条执行记录和合成图片，比较相同数据上的 SQL 耗时，检查目标并发和图片处理。容器测试单独参见[短测、长测和镜像体积](../DEPLOYMENT.md#container-checks)。

CI 在独立的 MySQL 服务上执行 `python -m scripts.mysql_regression`。本地复测只使用可丢弃的空库 `wm_ci_only` 和专用账号 `wm_ci`，设置 `WM_CI_MYSQL_PORT`、`WM_CI_MYSQL_PASSWORD` 后运行。脚本仅连接本机回环地址，验证镜像、外部增删改、连接拒绝、离线写入与恢复回放。

## 前端与浏览器

```bash
npm ci --prefix frontend
npm run format:check --prefix frontend
npm run test --prefix frontend
npm run build --prefix frontend
cd frontend
npx playwright install chromium
npm run test:e2e
```

开发时用 `npm run dev --prefix frontend` 将 API 转发到本机 Python 服务。生产构建包含 TypeScript 校验和 250 KiB 的 JS/CSS gzip 预算。Playwright 启动隔离的本地后端，串行执行桌面回归和移动端冒烟测试。Linux 缺少浏览器系统库时使用 `npx playwright install --with-deps chromium`。截图用于人工检查，不能替代实机验证。

## 文档站

回到仓库根目录运行以下命令。新增文档时，在 `docs/mkdocs.yml` 的 `nav` 中登记页面，使用相对 Markdown 路径连接文档，并保留已有外部入口。

```bash
uv sync --locked --extra docs --extra dev --extra rainyun
uv run --no-sync mkdocs build --strict -f docs/mkdocs.yml
uv run --no-sync mkdocs serve -f docs/mkdocs.yml
```

<a id="manual"></a>

## 手动验证清单

使用测试账号，避免触发实际续费、预约或重复通知。

- **会话**　刷新、重启、改密和退出后，检查当前设备与其他设备的登录状态。
- **配置**　覆盖慢网保存、并发修改冲突、多账号重排、密钥保留与清除。确认重复保存不推迟下次执行。
- **任务**　检查启停、重复提交、部分失败、超时和中断。监控要测试基线、状态变化、目标删除和缺图补偿。
- **界面**　检查分页、日志切换与轮转、隐藏标签后恢复、窄屏与软键盘、图片缩放和减少动效。
- **存储**　在隔离实例验证断线回放、外部数据变化、备份恢复及长时间运行。

<a id="fixtures"></a>

## 平台测试资料

资料保留各自采样时的环境和限制。离线样本无法证明当前平台的账号登录或直播状态转换一定成功。

- iKuuu　[初始样本](../assets/validation/ikuuu-model-evaluation-2026-10-02.json) · [文字样本](../assets/validation/ikuuu-word-followup-2026-10-02.json) · [九宫格与容器集成](../assets/validation/ikuuu-nine-integration-2026-10-02.json)
- 快手　[页面字段、短链和数据库测试](../assets/validation/kuaishou-runtime-2026-10-02.json) · [监控配置](../guides/tasks/monitors.md#kuaishou-monitor)
