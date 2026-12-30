# 通知、维护与示例

[任务索引](../tasks.md#scheduled) · [多账号写法](checkin.md#accounts) · [推送设置](../push-channels.md#routing)

天气和双色球通知按投递结果记录任务状态。全部通道成功时记为成功，部分通道失败时记为部分成功，没有可用通道或全部投递失败时记为失败。免打扰时段内记为跳过。

<a id="weather"></a>

## 天气推送

根据[城市代码](https://fastly.jsdelivr.net/gh/Oreomeow/checkinpanel@master/city.json)推送当日天气，下例为上海。请先[设置接收通道](../push-channels.md)。

```yaml
weather:
  enable: true
  city_code: "101020100"
  time: "07:30"
```

<a id="ssq-500w"></a>

## 双色球开奖通知

无需账号。只发送开奖和号码分析通知，不进行购彩。

```yaml
ssq_500w:
  enable: true
  time: "21:30"
```

<a id="log-cleanup"></a>

## 日志清理

`retention_days` 控制日志保留天数，默认 3 天。执行时会删除过期日志。

```yaml
log_cleanup:
  enable: true
  time: "02:10"
  retention_days: 3
```

<a id="demo-task"></a>

## 插件示例任务（Demo）

`plugins.demo_task` 用于验证任务注册和消息配置，默认关闭。详见[扩展指南](../../SECONDARY_DEVELOPMENT.md)。

```yaml
plugins:
  demo_task:
    enable: false
    time: "08:00"
    message: "Demo 定时任务执行完成"
```
