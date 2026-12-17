# ur-gacha

一组纯 Python 标准库实现的 URnetwork 工具，采用 **GNU Affero General Public License v3.0 only（AGPL-3.0-only）** 开源，详见 [`LICENSE`](LICENSE)。

- `ur_register.py`：注册账号，并支持从检查点续跑。
- `ur_draw.py`：按地区抽取并筛选出口，导出 Clash 配置。
- `urcommon.py`：两套工具共用的接口封装。
- `tools/regions.py`：附加的地区池探测工具，详见 [`tools/README.md`](tools/README.md)。
- `tools/decrypt_release.py`：自动下载、校验并解密账号 Release 的工具，详见 [`tools/README.md`](tools/README.md)。
- `.github/workflows/register-release.yml`：手动触发的 GitHub Actions 注册并以 GPG 加密资产发布 Release 的工作流。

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

`ur_register.py` 的 9 个业务参数：

| 参数 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `--count N` | 是 | 无 | 本次要新注册并写入账号文件的账号数量，必须大于 0；不是账号文件的总条数 |
| `--out PATH` | 是 | 无 | 完整账号 JSON 输出路径，顶层为数组，新账号追加写入；须与续跑状态文件不同 |
| `--proxy URL` | 否 | 空（直连） | 注册流程及启动自检使用的 HTTP(S) 代理，格式如 `http://user:pass@host:port` |
| `--prefix PREFIX` | 否 | `urnet` | 账号用户名、网络名和临时邮箱名的基础前缀；用户名由前缀、序号和 4 位随机小写字母组成 |
| `--wait-code SEC` | 否 | `300` | 单个账号等待验证码的最长秒数，必须大于 0；等待期间轮询邮箱并可能重发验证码 |
| `--max-fail N` | 否 | `3` | 连续失败达到 N 次后停止本次运行，必须大于 0；成功一次会把连续失败次数清零 |
| `--state PATH` | 否 | 由 `--out` 派生 | 断点续跑状态 JSON 路径；默认把账号文件的后缀替换为 `.register-state.json`，例如 `accounts.json` → `accounts.register-state.json` |
| `--show-credentials` | 否 | 关闭 | 仅在可信的本地安全终端使用：注册成功后显示邮箱、密码、网络名/用户名和 API Key，异常时显示完整细节。它与 `--hide-credentials` 互斥 |
| `--hide-credentials` | 否 | 开启（隐藏） | 不输出邮箱、密码、用户名、API Key、验证码、邮箱令牌、代理地址或异常响应内容；仅输出不含机密的进度，适合 CI/Actions。未传这两个开关时也默认隐藏 |

示例：

```powershell
# 本地可信终端：请显式开启凭据显示
python ur_register.py --count 1 --out accounts.json --show-credentials

# CI/Actions 或其他会记录日志的环境：显式隐藏（默认也是隐藏）
python ur_register.py --count 1 --out accounts.json --hide-credentials
```

两个开关由 argparse 互斥组定义，同时传入 `--show-credentials --hide-credentials` 会被命令行解析器拒绝。隐藏模式下，完整账号仍写入 `--out` 指定的 JSON，续跑状态仍写入 `--state`；需要显示找回时可在本地安全终端重新查看账号文件。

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

### 自动解密账号发布（`tools/decrypt_release.py`）

该工具读取 GitHub Release 中唯一 `.json.gpg` 密文及对应 `.sha256`，先校验 SHA-256，再通过 GPG 对称解密，并验证解密结果是含 `email`、`password`、`network`、`user_name`、`api_key`、`auth_code`、`created` 字段的账号数组，最后以权限受限的原子写入保存到 `--output`。支持 `--tag`、`--repo`、`--asset`、`--passphrase-file`、`--gpg`、`--force` 和 `--timeout` 参数；交互使用时默认隐藏口令输入，不打印凭据。完整参数和示例见 [`tools/README.md`](tools/README.md)。

## GitHub Actions：注册并发布加密账号

