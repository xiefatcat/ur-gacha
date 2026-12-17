# -*- coding: utf-8 -*-
"""urcommon.py — URnetwork 工具链公共层（注册机 / 抽卡机共用）

包含：HTTP、注册（临时邮箱→network-create→收码→verify→auth_code→api-key）、
槽位管理（含"删除后等释放"）、出口探测、IP 情报（带缓存）、验收规则、Clash 输出。
纯标准库，无第三方依赖。
"""
from __future__ import annotations

import json
import os
import quopri
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def configure_stdio():
    """控制台/管道统一使用 UTF-8，避免 Windows 默认代码页无法输出中文帮助。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


configure_stdio()

HERE = Path(__file__).resolve().parent


def runtime_dir():
    """运行目录：普通源码运行用模块目录，Nuitka/冻结运行时用可执行文件目录。"""
    if "__compiled__" in globals() or getattr(sys, "frozen", False):
        argv0 = Path(sys.argv[0]).expanduser()
        if argv0.parent != Path("."):
            return argv0.resolve().parent
        return Path.cwd()
    return HERE


RUNTIME_DIR = runtime_dir()
CTX = ssl.create_default_context()
CURL = "curl.exe" if os.name == "nt" else "curl"
CURL_FLAGS = ["-s", "--compressed"] + (["--ssl-no-revoke"] if os.name == "nt" else [])

API = "https://api.bringyour.com"
IPPURE_URL = "https://my.ippure.com/v1/info"
MAIL_CONFIG_ENV = "UR_MAIL_CONFIG"
DEFAULT_MAIL_CONFIG = RUNTIME_DIR / "mail_config.json"

# 机房/云厂商关键词（命中即判机房）
CLOUD_PAT = re.compile(
    r"amazon|aws|google ?llc|microsoft|azure|oracle|digitalocean|vultr|linode|akamai|"
    r"cloudflare|hetzner|ovh|contabo|leaseweb|hostwinds|hostinger|hostpapa|namecheap|"
    r"godaddy|ionos|colocrossing|psychz|quadranet|choopa|frantech|buyvm|m247|datacamp|"
    r"zenlayer|sakura ?link|hytron|aross|wjy|prime security|wap\.ac|tzulo|sharktech|"
    r"nexeon|wholesale|hosting|datacenter|data ?center|cloud|vps|dedicated|colocation|"
    r"gocodeit|3xk|limestone|arcnode|pittqiao|bocchi|taipei101|valor holdings|"
    r"servers\.com|hostroyale|interserver|netcup|scaleway|upcloud|kamatera|hostus|"
    r"ramnode|inmotion|bluehost|siteground|dreamhost|liquid ?web|cogent|gtt|telia|zayo",
    re.I,
)

# 各地区消费级 ISP 白名单
RESI_BY_REGION = {
    "tw": re.compile(
        r"kbro|凱擘|vee ?time|veetime|sonet|so-net|hinet|chunghwa|中華電信|seednet|"
        r"taiwan ?mobile|far ?eastone|遠傳|tbc|hoshin|bb ?broadband|sparq|"
        r"dynamic|adsl|pppoe|kbronet|hinet\.net", re.I),
    "jp": re.compile(
        r"ntt|ocn|softbank|kddi|biglobe|plala|so-net|asahi ?net|hikari|commufa|flets|"
        r"docomo|au |j:com|arclight|dynamic|ppp|mesh\.ad\.jp|ne\.jp", re.I),
    "us": re.compile(
        r"at&t|att |comcast|xfinity|charter|spectrum|cox comm|verizon|frontier|windstream|"
        r"centurylink|rcn|astound|wide ?open ?west|sparklight|cable ?one|armstrong|buckeye|"
        r"breezeline|altafiber|cincinnati|ziply|kinetic|t-?mobile|fios|hawaiian ?telcom|"
        r"tds|consolidated|lumos|bluepeak|mediacom|optimum|suddenlink|grande|hotwire|"
        r"empire ?access|metro ?net|sonic|google ?fiber|cablevision|altice|midco|hargray",
        re.I),
    "hk": re.compile(
        r"hkbn|hkt|netvigator|pccw|smartone|hong kong broadband|hong kong telecommunications|"
        r"hgc|i-cable|china ?mobile|china ?telecom|china ?unicom", re.I),
    "sg": re.compile(r"singtel|starhub|myrepublic|viewqwest|m1 ", re.I),
}


# ---------------------------------------------------------------- 基础
def log(*a):
    print(*a, flush=True)


def load_json(path, default=None):
    """读取 JSON；文件不存在才使用默认值，损坏或不可读必须显式报错。"""
    p = Path(path)
    try:
        return json.loads(p.read_text("utf-8"))
    except FileNotFoundError:
        return default if default is not None else {}
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        raise RuntimeError(f"读取 JSON 失败 {p}: {e}") from e


def atomic_write_text(path, text):
    """同目录原子替换，避免中断留下半个 JSON/YAML 文件。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def save_json(path, obj):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


