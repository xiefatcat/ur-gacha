# ur-gacha

一组纯 Python 标准库实现的 URnetwork 工具：

- `ur_register.py`：注册账号，并支持从检查点续跑。
- `ur_draw.py`：按地区抽取并筛选出口，导出 Clash 配置。
- `urcommon.py`：两套工具共用的接口封装。
- `tools/regions.py`：附加的地区池探测工具，详见 [`tools/README.md`](tools/README.md)。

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
| `api_base` | 邮箱服务接口根地址，调用 `POST /admin/new_address` 和 `GET /api/mails` |
| `domain` | 新建临时邮箱使用的域名 |
| `admin_auth` | 管理接口 `/admin/new_address` 的 `x-admin-auth` 请求值 |

默认读取脚本同目录的 `mail_config.json`；也可以通过环境变量 `UR_MAIL_CONFIG` 指向其他路径。配置文件缺失、地址不是 HTTP(S) URL 或任一字段为空时，注册机会在联网前报错退出。`mail_config.json` 已被忽略，请勿提交真实配置。

## 注册机参数

`ur_register.py` 的 7 个命令行参数：

| 参数 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `--count N` | 是 | 无 | 本次要新注册并写入账号文件的账号数量，必须大于 0；不是账号文件的总条数 |
| `--out PATH` | 是 | 无 | 完整账号 JSON 输出路径，顶层为数组，新账号追加写入；须与续跑状态文件不同 |
| `--proxy URL` | 否 | 空（直连） | 注册流程及启动自检使用的 HTTP(S) 代理，格式如 `http://user:pass@host:port` |
| `--prefix PREFIX` | 否 | `urnet` | 账号用户名、网络名和临时邮箱名的基础前缀；用户名由前缀、序号和 4 位随机小写字母组成 |
| `--wait-code SEC` | 否 | `300` | 单个账号等待验证码的最长秒数，必须大于 0；等待期间轮询邮箱并可能重发验证码 |
| `--max-fail N` | 否 | `3` | 连续失败达到 N 次后停止本次运行，必须大于 0；成功一次会把连续失败次数清零 |
| `--state PATH` | 否 | 由 `--out` 派生 | 断点续跑状态 JSON 路径；默认把账号文件的后缀替换为 `.register-state.json`，例如 `accounts.json` → `accounts.register-state.json` |

示例：

```powershell
python ur_register.py --count 1 --out accounts.json
python ur_register.py --count 2 --out accounts.json --proxy http://127.0.0.1:8080 --prefix demo --wait-code 180 --max-fail 2 --state accounts.register-state.json
```

每个远端阶段成功后都会写入续跑状态。中断后再次运行同一命令会从检查点继续；续跑文件可能包含邮箱令牌等阶段性敏感信息，账号文件写成功后该状态文件会被删除。`accounts.json` 只记录完整账号，`--out` 与 `--state` 解析到同一路径时会被拒绝。

注册机退出码：`0` 本次达到 `--count`；`1` 未达到目标即结束（例如触发 `--max-fail`）；`2` 邮箱配置、联网自检或未处理异常等致命错误；`130` 用户中断。

## 抽卡机参数

`ur_draw.py` 的 11 个命令行参数（另有 `-h` / `--help`，共 12 个选项，与脚本定义一致）：

| 参数 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `--nodes N` | 是 | 无 | 普通模式：目标节点总数（含续跑保留的有效节点），必须大于 0。重抽模式仍须提供，是否生效见“重抽模式” |
| `--accounts PATH` | 是 | 无 | 上游注册机产出的账号 JSON；取其中带 `api_key` 的对象，没有可用账号时终止 |
| `--region CODE` | 是 | 无 | 目标地区代码，不区分大小写，如 `tw`、`jp`、`us`、`hk`、`sg`；只接受服务端地区池存在的国家代码，并用于出口国家校验 |
| `--out PATH` | 普通模式是；重抽模式可省略 | 空 | 普通模式：Clash YAML 输出路径，须与 `--accounts` 不同。重抽模式：不传路径的 `--redraw-config` 用它指定目标配置；显式指定时必须等于目标配置对应的 YAML 路径 |
| `--nodes-out PATH` | 否 | 普通模式为 `--out` 的 `.json` 同名文件 | 节点明细 JSON 路径，与 Clash 配置成对写入。重抽模式如显式传入，必须等于目标配置对应的 JSON 路径 |
| `--fraud-max N` | 否 | `10` | Scamalytics 欺诈分上限，必须不小于 0；分数大于该值会被拒绝，取 `0` 表示只接受零分，缺失分数按不通过处理 |
| `--allow-rp` | 否 | 关闭 | 允许 Scamalytics 的 Residential Proxy 标记；不加时该标记必须为 `No`。其他出口检查仍会生效 |
| `--max-candidates N` | 否 | `400` | 每轮最多选取的未尝试候选提供商数量，必须大于 0；候选按城市打散，已是节点或 `--state` 中记录的提供商会跳过 |
| `--cache PATH` | 否 | `ipcache_cli.json` | IP 情报缓存 JSON，用于保存 ip-api、Scamalytics 和 IPPure 的查询结果，运行时自动读写 |
| `--state PATH` | 否 | 由 `--out` 派生 | 已尝试提供商记录 JSON 的路径；默认把 `--out` 的后缀替换为 `.tried.json`，如 `clash-us.yaml` → `clash-us.tried.json`。重抽时会被重置为空 |
| `--redraw-config [CONFIG]` | 否 | 关闭 | 重抽模式开关。可带 `CONFIG` 路径，也可不带值并配合 `--out`；接受 `.yaml`、`.yml`、`.json`。行为见“重抽模式” |