仓库提供手动触发的工作流 [`.github/workflows/register-release.yml`](.github/workflows/register-release.yml)。它使用 runner 上临时创建的邮箱和账号，完成后只把 GPG 对称加密的账号 JSON 及其 SHA-256 校验文件发布到 Release；明文账号、注册日志和邮箱配置都不会进入 Release 或 Actions 日志。

仓库同时提供手动触发的 Nuitka 打包工作流 [`.github/workflows/build-nuitka.yml`](.github/workflows/build-nuitka.yml)，在 GitHub 的 Linux 和 Windows runner 上分别生成独立可执行文件，详见下文“Nuitka 可执行文件打包”。

### 1. 先配置 Secrets

在仓库的 **Settings → Secrets and variables → Actions → New repository secret** 中手动添加以下四项（不要在 workflow 输入框中填写它们）：

| Secret 名称 | 内容 |
|---|---|
| `UR_MAIL_API_BASE` | 临时邮箱服务的 HTTP(S) 根地址，如 `https://mail.example.com` |
| `UR_MAIL_DOMAIN` | 临时邮箱域名，如 `example.com` |
| `UR_MAIL_ADMIN_AUTH` | 邮箱管理接口的 `x-admin-auth` 值 |
| `UR_ACCOUNT_PASSPHRASE` | 你自己设置的加密口令；工作流要求至少 24 个可打印字符，且同时包含字母和数字、至少 10 种不同字符 |

`UR_ACCOUNT_PASSPHRASE` 建议使用密码管理器随机生成 32 位以上口令，不要复用邮箱管理密钥或 GitHub 登录密码。工作流在加密前会检查口令长度和基本复杂度，并通过标准输入传给 GPG，不放入命令行参数。

也可在设置了审批规则的 GitHub Environment 中保存这些 Secrets，以限制谁可以触发发布。

### 2. 手动运行工作流

在 **Actions → Register accounts and encrypted release → Run workflow** 中选择 `main` 分支并填写：

| 输入项 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `account_count` | 是 | `1` | 本次注册的账号数量，范围 `1-500` |
| `account_prefix` | 否 | `urnet` | 用户名/邮箱前缀，格式 `[A-Za-z0-9][A-Za-z0-9_-]{0,31}` |
| `wait_code` | 是 | `300` | 单账号等待验证码的最长秒数，范围 `5-3600` |
| `max_fail` | 是 | `3` | 连续失败多少次终止，范围 `1-50` |
| `proxy` | 否 | 空 | 可选的 HTTP(S) 代理 URL；不允许携带用户名或密码，留空直连 |
| `version` | 是 | 无 | 自定义版本号（如 `1.2.0`），用于 Release 标题和资产文件名 |
| `tag` | 是 | 无 | 自定义 Release 标签（如 `urnet-1.2.0`），对应 Git 标签名 |

工作流名称、版本号和标签都来自你的输入。若该标签已经存在一个 Release，工作流会失败且不会覆盖已有资产。

### 3. 自动下载并解密（推荐）

工作流发布的 Release 资产可以由 `tools/decrypt_release.py` 自动下载、校验 SHA-256 并解密：

```powershell
# 交互式输入口令，处理最新 Release
python tools/decrypt_release.py --output accounts.json

# 指定 Release 标签；与本地加密发布流程配套使用
python tools/decrypt_release.py --tag urnet-1.2.0 --output accounts.json
```

脚本默认使用仓库 `xiefatcat/ur-gacha` 的最新 Release。可用 `--repo` 更换仓库、用 `--asset` 直接处理本地已下载的 `.json.gpg`（同目录要有 `.sha256`），用 `--passphrase-file` 从受限文件读取口令。默认拒绝覆盖已有输出，显式加 `--force` 才会覆盖。脚本只输出账号数量和输出路径，不打印账号字段或口令。

### 4. 手动解密（可选）

若不想使用脚本，也可手动执行 SHA-256 校验后用 GPG 解密：

