# ur-gacha

一组纯 Python 标准库实现的 URnetwork 工具：

- `ur_register.py`：注册账号，并支持从检查点续跑。
- `ur_draw.py`：按地区抽取并筛选出口，导出 Clash 配置。
- `urcommon.py`：两套工具共用的接口封装。

## 环境

- Python 3.9+
- 可用的 `curl.exe`（当前实现通过系统命令行调用 curl）
- 一个兼容的临时邮箱服务（注册机使用）

## 配置邮箱

仓库不包含任何邮箱地址或管理凭据。先复制示例配置并填入自己的邮箱服务参数：

```powershell
Copy-Item mail_config.example.json mail_config.json
```

编辑本地的 `mail_config.json`：

```json
{
  "api_base": "https://mail.example.com",
  "domain": "example.com",
  "admin_auth": "replace-with-your-mail-admin-token"
}
```

字段说明：

| 字段 | 含义 |
|---|---|
| `api_base` | 邮箱服务接口根地址，调用 `/admin/new_address` 和 `/api/mails` |
| `domain` | 新建临时邮箱使用的域名 |
| `admin_auth` | 管理接口的 `x-admin-auth` 请求值 |

也可以通过环境变量 `UR_MAIL_CONFIG` 指向其他位置的配置文件。`mail_config.json` 已被忽略，请勿提交真实配置。

## 使用

```powershell
# 注册 1 个账号并写入 accounts.json
python ur_register.py --count 1 --out accounts.json

# 抽取 1 个美国地区节点，导出 Clash YAML 和节点明细 JSON
python ur_draw.py --nodes 1 --accounts accounts.json --region us --out clash-us.yaml
```

注册机默认把续跑状态写入 `accounts.register-state.json`；注册过程中可能保存邮箱令牌等阶段性敏感信息，请妥善保管并避免提交。

抽卡机默认还写入 `clash-us.json` 和 `clash-us.tried.json`；这些运行产物均已被忽略。更多参数见 `python ur_register.py --help` 与 `python ur_draw.py --help`。

## 发布范围

仓库只包含 `ur_register.py`、`ur_draw.py`、`urcommon.py`、邮箱配置示例和本说明。账号文件、邮箱配置、代理/节点配置、令牌、缓存、日志及归档都不纳入版本控制。
