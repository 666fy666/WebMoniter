# Web 管理界面

桌面用左侧导航，手机用底部导航。页面隐藏后暂停轮询，返回时恢复。

| 页面 | 常用操作 |
|---|---|
| 概览 | 看最近活动、待处理任务和[性能指标](../faq.md#performance) |
| 任务 | 搜索任务，查看结果和下次执行时间，手动运行或跳到配置与日志 |
| 监控数据 | 切换平台、分页刷新，点击图片查看原图 |
| 配置 | 按模块设置目标、时间、账号和接收通道 |
| 日志 | 选择主日志或任务日志，暂停刷新并搜索已加载的最近 2,000 行 |
| 账户 | 修改密码、退出登录、切换主题与动效。修改密码会撤销其他会话 |

<a id="config-editing"></a>

## 保存配置

1. 在「配置」选中模块，编辑后点击「保存当前模块」。其他模块和请求期间的新编辑会保留。
2. 已设置的密码或 Cookie 留空可保留原值，输入新值会替换，使用清除操作才会删除。调整账号顺序后请核对对应关系。
3. 保存失败时按字段提示修正。若版本冲突，先记下自己的改动，重新加载后再合并保存。

**完整 YAML 包含明文凭据，保存会替换整份配置。** 只在可信设备查看，勿分享截图或内容。文件位置和生效时间见[配置说明](config.md#sources)。

<a id="manual-checks"></a>

## 界面示例

[桌面概览](../assets/screenshots/refactor-overview-desktop.png) · [手机概览](../assets/screenshots/refactor-overview-mobile.png) · [配置](../assets/screenshots/refactor-config-desktop.png) · [日志](../assets/screenshots/refactor-logs-desktop.png) · [账户](../assets/screenshots/refactor-account-dark-desktop.png) · [升级后自测](../development/testing.md#manual)