_OPENER = None
_OPENER_KEY = None


def _opener(proxy: str = ""):
    global _OPENER, _OPENER_KEY
    if _OPENER is not None and proxy == _OPENER_KEY:
        return _OPENER
    handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})
    _OPENER = urllib.request.build_opener(handler, urllib.request.HTTPSHandler(context=CTX))
    _OPENER_KEY = proxy
    return _OPENER


def http(method, url, body=None, headers=None, timeout=30, retries=3, proxy=None):
    """统一 HTTP；proxy 形如 http://user:pass@host:port（留空=直连当前网络）"""
    proxy = proxy if proxy is not None else os.environ.get("UR_PROXY", "")
    data = json.dumps(body).encode() if body is not None else None
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) urnet-cli/2.0")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with _opener(proxy).open(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
                try:
                    return r.status, json.loads(raw)
                except Exception:
                    return r.status, raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, raw
        except Exception as e:
            last = repr(e)
            time.sleep(1.5 * (attempt + 1))
    return -1, last


def curl(args, timeout=40):
    try:
        r = subprocess.run([CURL] + CURL_FLAGS + args, capture_output=True, timeout=timeout)
        return (r.stdout or b"").decode("utf-8", "replace"), (r.stderr or b"").decode("utf-8", "replace")
    except Exception as e:
        return "", repr(e)


# ---------------------------------------------------------------- 自检
def current_ip(timeout=20, proxy=""):
    """通过指定代理查询出口 IP；proxy=None 时继承 UR_PROXY。"""
    proxy = proxy if proxy is not None else os.environ.get("UR_PROXY", "")
    pa = ["--proxy", proxy, "--proxy-insecure"] if proxy else []
    for _ in range(2):
        out, _ = curl(["-m", str(timeout)] + pa + ["https://api.ipify.org"], timeout=timeout + 5)
        ip = out.strip().splitlines()[0] if out.strip() else ""
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip):
            return ip
    out, _ = curl(["-m", str(timeout)] + pa + ["https://ipinfo.io/ip"], timeout=timeout + 5)
    ip = out.strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip):
        return ip
    out, _ = curl(["-m", str(timeout)] + pa + ["https://www.cloudflare.com/cdn-cgi/trace"], timeout=timeout + 5)
    m = re.search(r"^ip=(\d{1,3}(?:\.\d{1,3}){3})$", out, re.M)
    return m.group(1) if m else ""


def ur_reachable(timeout=25, proxy=None):
    code, body = http("GET", API + "/network/provider-locations", timeout=timeout, proxy=proxy)
    if code == 200 and isinstance(body, dict) and body.get("locations"):
        return True, f"HTTP 200, {len(body['locations'])} locations"
    return False, f"HTTP {code} {str(body)[:120]}"


# ---------------------------------------------------------------- 临时邮箱
def mail_config(path=None):
    """读取独立邮箱配置：api_base、domain、admin_auth。

    默认读取同目录 mail_config.json；可用环境变量 UR_MAIL_CONFIG 指定其他路径。
    配置缺失或字段无效时显式报错，绝不回退到内置地址或凭据。
    """
    override = os.environ.get(MAIL_CONFIG_ENV, "").strip()
    cfg_path = Path(path).expanduser() if path else (
        Path(override).expanduser() if override else DEFAULT_MAIL_CONFIG)
    try:
        data = json.loads(cfg_path.read_text("utf-8"))
    except FileNotFoundError as e:
        raise RuntimeError(
            f"缺少邮箱配置文件 {cfg_path}；请复制 mail_config.example.json 为 "
            "mail_config.json 并填写 api_base、domain、admin_auth"
        ) from e
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        raise RuntimeError(f"读取邮箱配置失败 {cfg_path}: {e}") from e
    if not isinstance(data, dict):
        raise RuntimeError(f"邮箱配置 {cfg_path} 顶层必须是对象")
    cfg = {}
    for key in ("api_base", "domain", "admin_auth"):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError(f"邮箱配置 {cfg_path} 缺少非空字符串字段 {key}")
        cfg[key] = value.strip()
    cfg["api_base"] = cfg["api_base"].rstrip("/")
    parsed = urllib.parse.urlsplit(cfg["api_base"])
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise RuntimeError(f"邮箱配置 {cfg_path} 的 api_base 必须是 http(s) URL")
    return cfg


