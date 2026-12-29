# 按任务查找配置

点击任务名查看配置示例。监控按间隔采集，定时任务按每日时间运行。服务启动时只提交已启用且参加首轮的任务，微博 Cookie 刷新只按计划或手动触发。

定时任务默认当天成功后跳过后续自动执行。手动运行仍需启用任务，但会绕过当日成功检查。涉及续费、预约或抽奖时，请先确认平台记录。

[通用设置](tasks/checkin.md) · [分配通道](push-channels.md#routing) · [青龙任务 ID](../QINGLONG.md#task-ids) · [查看执行结果](../faq.md#results)

<a id="monitors"></a>

## 平台监控

| 平台 | 功能 | 配置节点 |
|:----:|:-----|:--------|
| [微博](tasks/monitors.md#weibo-monitor) | 监控用户最新动态 | `weibo` |
| [虎牙](tasks/monitors.md#huya-monitor) | 监控直播间开播/下播 | `huya` |
| [哔哩哔哩](tasks/monitors.md#bilibili-monitor) | 动态 + 开播/下播 | `bilibili` |
| [抖音](tasks/monitors.md#douyin-monitor) | 直播开播/下播 | `douyin` |
| [快手](tasks/monitors.md#kuaishou-monitor) | 直播开播/下播 | `kuaishou` |
| [斗鱼](tasks/monitors.md#douyu-monitor) | 直播开播/下播 | `douyu` |
| [小红书](tasks/monitors.md#xhs-monitor) | 用户最新笔记 | `xhs` |

<a id="scheduled"></a>

## 定时任务

| 任务 | 配置节点 | 默认时间 | 认证/说明 |
|:-----|:--------|:--------|:----------|
| [微博 Cookie 刷新](tasks/checkin.md#weibo) | `weibo` | 21:00 | CookieCloud 或浏览器续期 |
| [微博超话签到](tasks/checkin.md#weibo-chaohua) | `weibo_chaohua` | 23:45 | Cookie（XSRF-TOKEN） |
| [iKuuu 签到](tasks/browser.md#checkin) | `checkin` | 08:00 | 邮箱+密码 |
| [雨云签到](tasks/browser.md#rainyun) | `rainyun` | 08:30 | 账号+密码（api_key 可选续费） |
| [百度贴吧签到](tasks/community.md#tieba) | `tieba` | 08:10 | Cookie（BDUSS） |
| [恩山论坛签到](tasks/community.md#enshan) | `enshan` | 02:00 | Cookie |
| [天翼云盘签到](tasks/cloud.md#tyyun) | `tyyun` | 04:30 | 手机号+密码 |
| [阿里云盘签到](tasks/cloud.md#aliyun) | `aliyun` | 05:30 | refresh_token |
| [什么值得买签到](tasks/rewards.md#smzdm) | `smzdm` | 00:30 | Cookie |
| [值得买每日抽奖](tasks/rewards.md#zdm-draw) | `zdm_draw` | 07:30 | Cookie |
| [富贵论坛签到](tasks/community.md#fg) | `fg` | 00:01 | Cookie |
| [小米社区签到](tasks/community.md#miui) | `miui` | 08:30 | 账号+密码 |
| [爱奇艺签到](tasks/community.md#iqiyi) | `iqiyi` | 06:00 | Cookie |
| [联想乐豆签到](tasks/rewards.md#lenovo) | `lenovo` | 05:30 | access_token |
| [丽宝乐园签到](tasks/rewards.md#lbly) | `lbly` | 05:30 | 请求体 JSON |
| [品赞代理签到](tasks/cloud.md#pinzan) | `pinzan` | 08:00 | 账号+密码 |
| [达美乐任务](tasks/rewards.md#dml) | `dml` | 06:00 | openid |
| [小茅预约（i茅台）](tasks/rewards.md#xiaomao) | `xiaomao` | 09:00 | token 串 |
| [一点万象签到](tasks/rewards.md#ydwx) | `ydwx` | 06:00 | deviceParams+token |
| [星空代理签到](tasks/cloud.md#xingkong) | `xingkong` | 07:30 | 用户名+密码 |
| [Freenom 续期](tasks/cloud.md#task-freenom) | `freenom` | 07:33 | 邮箱+密码 |
| [天气推送](tasks/utilities.md#weather) | `weather` | 07:30 | 城市代码 |
| [千图网签到](tasks/community.md#qtw) | `qtw` | 01:30 | Cookie |
| [夸克网盘签到](tasks/cloud.md#kuake) | `kuake` | 02:00 | Cookie |
| [科技玩家签到](tasks/community.md#kjwj) | `kjwj` | 07:30 | 账号+密码 |
| [帆软社区签到](tasks/community.md#fr) | `fr` | 06:30 | Cookie |
| [999 健康任务](tasks/rewards.md#nine-nine-nine) | `nine_nine_nine` | 15:15 | Authorization |
| [福彩抽奖](tasks/rewards.md#zgfc) | `zgfc` | 08:00 | Authorization |
| [双色球通知](tasks/utilities.md#ssq-500w) | `ssq_500w` | 21:30 | 无需账号 |
| [日志清理](tasks/utilities.md#log-cleanup) | `log_cleanup` | 02:10 | 无 |
| [Demo 示例](tasks/utilities.md#demo-task) | `plugins.demo_task` | 08:00 | 无 |