```bash
sha256sum -c urnet-accounts-<version>.json.gpg.sha256
gpg --output accounts.json --decrypt urnet-accounts-<version>.json.gpg
```

Windows 下可用 `certutil -hashfile urnet-accounts-<version>.json.gpg SHA256` 核对校验值。解密后的 `accounts.json` 可直接提供给 `ur_draw.py --accounts`，请保存在仓库外。

### 安全边界

- 工作流只响应 `workflow_dispatch`，不监听 `pull_request` 等外部触发事件。
- checkout 不保存 Git 凭据，`GITHUB_TOKEN` 仅在创建 Release 的步骤使用，工作流权限限制为 `contents: write`。
- 邮箱配置 Secrets 只写入权限为 `0600` 的临时 JSON 供注册机读取；注册机显式使用 `--hide-credentials`，并且其标准输出和错误输出重定向到临时文件，不打印到 Actions 日志。失败时只报告退出码。
- 加密采用 GPG 对称加密、AES-256、SHA-512 S2K、迭代次数 `65011712`；明文文件在加密后即删除，临时目录在步骤结束时（包括失败时）清理。
- Release 仅包含 `.json.gpg` 密文和密文的 `.sha256`；不会上传 `accounts.json`、注册日志、邮箱配置或 `GITHUB_TOKEN`。仓库仍不保存任何运行密钥。

## Nuitka 可执行文件打包

仓库提供手动触发的 GitHub Actions 工作流 [`.github/workflows/build-nuitka.yml`](.github/workflows/build-nuitka.yml)，使用固定版本的 Nuitka 在 GitHub runner 上为 Linux 和 Windows 构建独立可执行文件；构建脚本是 [`build/build_nuitka.py`](build/build_nuitka.py)，固定构建依赖在 [`build/requirements-nuitka.txt`](build/requirements-nuitka.txt)。

### 打包内容

每个平台生成四个 onefile 可执行文件，并把 `urcommon.py` 及其依赖一起编入：

| 可执行文件名（示例） | 对应源码 |
|---|---|
| `ur-register-<platform>-<arch>[.exe]` | `ur_register.py` |
| `ur-draw-<platform>-<arch>[.exe]` | `ur_draw.py` |
| `ur-regions-<platform>-<arch>[.exe]` | `tools/regions.py` |
| `ur-decrypt-release-<platform>-<arch>[.exe]` | `tools/decrypt_release.py` |

构建产物目录还包含 `mail_config.example.json`、`README.md`、`BUILD-INFO.txt` 和列出全部文件 SHA-256 的 `SHA256SUMS.txt`。工作流把每个平台产物打包为 `ur-gacha-<label>-<platform>.zip` 并另附 `.zip.sha256`，作为 GitHub Release 资产上传；不会上传 Actions Artifact。Release 包含两个平台各自的压缩包和校验文件（共 4 个资产）。

### 打包参数

| 输入项 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `label` | 是 | `nuitka-manual` | 同时用作 Release 标签和构建标签，例如 `nuitka-v1.0.0`；只能包含字母、数字、点、下划线、连字符，最长 64 字符 |
| `version` | 是 | `1.0.0` | Release 标题，例如 `1.0.0`；格式与 `label` 类似，可含 `+` |

### 运行方式

1. 打开仓库的 **Actions → Build Nuitka executables → Run workflow**。
2. 输入 `label`（例如 `nuitka-v1.0.0`）和 `version`（例如 `1.0.0`），然后运行，等待 Linux 和 Windows 两个 job 完成。
3. 工作流会先创建或复用该标签对应的 Release，再把平台的 `ur-gacha-<label>-linux.zip` / `ur-gacha-<label>-windows.zip` 及各自 `.sha256` 作为附属资产上传；同名资产会被更新。
4. 从 Releases 页下载对应平台压缩包，校验 `.sha256` 后解压。把 `mail_config.example.json` 复制为 `mail_config.json` 并填写邮箱服务参数；**真实 `mail_config.json` 不包含在产物中**。
5. Windows 示例：

   ```powershell
   .\ur-register-windows-x86_64.exe --count 1 --out accounts.json --hide-credentials
   .\ur-draw-windows-x86_64.exe --nodes 1 --accounts accounts.json --region us --out clash-us.yaml
   .\ur-regions-windows-x86_64.exe --min 50
   .\ur-decrypt-release-windows-x86_64.exe --output accounts.json
   ```

