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
