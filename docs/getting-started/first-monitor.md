# 运行第一个监控

用一个虎牙直播间验证采集与通知。已[登录 Web](../installation.md#login)后，准备好直播间号，例如 `https://www.huya.com/123456` 中的 `123456`。

## 1. 选择接收通知的地方

在「配置」添加一个[推送通道](../guides/push-channels.md)，起名为 `开播提醒`，填写凭据并保存。只想查看数据时可跳过这一步。已有通道时请注意，通道列表留空会使用所有启用的通道。

## 2. 添加直播间

进入虎牙监控模块，填写真实房间号，选择刚才的通道，启用并保存。若直接编辑 YAML，只更新 `huya` 节点。

```yaml
huya:
  enable: true
  rooms: "123456"
  concurrency: 1
  monitor_interval_seconds: 65
  push_channels: ["开播提醒"]
```

## 3. 核实结果

等待约 5 秒，在「任务」搜索“虎牙”，点击「运行」。完成后到「监控数据」核对主播和直播状态。

首次空表采集只建立基线。等到主播开播或下播，再检查是否收到提醒。遇到问题可查[执行结果](../faq.md#results)或[通知排障](../faq.md#delivery)。

[继续添加其他平台](../guides/tasks/monitors.md) · [查看全部任务](../guides/tasks.md)