def mailbox(name=None, proxy=None):
    name = name or f"ur{int(time.time()) % 1000000}"
    cfg = mail_config()
    return http("POST", cfg["api_base"] + "/admin/new_address",
                {"enablePrefix": True, "name": name, "domain": cfg["domain"]},
                {"x-admin-auth": cfg["admin_auth"]}, proxy=proxy)


def mails(jwt, proxy=None):
    cfg = mail_config()
    return http("GET", f"{cfg['api_base']}/api/mails?limit=20&offset=0", None,
                {"Authorization": "Bearer " + jwt}, proxy=proxy)


def _bodies(raw):
    plain = html = ""
    for part in re.split(r"\r?\n--[-=_A-Za-z0-9\.]+\r?\n", raw or ""):
        head, _, body = part.partition("\r\n\r\n")
        if not body:
            head, _, body = part.partition("\n\n")
        hl = head.lower()
        if "text/plain" in hl:
            plain += quopri.decodestring(body.encode("latin-1", "ignore")).decode("utf-8", "replace")
        elif "text/html" in hl:
            html += quopri.decodestring(body.encode("latin-1", "ignore")).decode("utf-8", "replace")
    if not plain and not html:
        plain = (raw or "").split("\r\n\r\n", 1)[-1]
    return plain, html


def extract_code(raw):
    plain, html = _bodies(raw)
    text = plain or re.sub(r"<[^>]+>", " ", html)
    m = re.search(r"YOUR CODE(.{0,400}?)(\d{6,8})", text, re.S | re.I)
    if m:
        return m.group(2)
    for line in text.splitlines():
        s = line.strip()
        if re.fullmatch(r"\d{6}|\d{8}", s):
            return s
    return None


# ---------------------------------------------------------------- 注册链路
def signup(email, password, network_name, user_name=None, proxy=None):
    body = {"user_auth": email, "password": password, "network_name": network_name,
            "terms": True, "product_updates": False, "time_zone": "Asia/Shanghai",
            "locales": ["zh-CN", "en"], "result_errors": True}
    if user_name:
        body["user_name"] = user_name
    return http("POST", API + "/auth/network-create", body, proxy=proxy)


def verify_send(email, numeric=True, proxy=None):
    body = {"user_auth": email, "result_errors": True}
    if numeric:
        body["use_numeric"] = True
    return http("POST", API + "/auth/verify-send", body, proxy=proxy)


def verify(email, code, proxy=None):
    return http("POST", API + "/auth/verify",
                {"user_auth": email, "verify_code": code}, proxy=proxy)


def code_create(jwt, duration_minutes=None, uses=None, proxy=None):
    body = {}
    if duration_minutes:
        body["duration_minutes"] = duration_minutes
    if uses:
        body["uses"] = uses
    return http("POST", API + "/auth/code-create", body,
                {"Authorization": "Bearer " + jwt}, proxy=proxy)


def code_login(auth_code, proxy=None):
    return http("POST", API + "/auth/code-login", {"auth_code": auth_code}, proxy=proxy)


def make_api_key(by_jwt, name="urnet-cli", proxy=None):
    return http("POST", API + "/account/api-key", {"name": name},
                {"Authorization": "Bearer " + by_jwt}, proxy=proxy)


# ---------------------------------------------------------------- 槽位
def slots(api_key):
    """返回服务端活动代理；查询失败必须报错，绝不能把故障当成空槽位。"""
    st, r = http("GET", API + "/network/proxies", None, {"Authorization": "Bearer " + api_key})
    if st != 200 or not isinstance(r, dict) or not isinstance(r.get("clients"), list):
        raise RuntimeError(f"查询活动代理失败 HTTP={st} {str(r)[:180]}")
    return [c.get("client_id") for c in r["clients"] if isinstance(c, dict) and c.get("client_id")]


