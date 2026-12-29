# 扩展任务与通道

<a id="development-checks"></a>

## 开始前

先看[系统架构](ARCHITECTURE.md)，按[测试指南](development/testing.md)准备环境。最小定时任务示例在 `src/tasks/demo_task.py`，直播监控参考 `src/monitors/huya_monitor.py`，通道参考 `src/push_channel/demo.py`。

## 登记配置与元数据

1. 在 `config/config.yml.sample` 添加带注释的示例，在 `src/settings/config.py` 的 `AppConfig` 定义字段和校验规则。
2. 在 `src/settings/loader_specs.py` 登记 YAML 映射。多账号用 `MULTI_ACCOUNT_SPECS`，字符串列表用 `MULTI_STRING_SPECS`。单个 Cookie 只登记单值映射。
3. 在 `src/jobs/metadata.py` 的 `TASK_SPECS` 或 `MONITOR_SPECS` 添加 `TaskSpec`。模块发现清单和启用映射自动生成。

| 字段 | 用途 |
|---|---|
| `job_id`、`module`、`description`、`kind`、`config_section` | 注册身份、导入路径和界面展示；`kind` 为 `monitor` 或 `task` |
| `enable_field` | `AppConfig` 中的启用字段；有字段时需保证映射存在 |
| `time_field`、`default_time` | Cron 任务的时间字段及默认值 |
| `interval_field` | 监控间隔字段 |
| `push_field` | 通道名称列表字段，同时用于配置页通道控件关联 |
| `ql_prefix`、`ql_extra_env` | 青龙环境变量映射 |
| `plugin_only` | 插件配置任务标记，如 Demo |

## 定时任务

在 `src/tasks/` 实现异步入口和触发器函数，模块末尾调用 `register_task()`。定时触发器返回 `hour` 和 `minute`，可复用 `src/tasks/common.py` 中的时间解析和推送管理函数。

```python
register_task(
    "demo_task",
    run_demo_task_once,
    _get_demo_task_trigger_kwargs,
    description="二次开发示例任务",
)
```

- `run_on_startup` 默认开启。只允许按计划或手动执行时设为 `False`。
- `skip_if_run_today` 默认开启，只有返回 `TASK_SUCCESS` 才记为当天成功。部分成功、失败和跳过分别返回 `TASK_PARTIAL`、`TASK_FAILED` 和 `TASK_SKIPPED`。缺少返回值会记为失败。
- Web 手动运行调用 `original_run_func`，绕过当天成功检查。业务入口仍应检查开关、参数和依赖。
- 支持青龙时填写 `ql_prefix` 和 `ql_extra_env`，同步更新[环境变量表](QINGLONG.md#task-ids)，用 `python -m src.ql --list` 验证注册。

## 平台监控

1. 在 `src/monitors/` 继承 `BaseMonitor`，实现 `monitor_name`、`platform_name` 和 `run()`。需要筛选通道时提供 `push_channel_names`。
2. 用 `async with` 管理监控实例，入口返回 `await monitor.run()`。通过 `run_targets` 处理去重后的目标。确认无变化也返回 `True`，失败返回 `False` 或抛出异常，无目标返回 `TASK_SKIPPED`。
3. 用 `@snapshot` 包装单目标处理函数。一次变化先调用 `await self.save_snapshot(sql, params)`，再调用 `await self.send_push_news(...)`。有通知时由包装器统一提交，动态事件使用稳定的 `event_key`。
4. 模块末尾调用 `register_monitor()`，触发器返回 `{"seconds": ...}`。目标删除时需要清理旧数据的，更新 `src/settings/db_sync.py`。

## 数据表与 Web

用 `AsyncDatabase` 查询和写入，检查写入方法的布尔结果。命名参数支持 `%(room)s` 或 `:room`。条件更新和删除需提供主键或 `pk`，让[离线回放](ARCHITECTURE.md#database-design)能定位记录。

新增表同步维护 SQLite 的 `_init_tables()` 和 MySQL 的 `TABLE_SPECS`。加列时补齐两个后端的迁移逻辑，检查新库、旧库、离线写入和恢复。

新增数据页需维护 `src/web/data_support.py` 的查询、主键和行转换，以及 `frontend/src/views/Data.vue`。配置表单从 `/api/v1/config/metadata` 读取字段，仅在通用控件无法表达时扩展 `FieldEditor.vue`。

## 推送通道

实现 `PushChannel.push()`，在 `src/push_channel/__init__.py` 注册工厂，并更新 `PUSH_CHANNEL_SPECS` 和[通道文档](guides/push-channels.md)。富文本用 `RichTextBuilder` 构造，由管理器按渠道渲染和截断。

仅在投递完成后报告成功。发送失败应抛出异常，未投递时明确返回 `{"status": "skipped"}`。测试单个通道失败时其他通道仍能成功，以及重试不会重新发送已确认的消息。
