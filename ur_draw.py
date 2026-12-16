# -*- coding: utf-8 -*-
"""ur_draw.py — URnetwork 节点抽卡器

输入：目标节点数量、上游账号文件（ur_register.py 产出）、目标地区
输出：Clash 配置 + 抽卡结果（逐候选判定过程、最终节点表）

安全约束：每个免费账号最多保留一个成品节点；中奖后立即切换账号。
只删除本轮创建且未通过验收的临时代理，绝不清空成品或未知槽位。

日志：每行都带 [a账号序号/账号总数 n当前节点数/目标节点数] 前缀。
状态：是否已有代理只以服务端 GET /network/proxies 在线查询为准。
重抽：--redraw-config 不带路径时使用 --out 指向的配置，也可显式传入 CONFIG。
      目标配置或同名 JSON 尚不存在时按空配置处理，回退到 --accounts 的账号范围。
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import urcommon as U


class Progress:
    """为每行日志生成 [a1/12 n0/5] 前缀；节点数取自传入列表的实时长度。"""

    def __init__(self, accounts_total, target, nodes):
        self.account_index = 0
        self.accounts_total = accounts_total
        self.target = target
        self.nodes = nodes

    def bind(self, account_index):
        """进入某个账号时更新账号序号。"""
        self.account_index = account_index
        return self

    @property
    def tag(self):
        return f"[a{self.account_index}/{self.accounts_total} n{len(self.nodes)}/{self.target}]"

    def __call__(self, msg="", **kwargs):
        """兼容 print 签名：urcommon 的节流日志会传 flush=True。"""
        print(f"{self.tag} {msg}".rstrip(), flush=True)


def location_id(region, cache):
    st, r = U.http("GET", U.API + "/network/provider-locations", timeout=25)
    if st != 200 or not isinstance(r, dict):
        raise RuntimeError(f"拉取地区池失败 HTTP={st} {str(r)[:180]}")
    locs = [x for x in r.get("locations") or [] if x.get("location_type") == "country"]
    U.save_json(cache, locs)
    for loc in locs:
        if (loc.get("country_code") or "").lower() == region:
            return loc["location_id"], loc.get("provider_count")
    available = sorted({x.get("country_code") for x in locs if x.get("country_code")})
    raise RuntimeError(f"找不到地区 {region}（可用：{', '.join(available)[:200]}）")


def candidates(region_lid, limit, tried, pages=64, logf=None):
    """拉取候选提供商。

    服务端每页实际返回量远小于请求的 count=200（实测 us 地区首页约 35 个，
    后续每页 13-23 个），因此不能再用 `len(batch) < 200` 判断是否已到末页——
    那会在第一页就 break，pages 形同虚设，候选数被压到一页。正确做法是用
    exclude_client_ids 逐页排除已见过的 provider，直到某页没有新增、达到目标
    数量或页数上限。

    每页要 2-5 秒网络往返，limit=1000 需翻约 55 页（约 3 分钟）。循环内必须
    打印进度，否则这段时间没有任何输出，看起来像卡死。
    """
    out, exclude = [], []
    for page in range(1, pages + 1):
        body = {"specs": [{"location_id": region_lid}], "count": 200}
        if exclude:
            body["exclude_client_ids"] = exclude
        st, r = U.http("POST", U.API + "/network/find-providers2", body)
        if st != 200 or not isinstance(r, dict):
            raise RuntimeError(f"拉取候选提供商失败 HTTP={st} {str(r)[:180]}")
        batch = r.get("providers") or []
        if not batch:
            if logf:
                logf(f"拉候选 第{page}页 服务端无返回，停止")
            break
        fresh = 0
        for p in batch:
            cid = p["client_id"]
            if cid in exclude:
                continue
            exclude.append(cid)
            fresh += 1
            if cid in tried:
                continue
            loc = p.get("location") or {}
            out.append({"provider": cid, "tier": p.get("tier", 99),
                        "bps": p.get("estimated_bytes_per_second", 0),
                        "city": loc.get("city"), "region": loc.get("region")})
        if logf:
            logf(f"拉候选 第{page}页 +{fresh} 个，累计 {len(out)}/{limit}，已排除 {len(exclude)}")
        # 本页没有新 provider 说明 exclude 已把它们全排除，翻页到底。
        if fresh == 0:
            break
        if len(out) >= limit:
            break

    # 城市打散，避免整批都是同一批机房。
    by_city = {}
    for cand in out:
        by_city.setdefault((cand["city"], cand["region"]), []).append(cand)
    for bucket in by_city.values():
        bucket.sort(key=lambda x: (-x["tier"], -x["bps"]))
    buckets = list(by_city.values())
    ordered, i = [], 0
    while any(buckets) and len(ordered) < limit:
        bucket = buckets[i % len(buckets)]
        if bucket:
            ordered.append(bucket.pop(0))
        i += 1
    return ordered


def write_results(nodes, nodes_path, out):
    """成对写入并在第二个文件失败时回滚，避免 JSON/YAML 状态分裂。"""
    old_nodes = nodes_path.read_text("utf-8") if nodes_path.exists() else None
    old_out = out.read_text("utf-8") if out.exists() else None
    try:
        U.save_json(nodes_path, nodes)
        U.clash_yaml(nodes, out)
    except Exception as original:
        try:
            if old_nodes is None:
                nodes_path.unlink(missing_ok=True)
            else:
                U.atomic_write_text(nodes_path, old_nodes)
            if old_out is None:
                out.unlink(missing_ok=True)
            else:
                U.atomic_write_text(out, old_out)
        except Exception as rollback:
            raise RuntimeError(f"结果写入失败且回滚失败：{original}；{rollback}") from original
        raise


def reconcile(accounts, saved_nodes, logf=print):
    """以服务端活动 client 为准对账；不删除任何服务端代理。

    旧记录是否保留只看服务端当前活动 client。
    """
    active = {}
    for idx, acct in enumerate(accounts, 1):
        email = acct.get("email") or f"account-{idx}"
        active[email] = set(U.slots(acct["api_key"]))

    nodes, seen_clients = [], set()
    for old in saved_nodes:
        email = old.get("account")
        cid = old.get("client_id")
        if email not in active:
            raise RuntimeError(f"旧节点 {old.get('ip', '?')} 所属账号 {email or '?'} 不在账号文件中；"
                               "为避免覆盖有效配置，本次终止")
        if not cid or cid not in active[email] or cid in seen_clients:
            logf(f"[-] 旧节点 {old.get('ip', '?')} 已不在服务端，剔除失效记录")
            continue
        node = dict(old)
        node.pop("pinned", None)
        node.pop("pinned_at", None)
        node["state"] = "live"
        nodes.append(node)
        seen_clients.add(cid)
    return nodes, active


def error_text(response):
    return json.dumps(response, ensure_ascii=False)[:120] if isinstance(response, dict) else str(response)[:120]


def print_summary(nodes, target, out, nodes_path, started):
    print("\n" + "=" * 62)
    print("抽卡结果")
    print(f"{'#':>2} {'出口 IP':16}{'ISP':26}{'城市':14}{'欺诈':>4} {'住宅代理':>8}")
    for i, node in enumerate(nodes, 1):
        print(f"{i:>2} {node['ip']:16}{(node.get('isp') or '')[:24]:26}"
              f"{(node.get('city') or '')[:12]:14}{str(node.get('fraud')):>4} "
              f"{str(node.get('rp')):>8}")
    el = time.time() - started
    print(f"\n用时     : {int(el // 60)}分{int(el % 60)}秒")
    print(f"目标数量 : {target}")
    print(f"成功数量 : {len(nodes)}")
    print(f"完成率   : {(len(nodes) / target * 100):.1f}%")
    print(f"配置文件 : {out}")
    print(f"节点明细 : {nodes_path}")
    print("=" * 62)


def redraw_account_emails(saved_nodes):
    """返回 JSON 节点配置中记录的唯一账号列表（保持配置内顺序）。

    配置为空或节点文件尚不存在时返回空列表，由调用方回退到 --accounts 的
    账号范围；配置非空时只重抽其中记录的账号，而不是账号文件中的全部账号。
    """
    emails = []
    for node in saved_nodes:
        if not isinstance(node, dict):
            raise RuntimeError("节点 JSON 中存在非对象条目，无法确定要重抽的账号")
        email = node.get("account")
        if not email:
            raise RuntimeError(f"节点 {node.get('ip', '?')} 缺少 account 字段，无法重抽")
        if email not in emails:
            emails.append(email)
    return emails


def clear_nodes(accounts, active, logf=print):
    """--redraw：在线清空目标账号的活动代理，释放槽位后重新抽卡。

    目标账号在服务端可能还有未写回配置的活动代理（例如配置已被清空后再次
    重抽）。--redraw 的语义是重新钉卡，因此以 GET /network/proxies 的结果
    为准，逐个在线删除目标账号的活动 client；账号文件之外的其他账号完全不动。
    """
    by_email = {}
    for idx, acct in enumerate(accounts, 1):
        by_email[acct.get("email") or f"account-{idx}"] = acct
    removed = 0
    for email in sorted(active):
        if email not in by_email:
            raise RuntimeError(f"目标账号 {email} 缺少可在线清理的 api_key")
        for cid in sorted(active.get(email, set())):
            logf(f"[redraw] 在线移除账号 {email} 的活动代理 {cid}")
            U.remove_client_wait(by_email[email]["api_key"], cid)
            removed += 1
        active[email] = set()
    return removed


def main():
    ap = argparse.ArgumentParser(description="URnetwork 节点抽卡器")
    ap.add_argument("--nodes", type=int, required=True, help="目标节点总数量（含续跑保留节点）")
    ap.add_argument("--accounts", required=True, help="上游注册机产出的账号 JSON")
    ap.add_argument("--region", required=True, help="目标地区代码：tw / jp / us / hk / sg …")
    ap.add_argument("--out", default="", help="Clash 配置输出路径（普通模式必填；重抽模式可省略）")
    ap.add_argument("--nodes-out", default="", help="节点明细 JSON（默认与配置同名 .json）")
    ap.add_argument("--fraud-max", type=int, default=10, help="欺诈分上限（默认 10，0 = 只要零分）")
    ap.add_argument("--allow-rp", action="store_true", help="允许 Scamalytics 标记为住宅代理")
    ap.add_argument("--max-candidates", type=int, default=400, help="最多尝试多少个提供商")
    ap.add_argument("--cache", default="ipcache_cli.json", help="IP 情报缓存文件")
    ap.add_argument("--state", default="", help="已尝试提供商记录（默认与配置同名 .tried.json）")
    ap.add_argument("--redraw-config", metavar="CONFIG", nargs="?", const="", default=None,
                    help="重抽指定配置：在线清空目标账号的活动代理后重新抽卡；"
                         "不带路径时使用 --out 指向的配置（YAML/JSON 均可）")
    args = ap.parse_args()
    if args.nodes < 1 or args.max_candidates < 1 or args.fraud_max < 0:
        ap.error("--nodes/--max-candidates 必须大于 0，--fraud-max 不能小于 0")
    redraw_requested = args.redraw_config is not None
    if not args.out and not redraw_requested:
        ap.error("必须提供 --out，或用 --redraw-config 指定要重抽的配置文件")

    region = args.region.lower()
    started = time.time()
    if redraw_requested:
        if args.redraw_config:
            redraw_path = Path(args.redraw_config)
        else:
            if not args.out:
                ap.error("--redraw-config 不带路径时必须配合 --out 使用")
            redraw_path = Path(args.out)
    else:
        redraw_path = None
    if redraw_path is not None:
        suffix = redraw_path.suffix.lower()
        if suffix == ".json":
            out = redraw_path.with_suffix(".yaml")
            nodes_path = redraw_path
        elif suffix in (".yaml", ".yml"):
            out = redraw_path
            nodes_path = redraw_path.with_suffix(".json")
        else:
            ap.error("--redraw-config 只接受 .yaml / .yml / .json 配置文件")
        if not redraw_path.exists() and not nodes_path.exists():
            print(f"[i] 重抽目标 {redraw_path} 尚不存在，作为空配置处理，"
                  f"回退到 --accounts 的账号范围")
        elif not redraw_path.exists():
            print(f"[i] 重抽目标 {redraw_path} 不存在，仅读取同名节点明细 {nodes_path}")
        elif not nodes_path.exists():
            print(f"[i] 同名节点明细 {nodes_path} 不存在，按空配置处理，"
                  f"回退到 --accounts 的账号范围")
        if args.out and Path(args.out).resolve() != out.resolve():
            ap.error("--redraw-config 模式下 --out 必须省略或与目标配置一致")
        if args.nodes_out and Path(args.nodes_out).resolve() != nodes_path.resolve():
            ap.error("--redraw-config 模式下 --nodes-out 必须省略或与目标节点 JSON 一致")
    else:
        out = Path(args.out)
        nodes_path = Path(args.nodes_out) if args.nodes_out else out.with_suffix(".json")
    state_path = Path(args.state) if args.state else out.with_suffix(".tried.json")
    accounts_path = Path(args.accounts)
    output_paths = [out, nodes_path, state_path]
    resolved_outputs = [p.resolve() for p in output_paths]
    if len(set(resolved_outputs)) != len(resolved_outputs) or accounts_path.resolve() in resolved_outputs:
        ap.error("账号文件、Clash 输出、节点 JSON 和 tried 状态必须使用不同路径")
    if redraw_path is not None and redraw_path.resolve() == accounts_path.resolve():
        ap.error("重抽配置文件不能与账号文件相同")

    print("=" * 62)
    print("URnetwork 抽卡机")
    print(f"  当前出口 IP : {U.current_ip() or '未知'}")
    print(f"  目标地区    : {region.upper()}")
    if redraw_path is None:
        print(f"  目标节点数  : {args.nodes}（含已有有效节点）")
    else:
        print(f"  重抽范围    : 从 {nodes_path}（JSON 节点明细）的 account 字段取账号；"
              f"为空或不存在时回退到 --accounts 文件")
    print(f"  判定阈值    : fraud<={args.fraud_max}, allow_rp={args.allow_rp}")
    print(f"  重抽配置    : {redraw_path if redraw_path else '否'}")
    print("=" * 62)
    ok, detail = U.ur_reachable()
    if not ok:
        print(f"[致命] URnetwork 不可达（{detail}），终止运行。")
        return 2

    try:
        accounts = U.load_json(args.accounts, []) or []
        if not isinstance(accounts, list):
            raise RuntimeError(f"账号文件 {args.accounts} 顶层必须是数组")
        accounts = [x for x in accounts if isinstance(x, dict) and x.get("api_key")]
        if not accounts:
            print(f"[致命] 账号文件 {args.accounts} 里没有可用 api_key")
            return 2
        print(f"  上游账号    : {len(accounts)} 个")

        saved_nodes = U.load_json(nodes_path, []) or []
        if not isinstance(saved_nodes, list):
            raise RuntimeError(f"节点文件 {nodes_path} 顶层必须是数组")
        tried_raw = U.load_json(state_path, []) or []
        if not isinstance(tried_raw, list):
            raise RuntimeError(f"状态文件 {state_path} 顶层必须是数组")
        tried = set(tried_raw)

        target_count = args.nodes
        run_accounts = accounts
        if redraw_path is not None:
            emails = redraw_account_emails(saved_nodes)
            if not emails:
                why = "为空" if nodes_path.exists() else "不存在"
                print(f"  重抽账号    : {nodes_path} {why}，回退到账号文件 {args.accounts} 的 {len(accounts)} 个账号")
            else:
                by_email = {}
                for idx, acct in enumerate(accounts, 1):
                    by_email[acct.get("email") or f"account-{idx}"] = acct
                missing = [e for e in emails if e not in by_email]
                if missing:
                    raise RuntimeError(
                        f"目标 JSON 配置里的账号不在账号文件 {args.accounts} 中："
                        + ", ".join(missing) + "；请提供包含这些账号 api_key 的账号文件")
                # 复制并显式写入 email，保证后续 reconcile / 槽位/循环中的账号身份一致。
                run_accounts = [dict(by_email[e], email=e) for e in emails]
                # 重新抽卡的目标数量由配置 JSON 中记录的账号数决定；--nodes 仅用于普通抽卡。
                target_count = len(run_accounts)
                print(f"  重抽账号    : {len(run_accounts)} 个（来自 {nodes_path}：{', '.join(emails)}）")

        P = Progress(len(run_accounts), target_count, [])
        P.bind(0)

        # 先做完整对账；任一目标账号查询失败时停止，保留原文件，不做清槽。
        nodes, active = reconcile(run_accounts, saved_nodes, logf=P)
        P.nodes = nodes
        if redraw_path is not None:
            removed = clear_nodes(run_accounts, active, logf=P)
            nodes = []
            # 重抽是一次重新评估：清空该配置的旧节点和“已试提供商”记录，避免上次筛选失误的提供方被永久跳过。
            tried = set()
            write_results(nodes, nodes_path, out)
            U.save_json(state_path, sorted(tried))
            P.nodes = nodes
            used_ips = set()
            P(f"[redraw] 已在线清空目标账号活动代理 {removed} 条并清空已试记录，"
              f"重抽 {len(run_accounts)} 个账号")
        else:
            write_results(nodes, nodes_path, out)
            used_ips = {n["ip"] for n in nodes if n.get("ip")}
            tried.update(n.get("provider") for n in nodes if n.get("provider"))
            U.save_json(state_path, sorted(tried))
            P(f"有效旧节点 {len(nodes)} 条")
        if len(nodes) >= target_count:
            P("[✓] 已有有效节点达到目标，无需新建代理")
            print_summary(nodes, target_count, out, nodes_path, started)
            return 0

        lid, pool = location_id(region, "locations_cli.json")
        P(f"地区池 location_id={lid} provider_count={pool}")
        cands = candidates(lid, args.max_candidates, tried, logf=P)
        P(f"候选提供商 {len(cands)} 个（城市打散后，上限 {args.max_candidates}）")
        cfg = {"region": region, "fraud_max": args.fraud_max, "allow_rp": args.allow_rp}

        for ai, acct in enumerate(run_accounts, 1):
            if len(nodes) >= target_count:
                break
            P.bind(ai)
            key = acct["api_key"]
            email = acct.get("email") or f"account-{ai}"
            P(f"=== 账号 {email} ===")
            # 是否已有代理只认在线槽位查询结果，不从本地节点或标记推断。
            slot_clients = active.get(email, set())
            if slot_clients:
                P(f"[i] 账号已有活动代理 {sorted(slot_clients)}，跳过")
                continue

            for cand in cands:
                if len(nodes) >= target_count:
                    break
                provider = cand["provider"]
                if provider in tried:
                    continue

                st, response = U.create_client(key, "provider", provider, logf=P)
                if st != 200 or not isinstance(response, dict) or "proxy_config_result" not in response:
                    # 创建未成功不算试过，允许后续运行重试；槽位占用则换账号。
                    U.save_json(state_path, sorted(tried))
                    P(f"[x] create {provider[:8]} HTTP={st} {error_text(response)}")
                    if "client_limit_exceeded" in error_text(response):
                        P("[!] 槽位被占用，保留现场并切换账号")
                        break
                    continue

                proxy = U.proxy_of(response)
                cid = proxy.get("client_id")
                if not cid or not proxy.get("host") or not proxy.get("port") or not proxy.get("token"):
                    if cid:
                        try:
                            U.remove_client_wait(key, cid)
                        except Exception as cleanup_error:
                            P(f"[!] 不完整代理 {cid} 清理失败：{cleanup_error}")
                    raise RuntimeError(f"创建代理返回字段不完整：{error_text(response)}")
                active[email].add(cid)
                keep = False
                try:
                    # 状态写入也必须在 finally 保护内，失败时清理本轮临时代理。
                    tried.add(provider)
                    U.save_json(state_path, sorted(tried))
                    https_port = proxy.get("https_port") or (int(proxy["port"]) + 1)
                    ip, latency = U.probe(proxy["host"], proxy["port"], proxy["token"],
                                          timeout=15, https_port=https_port)
                    if not ip:
                        P(f"[x] dead {provider[:8]} {cand.get('city')}")
                        continue
                    node = {"name": f"UR-{region.upper()}-{ip.replace('.', '_')}", "ip": ip,
                            "host": proxy["host"], "https_port": https_port,
                            "port": proxy["port"], "token": proxy["token"], "client_id": cid,
                            "provider": provider, "account": email,
                            "lat_ms": latency, "state": "live"}
                    if ip in used_ips:
                        P(f"[x] dup-ip {ip}")
                        continue
                    try:
                        good, why = U.accept(node, cfg, args.cache)
                    except Exception as e:
                        good, why = False, f"check-exception {e}"
                    if not good:
                        P(f"[x] {ip:15} {why}")
                        continue

                    # 先持久化，成功后才把该 client 视为成品；写失败则走临时节点清理。
                    nodes.append(node)
                    try:
                        write_results(nodes, nodes_path, out)
                    except Exception:
                        nodes.pop()
                        raise
                    used_ips.add(ip)
                    keep = True
                    P(f"[✓] {ip:15} {(node.get('isp') or '')[:30]:30} "
                      f"fraud={node.get('fraud')} rp={node.get('rp')} "
                      f"broadcast={node.get('ippure_broadcast')}  ({cand.get('city')})")
                    P(f"[✓] 已写入 {nodes_path.name}（账号 {email} 完成）")
                    # 单槽位账号保留一个成品后立即换号，禁止继续抽而触发清槽。
                    break
                finally:
                    if not keep:
                        # 清理失败不能覆盖原始异常，也不能中断整轮抽卡。
                        try:
                            U.remove_client_wait(key, cid)
                        except Exception as cleanup_error:
                            P(f"[!] 临时代理 {cid} 清理失败，请手工核查：{cleanup_error}")
                        active[email].discard(cid)

        print_summary(nodes, target_count, out, nodes_path, started)
        return 0 if len(nodes) >= target_count else 1
    except KeyboardInterrupt:
        print("\n[!] 用户中断；已保留全部成品节点，临时代理由 finally 清理")
        return 130
    except Exception as e:
        print(f"\n[致命] 抽卡终止：{e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