def remove_client(api_key, client_id):
    return http("POST", API + "/network/remove-client", {"client_id": client_id},
                {"Authorization": "Bearer " + api_key})


def wait_slot_gone(api_key, cid, timeout=45, interval=2.5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cid not in slots(api_key):
            return True
        time.sleep(interval)
    return cid not in slots(api_key)


def remove_client_wait(api_key, cid, timeout=45):
    """只删除调用方明确指定的临时代理，并确认槽位已经释放。"""
    st, r = remove_client(api_key, cid)
    if st != 200:
        raise RuntimeError(f"删除临时代理 {cid} 失败 HTTP={st} {str(r)[:180]}")
    if not wait_slot_gone(api_key, cid, timeout=timeout):
        raise RuntimeError(f"删除临时代理 {cid} 后槽位未在 {timeout}s 内释放")
    return True


def force_clean(api_key, wait=6.0, tries=4):
    """显式清空账号槽位；仅供调用方主动清理，不再用于抽卡自动重试。"""
    for _ in range(tries):
        ids = slots(api_key)
        if not ids:
            return True
        for cid in ids:
            st, r = remove_client(api_key, cid)
            if st != 200:
                raise RuntimeError(f"删除代理 {cid} 失败 HTTP={st} {str(r)[:180]}")
            time.sleep(0.6)
        time.sleep(wait)
    return not slots(api_key)


_CREATE_TIMES = []


def _throttle_new_client(limit=5, window=61.0, logf=print):
    """免费层每分钟最多新建 5 个代理，使用单调时钟做滑动窗口节流。"""
    now = time.monotonic()
    _CREATE_TIMES[:] = [t for t in _CREATE_TIMES if now - t < window]
    if len(_CREATE_TIMES) >= limit:
        wait = max(0.0, window - (now - _CREATE_TIMES[0]) + 0.2)
        logf(f"    [t] 新建代理限速，等待 {wait:.1f}s", flush=True)
        time.sleep(wait)


def create_client(api_key, kind, value, tries=3, logf=print):
    """创建代理并限速；槽位占用原样返回，由上层决定保留、换号或删除哪个 client。"""
    _throttle_new_client(logf=logf)
    idobj = {"client_id": value} if kind == "provider" else {"location_id": value}
    body = {"proxy_config": {"initial_device_state": {"location": {"connect_location_id": idobj}}}}
    try:
        return http("POST", API + "/network/auth-client", body,
                    {"Authorization": "Bearer " + api_key})
    finally:
        _CREATE_TIMES.append(time.monotonic())


def proxy_of(result):
    c = (result or {}).get("proxy_config_result") or {}
    return {"client_id": result.get("client_id") or c.get("client_id"),
            "host": c.get("proxy_host"), "port": c.get("http_proxy_port"),
            "https_port": c.get("https_proxy_port"), "token": c.get("auth_token"),
            "https_url": c.get("https_proxy_url")}


# ---------------------------------------------------------------- 出口探测 / 情报
def probe(host, port, token, timeout=15, https_port=None):
    """按实际导出的协议探测；传入 https_port 时测试 TLS-to-proxy 端口。"""
    scheme = "https" if https_port else "http"
    proxy_port = https_port or port
    args = ["-m", str(timeout)]
    if https_port:
        args.append("--proxy-insecure")
    args += ["--proxy", f"{scheme}://{host}:{proxy_port}",
             "--proxy-user", f"{token}:x", "-w", "\n%{http_code} %{time_connect}",
             "https://api.ipify.org"]
    out, _ = curl(args, timeout=timeout + 8)
    lines = [l for l in out.splitlines() if l.strip()]
    if len(lines) < 2:
        return None, None
    ip = lines[0].strip()
    try:
        code, conn = lines[-1].split()[:2]
        latency = round(float(conn) * 1000)
    except (TypeError, ValueError):
        return None, None
    if code != "200" or not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip):
        return None, None
    return ip, latency


_IPCACHE = None


def _ipcache(path):
    global _IPCACHE
    if _IPCACHE is None:
        _IPCACHE = load_json(path, {"profile": {}, "scam": {}})
        _IPCACHE.setdefault("profile", {})
        _IPCACHE.setdefault("scam", {})
        _IPCACHE.setdefault("ippure", {})
    return _IPCACHE


