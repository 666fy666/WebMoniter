# 用青龙运行单次任务

青龙用环境变量提供配置，用面板 Cron 控制运行时间，用 [QLAPI](https://qinglong.online/guide/user-guide/built-in-api) 发送通知。CLI 执行一次后退出。已由青龙调度的签到或续期任务，请在 Web 端关闭，避免重复执行。

## 以贴吧签到为例

1. 在[青龙面板](https://github.com/whyour/qinglong)订阅完整仓库 `https://github.com/666fy666/WebMoniter`，或克隆到脚本目录。保留 `src/`、`pyproject.toml` 和 `uv.lock`。
2. 在仓库根目录使用 Python 3.11 和 uv 安装依赖，列出可运行的任务。

```bash
uv sync --locked --no-install-project
.venv/bin/python -m src.ql --list
```

3. 在「环境变量」新增 `WEBMONITER_TIEBA_ENABLE=true`，并把含 `BDUSS` 的[登录 Cookie](guides/config.md#credentials)填入 `WEBMONITER_TIEBA_COOKIE`。
4. 在「定时任务」设置命令和 Cron。例如每日 08:10 用 `10 8 * * *`。替换下面的项目路径。

```bash
cd /path/to/WebMoniter && .venv/bin/python -m src.ql tieba_checkin
```

5. 在「系统设置 → 通知设置」选择接收方式。手动执行会真实签到，请先检查今日记录。

雨云和 iKuuu 另需 `uv sync --locked --no-install-project --extra rainyun` 及[浏览器运行环境](guides/tasks/browser.md)。执行命令要使用安装了依赖的同一个 Python。

<a id="task-ids"></a>

## 任务 ID 与环境变量

命令中的任务 ID 和变量前缀可能不同。变量名按 `WEBMONITER_前缀_字段` 拼接，每项用 `ENABLE=true` 启用。`TIME` 不代替青龙的 Cron。微博 Cookie 刷新和 Demo 不支持此入口。

| 任务 | CLI 任务 ID | 前缀 | 账号或参数字段 |
|---|---|---|---|
| [日志清理](guides/tasks/utilities.md#log-cleanup) | `log_cleanup` | `LOG_CLEANUP` | 无需凭据 |
| [iKuuu 签到](guides/tasks/browser.md#checkin) | `ikuuu_checkin` | `CHECKIN` | `EMAIL`、`PASSWORD`、`ACCOUNTS` |
| [百度贴吧签到](guides/tasks/community.md#tieba) | `tieba_checkin` | `TIEBA` | `COOKIE`、`COOKIES` |
| [微博超话签到](guides/tasks/checkin.md#weibo-chaohua) | `weibo_chaohua_checkin` | `WEIBO_CHAOHUA` | `COOKIE`、`COOKIES` |
| [雨云签到](guides/tasks/browser.md#rainyun) | `rainyun_checkin` | `RAINYUN` | `USERNAME`、`PASSWORD`、`API_KEY`（可选）、`ACCOUNTS` |
| [恩山论坛签到](guides/tasks/community.md#enshan) | `enshan_checkin` | `ENSHAN` | `COOKIE`、`COOKIES` |
| [富贵论坛签到](guides/tasks/community.md#fg) | `fg_checkin` | `FG` | `COOKIE`、`COOKIES` |
| [阿里云盘签到](guides/tasks/cloud.md#aliyun) | `aliyun_checkin` | `ALIYUN` | `REFRESH_TOKEN`、`REFRESH_TOKENS` |
| [什么值得买签到](guides/tasks/rewards.md#smzdm) | `smzdm_checkin` | `SMZDM` | `COOKIE`、`COOKIES` |
| [值得买每日抽奖](guides/tasks/rewards.md#zdm-draw) | `zdm_draw` | `ZDM_DRAW` | `COOKIE`、`COOKIES` |
| [天翼云盘签到](guides/tasks/cloud.md#tyyun) | `tyyun_checkin` | `TYYUN` | `USERNAME`、`PASSWORD`、`ACCOUNTS` |
| [小米社区签到](guides/tasks/community.md#miui) | `miui_checkin` | `MIUI` | `ACCOUNT`、`PASSWORD`、`ACCOUNTS` |
| [爱奇艺签到](guides/tasks/community.md#iqiyi) | `iqiyi_checkin` | `IQIYI` | `COOKIE`、`COOKIES` |
| [联想乐豆签到](guides/tasks/rewards.md#lenovo) | `lenovo_checkin` | `LENOVO` | `ACCESS_TOKEN`、`ACCESS_TOKENS` |
| [丽宝乐园签到](guides/tasks/rewards.md#lbly) | `lbly_checkin` | `LBLY` | `REQUEST_BODY`、`REQUEST_BODIES` |
| [品赞代理签到](guides/tasks/cloud.md#pinzan) | `pinzan_checkin` | `PINZAN` | `ACCOUNT`、`PASSWORD`、`ACCOUNTS` |
| [达美乐任务](guides/tasks/rewards.md#dml) | `dml_checkin` | `DML` | `OPENID`、`OPENIDS` |
| [小茅预约（i茅台）](guides/tasks/rewards.md#xiaomao) | `xiaomao_checkin` | `XIAOMAO` | `TOKEN`、`MT_VERSION`、`TOKENS` |
| [一点万象签到](guides/tasks/rewards.md#ydwx) | `ydwx_checkin` | `YDWX` | `DEVICE_PARAMS`、`TOKEN`、`ACCOUNTS` |
| [星空代理签到](guides/tasks/cloud.md#xingkong) | `xingkong_checkin` | `XINGKONG` | `USERNAME`、`PASSWORD`、`ACCOUNTS` |
| [Freenom 续期](guides/tasks/cloud.md#task-freenom) | `freenom_checkin` | `FREENOM` | `ACCOUNTS` |
| [天气推送](guides/tasks/utilities.md#weather) | `weather_push` | `WEATHER` | `CITY_CODE` |
| [千图网签到](guides/tasks/community.md#qtw) | `qtw_checkin` | `QTW` | `COOKIE`、`COOKIES` |
| [夸克网盘签到](guides/tasks/cloud.md#kuake) | `kuake_checkin` | `KUAKE` | `COOKIE`、`COOKIES` |
| [科技玩家签到](guides/tasks/community.md#kjwj) | `kjwj_checkin` | `KJWJ` | `ACCOUNTS` |
| [帆软社区签到](guides/tasks/community.md#fr) | `fr_checkin` | `FR` | `COOKIE` |
| [999 健康任务](guides/tasks/rewards.md#nine-nine-nine) | `nine_nine_nine_task` | `NINE_NINE_NINE` | `TOKENS` |
| [福彩抽奖](guides/tasks/rewards.md#zgfc) | `zgfc_draw` | `ZGFC` | `TOKENS` |
| [双色球通知](guides/tasks/utilities.md#ssq-500w) | `ssq_500w_notice` | `SSQ_500W` | 无需凭据 |

帆软使用单个账号。设置 `WEBMONITER_FR_ENABLE=true`，将完整 Cookie 填入 `WEBMONITER_FR_COOKIE`，执行 `.venv/bin/python -m src.ql fr_checkin`。

## 多账号和特殊字段

- `COOKIES` 用竖线分隔完整的 Cookie，也可填 JSON 字符串数组。例：`WEBMONITER_TIEBA_COOKIES=第一份Cookie|第二份Cookie`。
- `ACCOUNTS` 填 JSON 数组，键名见上表对应任务。iKuuu 示例为 `[{"email":"user@example.com","password":"示例密码"}]`。
- 阿里云盘的 `REFRESH_TOKENS`、联想的 `ACCESS_TOKENS` 等简单列表可用英文逗号或竖线分隔。小茅记录和丽宝 JSON 本身含逗号时，请使用单值 `TOKEN`、`REQUEST_BODY`。
- 雨云仅签到时不要填写 `API_KEY`，提供密钥可能触发[自动续费](guides/tasks/browser.md#rainyun)。

若日志提示 `QLAPI` 不可用，先确认任务由青龙面板执行。普通本地终端没有青龙注入的通知对象。
