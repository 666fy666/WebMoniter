# GitHub Actions 检查与发布

| 工作流 | 执行内容 |
|---|---|
| [质量检查](workflows/quality.yml) | 后端 Ruff、pytest、性能和 MySQL 回归与前端格式、单测、构建和 Playwright 并行运行。`checks` 汇总分支保护状态 |
| [Docker 发布](workflows/docker-build-push.yml) | 原生 AMD64、ARM64 分别构建 slim、full。按 digest 拉取并检查架构、依赖和容器启动。全部验证成功后才发布多架构标签 |
| [Windows 打包](workflows/exe-build-release.yml) | 构建前端，用 PyInstaller 打包并生成 ZIP |
| [文档部署](workflows/docs.yml) | 使用锁文件约束安装文档依赖，构建 MkDocs 并发布到 GitHub Pages |
| [清理旧发布](workflows/cleanup-old-releases.yml) | 手动触发。运行前核对保留范围和目标仓库 |

## 触发与缓存

- PR 或主分支只有文档、Markdown 或 LICENSE 变更时跳过重型质量检查，保留 `checks`。Docker 发布仍运行完整验证。
- 同一 PR 或分支的新提交会取消过时检查。前端 `dist` 仅在缓存键完全匹配时复用，单测和浏览器回归照常运行。
- 镜像缓存按 `buildcache-{slim,full}-{amd64,arm64}` 隔离。分析构建耗时时，区分缓存命中、实际执行和排队等待。

## 本地复核

按[测试指南](../docs/development/testing.md)准备环境。修改工作流后，运行 `uv run --no-sync pytest -q src/tests/test_ci_workflows.py` 验证汇总门禁与发布保护。已安装 `actionlint` 时同时检查工作流语法。