def ip_profile(ip, cache_path, proxy=None):
    c = _ipcache(cache_path)["profile"]
    if ip in c:
        return c[ip]
    st, d = http("GET", f"http://ip-api.com/json/{ip}?fields=status,country,countryCode,"
                        f"regionName,city,isp,org,as,asname,hosting,proxy,mobile,reverse",
                 timeout=18, proxy=proxy)
    if st != 200 or not isinstance(d, dict) or d.get("status") != "success":
        try:
            d2 = json.loads(urllib.request.urlopen(
                f"https://ipwho.is/{ip}", timeout=18, context=CTX).read().decode())
            conn = d2.get("connection") or {}
            d = {"status": "success", "country": d2.get("country"),
                 "countryCode": d2.get("country_code"), "regionName": d2.get("region"),
                 "city": d2.get("city"), "isp": conn.get("isp"), "org": conn.get("org"),
                 "as": f"AS{conn.get('asn')}" if conn.get("asn") else "",
                 "asname": "", "hosting": False, "proxy": False, "mobile": False,
                 "reverse": ""}
        except Exception as e:
            d = {"status": "fail", "error": str(e)}
    if d.get("status") == "success" and not d.get("reverse"):
        try:
            d["reverse"] = socket.gethostbyaddr(ip)[0]
        except Exception:
            d["reverse"] = ""
    c[ip] = d
    save_json(cache_path, _IPCACHE)
    return d


