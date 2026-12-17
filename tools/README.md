# 附加工具

## `regions.py` — 地区池探测

查询 URnetwork 当前的地区池，按在线提供商数量从多到少列出各国家/地区，用于在运行 `ur_draw.py` 前选择 `--region` 以及判断候选数量是否充足。

- 数据来源：`GET /network/provider-locations`，不需要账号或 API Key。
- 仅使用 Python 标准库，并从上一级目录导入公共层 `urcommon.py`；未把脚本复制到仓库根目录时，可通过 `python tools/regions.py` 从仓库根目录运行。
- 默认输出文本表格，每行包含地区代码、名称、提供商数量、是否稳定、是否强隐私和 `location_id`。

### 参数

| 参数 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `--min N` | 否 | `0` | 只显示 `provider_count` 大于等于 N 的地区；`0` 表示不按数量过滤 |
| `--privacy` | 否 | 关闭 | 只显示 `strong_privacy` 为真的地区 |
| `--json` | 否 | 关闭 | 输出 JSON 数组而不是文本表格，便于脚本继续处理 |
| `--cache PATH` | 否 | 空（不写文件） | 把拉取到的完整地区列表写入指定 JSON 文件，如 `locations_cli.json`；写入提示输出到 stderr。此脚本不会自动写入文件 |
| `--proxy URL` | 否 | 空（直连） | 拉取地区池时使用的 HTTP(S) 代理，如 `http://127.0.0.1:8080` |

`-h` / `--help` 显示帮助。参数顺序不影响结果：拉取成功后先按 `--privacy` 和 `--min` 过滤，再决定输出表格或 JSON；`--cache` 写入的是过滤前的完整列表。

### 示例

```powershell
# 在仓库根目录：列出全部地区，按提供商数量降序
python tools/regions.py

# 只查看提供商数量 >= 50 的地区
python tools/regions.py --min 50

# 只查看强隐私地区，并导出 JSON
python tools/regions.py --privacy --json

# 通过代理拉取，并同时保存完整地区池缓存
python tools/regions.py --proxy http://127.0.0.1:8080 --cache locations_cli.json
```

### 退出码

- `0`：拉取成功（即使过滤后没有匹配地区，也返回 `0`）。
- `2`：拉取失败，例如网络异常、非 200 响应或返回格式不符合预期。

> `locations_cli.json` 是运行时缓存，已被 `.gitignore` 忽略，不要提交实际探测结果。

## `decrypt_release.py` — 自动下载并解密账号 Release

自动从 GitHub Release 下载 `.json.gpg` 密文和 `.sha256` 校验文件，校验通过后调用 GPG 解密，并验证解密结果是可用的账号 JSON。它不会打印账号字段、口令或 GPG 的原始错误输出。

### 依赖

- Python 3.9+
- GnuPG（`gpg`）。Windows 未加入 PATH 时，脚本会尝试查找 Git 自带的 `gpg.exe`，也可以用 `--gpg` 或环境变量 `GPG_EXE` 指定；找不到时会以退出码 `2` 提示安装或指定路径。
- 下载 Release 资产需要访问 GitHub（公开仓库不需要令牌）。

### 参数

| 参数 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `--repo OWNER/REPO` | 否 | `xiefatcat/ur-gacha` | 要读取的 GitHub 仓库 |
| `--tag TAG` | 否 | 最新 Release | 指定要下载的 Release 标签；与 `--asset` 互斥 |
| `--asset PATH` | 否 | 空 | 不访问 GitHub，直接解密本地 `.json.gpg`；同目录必须有同名 `.sha256` 文件 |
| `--output PATH` | 否 | `accounts.json` | 解密后的账号 JSON 输出路径 |
| `--passphrase-file PATH` | 否 | 空（终端隐藏输入） | 从 UTF-8 文件读取单行口令；口令也可通过交互提示输入，不会进入命令行参数或日志 |
| `--gpg PATH` | 否 | 自动查找 | GPG 可执行文件路径 |
| `--force` | 否 | 关闭 | 允许覆盖已存在的输出文件；默认拒绝覆盖 |
| `--timeout SEC` | 否 | `90` | GitHub API 和资产下载的超时秒数 |

`-h` / `--help` 显示帮助。

### 示例

```powershell
# 交互式输入口令，解密最新 Release
python tools/decrypt_release.py

# 指定标签和输出文件；适合从口令文件读取口令的自动化环境
python tools/decrypt_release.py --tag urnet-1.2.0 --output D:\private\accounts.json --passphrase-file D:\private\passphrase.txt

# 离线解密已经下载好的密文和校验文件
python tools/decrypt_release.py --asset urnet-accounts-1.2.0.json.gpg --output accounts.json
```

Windows 交互输入口令时，如果终端没有回显，直接输入后按回车即可。不要使用 `echo 口令 | python ...` 这类管道，脚本不会把它当作交互输入。解密成功后会输出账号数量和输出路径，但不会显示邮箱、密码或 API Key。

### 退出码

- `0`：校验、解密和账号 JSON 验证成功。
- `2`：参数、网络、校验、GPG 解密或输出文件错误。
- `130`：用户中断。

> 解密得到的 `accounts.json` 包含真实邮箱、密码和 API Key，请保存在仓库外并确认 `.gitignore` 不会放行它。解密完成后不要把口令、账号文件或密文内容提交到仓库。
