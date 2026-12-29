# 浏览器签到

使用 Docker `full` 镜像或[完整源码安装](../../installation.md#source)。手动配置需要 `uv sync --locked --extra rainyun`、Chrome/Chromium 和匹配的驱动。雨云需要图形环境，无显示器的 Linux 需准备 Xvfb，完整镜像已包含。

<a id="checkin"></a>

## iKuuu 签到

使用 `email` 和 `password`。仅一个账号时可直接写在 `checkin` 下。多账号用下列格式，站点地址由任务自动发现。

```yaml
checkin:
  enable: true
  time: "08:00"
  accounts:
    - email: "user@example.com"
      password: "登录密码"
```

登录需要进入已认证的用户页。若要求额外邮件验证或二步验证，先查看登录日志。手动部署缺少模型时，在仓库根目录运行以下命令。自定义模型目录用 `WEBMONITER_IKUUU_MODEL_DIR` 指定。

```bash
uv run --no-sync python -m src.tasks.ikuuu_models --directory data/models/ikuuu
```

<a id="rainyun"></a>

## 雨云签到

只签到时填账号密码即可。下例显式关闭自动续费。

```yaml
rainyun:
  enable: true
  time: "08:30"
  accounts:
    - username: "登录账号"
      password: "登录密码"
  auto_renew: false
```

!!! warning "续费会消耗积分"
    程序默认 `auto_renew: true`。若提供了账号的 `api_key` 且积分足够，符合条件的服务器会自动续费 7 天。`renew_threshold_days` 默认 7 天，`renew_product_ids` 留空时不限制产品。

需要续费时，在[雨云控制台](https://www.rainyun.com/)的账户设置获取 API 密钥，填入对应账号的 `api_key`，核对产品 ID 白名单后启用 `auto_renew`。实现参考 [Rainyun-Qiandao](https://github.com/Jielumoon/Rainyun-Qiandao)。