6. Linux 给可执行文件加执行权限后运行同名文件即可。

打包后的注册机、抽卡机、地区池工具需要系统可执行 `curl`（Windows 为 `curl.exe`，Linux 为 `curl`）；`ur-decrypt-release` 还需要系统提供 `gpg`。Nuitka 只负责把 Python 代码和标准库打进可执行文件，不内置 curl、gpg 或其他系统工具。可执行文件是命令行程序，不是图形界面，需要参数时运行 `--help` 查看；Linux 产物只能在 Linux 上运行，Windows 产物只能在 Windows 上运行。

> 打包产物内不包含真实的 `mail_config.json`、账号文件、节点输出、缓存或任何令牌。构建脚本本身不会在本地执行生成的二进制，本地测试可使用 `python -B -m unittest test_urnet_cli`。

### 构建环境说明

- 工作流固定使用 Python 3.12、Nuitka `4.4.3`（以及 `ordered-set`、`zstandard` 依赖），Linux 使用 `ubuntu-24.04` runner 并安装 `patchelf`、`gcc`；Windows 使用 `windows-2022` runner 和 MSVC 构建工具。
- Nuitka 以 `--onefile` 输出四个独立可执行文件，`urcommon.py` 通过 `--include-module=urcommon` 编入每个入口；运行期不依赖 Python 解释器或构建依赖。
- 外部命令依赖仍由目标机器提供：`ur-register` / `ur-draw` / `ur-regions` 需要 `curl`（Windows 为 `curl.exe`），`ur-decrypt-release` 需要 `gpg`（Windows 可安装 GnuPG 或使用 Git 自带 `gpg.exe`，并通过 `--gpg` 指定）。
- 工作流只创建或复用指定 Release 并上传本平台压缩包及 `.zip.sha256`，不会上传 Actions Artifact、不读取 Secrets、不向外部提交登录凭据。

## 运行产物与发布范围

> 打包后的注册机和抽卡机以可执行文件所在目录为默认运行目录（把 `mail_config.json` 放在与可执行文件同一目录即可读取，也可用 `UR_MAIL_CONFIG` 指定其他路径）；普通源码运行读取仓库内的 `mail_config.json`。Linux 和 Windows 工作流还会在 runner 内运行每个二进制的 `--help` 做启动冒烟测试后再上传 Release 资产。

注册机和抽卡机运行时会在本地生成账号、续跑状态、Clash 配置、节点明细、已尝试记录和 IP 缓存等文件，其中可能包含令牌、出口地址等敏感信息。仓库只包含 `ur_register.py`、`ur_draw.py`、`urcommon.py`、邮箱配置示例、`tools/regions.py`、`tools/decrypt_release.py`、`tools/README.md`、`build/build_nuitka.py`、`build/requirements-nuitka.txt`、`.github/workflows/register-release.yml`、`.github/workflows/build-nuitka.yml`、`LICENSE`、`.gitignore` 和本说明；`.gitignore` 默认忽略全部文件再按白名单放行，邮箱配置、账号文件、代理/节点输出、缓存、日志及归档均不纳入版本控制。

## 许可证

本项目采用 **GNU Affero General Public License v3.0 only（AGPL-3.0-only）** 发布。你可以将本项目用于商业用途，包括收费提供服务；但在分发本项目或其修改版本，或通过网络让用户使用修改版本的功能时，需要遵守 AGPL-3.0 的源代码提供要求，向相应接收者提供完整对应源代码。许可证全文见根目录 [`LICENSE`](LICENSE)，许可证文本以 GNU 官方版本为准。