示例：

```powershell
# 普通抽卡：默认写入 clash-us.yaml、clash-us.json、clash-us.tried.json
python ur_draw.py --nodes 2 --accounts accounts.json --region us --out clash-us.yaml

# 自定义节点明细、筛选阈值和尝试上限
python ur_draw.py --nodes 2 --accounts accounts.json --region us --out clash-us.yaml --nodes-out us-nodes.json --state us-tried.json --fraud-max 0 --max-candidates 800 --cache us-ipcache.json --allow-rp
```

账号文件、Clash 输出、节点明细 JSON 和 tried 状态必须是四个不同的路径。普通模式会先在线对账旧节点，再按筛选规则抽取，默认通过 `https_port` 探测并执行地区、机房、住宅属性、欺诈分、黑名单及 IPPure 广播判定；抽到合格节点后换下一个账号。`locations_cli.json` 是运行时自动写入的地区池缓存。

抽卡机退出码：`0` 达到目标节点数；`1` 结束时未达到目标；`2` 致命错误（例如 URnetwork 不可达、账号不匹配、文件损坏）；`130` 用户中断。

### 重抽模式

`--redraw-config` 会重新评估已有配置：先在线查询目标账号的活动代理，查询失败则终止；确认后在线删除目标账号的**全部活动代理**（不限于节点 JSON 中记录的代理），然后把目标节点结果和 tried 记录清空，再重新抽卡。请先确认账号范围，其他账号不受影响。

目标配置的确定方式：

```powershell
# 不带路径：目标配置就是 --out 指向的文件
python ur_draw.py --nodes 2 --accounts accounts.json --region us --out clash-us.yaml --redraw-config

# 带路径：直接指定 YAML/JSON 目标，可以省略 --out 和 --nodes-out
python ur_draw.py --nodes 2 --accounts accounts.json --region us --redraw-config clash-us.json
```

- 目标为 `.json` 时，节点明细就是这个文件，Clash 输出为同名的 `.yaml`；目标为 `.yaml` / `.yml` 时，Clash 输出就是这个文件，节点明细为同名的 `.json`。
- 显式传入 `--out` 时必须解析到上面得到的 Clash 路径；显式传入 `--nodes-out` 时必须解析到上面得到的 JSON 路径，否则报错。重抽目标和账号文件也不能相同。
- 重抽范围优先取节点明细 JSON：每条节点记录必须有 `account` 字段，按出现顺序去重；这些账号必须都存在于 `--accounts` 中，否则在清空代理前终止。此时目标数量是唯一账号数，`--nodes` 的数值不生效。
- 若节点明细是空数组或不存在（含只有配置文件存在、没有同名 JSON），则回退到 `--accounts` 中所有带 `api_key` 的账号；此时目标数量使用 `--nodes` 的值。
- `--redraw-config` 不带值时必须配合 `--out`；`--nodes` 在两种模式下都由命令行解析器要求必填，`--max-candidates`、`--fraud-max`、`--allow-rp` 等筛选参数继续生效。

## 附加工具

### 地区池探测（`tools/regions.py`）

`tools/regions.py` 拉取当前地区池，按在线提供商数量降序列出各国/地区及其 `strong_privacy`、`stable` 和 `location_id`，可用于为抽卡机的 `--region` 选地区。它只需要公共层 `urcommon.py`，不需要账号或邮箱配置。

```powershell
python tools/regions.py
python tools/regions.py --min 50
python tools/regions.py --privacy --json
python tools/regions.py --cache locations_cli.json --proxy http://127.0.0.1:8080
```

它支持 5 个参数（`-h` / `--help` 除外）：`--min N`（默认 `0`）、`--privacy`（关闭）、`--json`（关闭）、`--cache PATH`（留空则不写文件，写入完整而未过滤的地区列表）、`--proxy URL`（默认直连）。附带工具位于独立目录 `tools/`，完整参数说明、示例和退出码见 [`tools/README.md`](tools/README.md)。

## 运行产物与发布范围

注册机和抽卡机运行时会在本地生成账号、续跑状态、Clash 配置、节点明细、已尝试记录和 IP 缓存等文件，其中可能包含令牌、出口地址等敏感信息。仓库只包含 `ur_register.py`、`ur_draw.py`、`urcommon.py`、邮箱配置示例、`tools/regions.py`、`tools/README.md`、`.gitignore` 和本说明；`.gitignore` 默认忽略全部文件再按白名单放行，邮箱配置、账号文件、代理/节点输出、缓存、日志及归档均不纳入版本控制。