def scamalytics(ip, cache_path):
    c = _ipcache(cache_path)["scam"]
    if ip in c:
        return c[ip]
    out, _ = curl(["-m", "25", "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                   f"https://scamalytics.com/ip/{ip}"], timeout=32)
    if not out:
        return {"status": "fail"}
    d = {"status": "ok"}
    m = re.search(r'"score"\s*:\s*"?(\d+)"?', out)
    d["score"] = int(m.group(1)) if m else None
    flags = {}
    for name, txt in re.findall(
            r'<th[^>]*>([^<]{2,40})</th>\s*<td[^>]*>\s*<div class="risk \w+">([^<]*)</div>', out, re.S):
        flags[name.strip()] = txt.strip()
    d["flags"] = flags
    d["residential_proxy"] = flags.get("Residential Proxy")
    d["public_proxy"] = flags.get("Public Proxy")
    d["server"] = flags.get("Server")
    d["bl_flags"] = {k: flags.get(k) for k in ("Firehol", "IPsum", "Spamhaus", "X4Bnet Spambot")}
    c[ip] = d
    save_json(cache_path, _IPCACHE)
    return d


def ippure(ip, node, cache_path, timeout=20):
    """通过候选代理请求 IPPure 的当前出口画像，并校验返回的 IP。

    IPPure 的 /v1/info 只返回调用方 IP 的信息，不能带 ?ip= 查询别的地址；
    因此必须从候选代理自身的 https_port/tls 通道请求。返回 isBroadcast=true
    的广播机房 IP（即使 isResidential=true、Scamalytics fraud=0）也要剔除。
    成功结果按 IP 缓存在 ippure 段；网络错误或 IP 不一致不写入缓存。
    """
    cache = _ipcache(cache_path).setdefault("ippure", {})
    if ip in cache:
        return cache[ip]
    host = node.get("host")
    token = node.get("token")
    https_port = node.get("https_port")
    port = https_port or node.get("port")
    if not host or not port or not token:
        return {"status": "error", "error": "missing-proxy"}
    scheme = "https" if https_port else "http"
    args = ["-m", str(timeout), "--proxy", f"{scheme}://{host}:{port}",
            "--proxy-user", f"{token}:x"]
    if https_port:
        args.append("--proxy-insecure")
    args.append(IPPURE_URL)
    out, err = curl(args, timeout=timeout + 8)
    try:
        data = json.loads(out)
    except Exception:
        detail = (out or err or "empty").strip().replace("\n", " ")[:160]
        return {"status": "error", "error": detail}
    if not isinstance(data, dict):
        return {"status": "error", "error": "non-object response"}
    if data.get("ip") != ip:
        return {"status": "mismatch",
                "error": f"returned={data.get('ip')} expected={ip}"}
    data = dict(data)
    data["status"] = "ok"
    cache[ip] = data
    save_json(cache_path, _IPCACHE)
    return data


# ---------------------------------------------------------------- 验收
def accept(node, cfg, cache_path):
    """node: {ip,region,代理参数}；返回 (ok, reason)，并把情报写回 node"""
    prof = ip_profile(node["ip"], cache_path)
    fr = scamalytics(node["ip"], cache_path)
    if prof.get("status") != "success":
        return False, "no-profile"
    cc = (prof.get("countryCode") or "").lower()
    isp = prof.get("isp") or ""
    flags = fr.get("flags") or {}
    node.update({"country": cc.upper(), "isp": isp, "city": prof.get("city"),
                 "ptr": prof.get("reverse"), "fraud": fr.get("score"),
                 "rp": fr.get("residential_proxy"), "pp": fr.get("public_proxy"),
                 "srv": fr.get("server")})
    region = (cfg.get("region") or "").lower()
    if region and cc != region:
        return False, f"region={cc}"
    if prof.get("hosting"):
        return False, "hosting=true"
    if (flags.get("Server") or "").lower() == "yes":
        return False, f"server=yes {isp}"
    if CLOUD_PAT.search(isp):
        return False, f"dc-isp {isp}"
    resi = RESI_BY_REGION.get(region)
    if resi and not resi.search(isp) and not resi.search(prof.get("reverse") or ""):
        return False, f"not-consumer {isp}"
    if (fr.get("score") if fr.get("score") is not None else 999) > cfg.get("fraud_max", 10):
        return False, f"fraud={fr.get('score')}"
    if not cfg.get("allow_rp", False) and (flags.get("Residential Proxy") or "").lower() != "no":
        return False, f"rp={flags.get('Residential Proxy')}"
    if (flags.get("Public Proxy") or "no").lower() != "no":
        return False, f"public-proxy={flags.get('Public Proxy')}"
    bl = [k for k, v in (fr.get("bl_flags") or {}).items() if v and v.lower() != "no"]
    if bl:
        return False, "blacklist " + ",".join(bl)
    pu = ippure(node["ip"], node, cache_path)
    node.update({"ippure_fraud": pu.get("fraudScore"),
                 "ippure_residential": pu.get("isResidential"),
                 "ippure_broadcast": pu.get("isBroadcast"),
                 "ippure_asn": pu.get("asn"),
                 "ippure_org": pu.get("asOrganization")})
    if pu.get("status") != "ok":
        return False, f"ippure-{pu.get('status')} {pu.get('error', '')}".rstrip()
    if pu.get("isBroadcast") is not False:
        return False, f"ippure-broadcast={pu.get('isBroadcast')} {pu.get('asOrganization') or isp}"
    if pu.get("isResidential") is not True:
        return False, f"ippure-residential={pu.get('isResidential')} {pu.get('asOrganization') or isp}"
    return True, "ok"


# ---------------------------------------------------------------- 输出
def clash_yaml(nodes, path, mixed_port=7890):
    lines = ["# URnetwork 家宽出口 — FlClash『配置 → 从文件导入』直接选本文件",
             "# 走 https 端口 + tls: true：明文 CONNECT 的域名会被中间设备 RST（Google/YouTube 打不开）",
             "# password 不能留空（mihomo 仅在 username+password 都非空时才发 Proxy-Authorization）",
             f"mixed-port: {mixed_port}", "allow-lan: false", "mode: rule", "log-level: info",
             "ipv6: false", "", "proxies:"]
    for n in nodes:
        lines += [f'  - name: "{n["name"]}"', "    type: http", f'    server: {n["host"]}',
                  f'    port: {n["https_port"]}', f'    username: {n["token"]}',
                  '    password: "x"', "    tls: true"]
    if not nodes:
        lines[-1] = "proxies: []"
    lines += ["", "proxy-groups:", '  - name: "PROXY"', "    type: select", "    proxies:"]
    lines += [f'      - "{n["name"]}"' for n in nodes] or ["      - DIRECT"]
    lines += ['  - name: "AUTO"', "    type: url-test",
              '    url: "http://www.gstatic.com/generate_204"',
              "    interval: 300", "    tolerance: 100", "    proxies:"]
    lines += [f'      - "{n["name"]}"' for n in nodes] or ["      - DIRECT"]
    lines += ["", "rules:", "  - MATCH,PROXY", ""]
    atomic_write_text(path, "\n".join(lines))
    return path
