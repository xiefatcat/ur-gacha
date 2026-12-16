# -*- coding: utf-8 -*-
"""regions.py — 查看 URnetwork 当前可选的地区池

数据来源：GET /network/provider-locations
每个地区给出 provider_count（当前在线提供商数量），这个数字决定抽卡时有多少候选可挑。

用法:
    python tools/regions.py                 # 按提供商数量降序，全部列出
    python tools/regions.py --min 50        # 只看 provider_count >= 50 的地区
    python tools/regions.py --privacy       # 只看 strong_privacy 地区
    python tools/regions.py --json          # 输出 JSON，便于脚本处理
    python tools/regions.py --cache PATH    # 同时把结果写入指定缓存文件
退出码:
    0 成功 / 2 拉取失败
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import urcommon as U


def fetch(proxy=""):
    """拉取地区池，返回 country 级地区列表。"""
    st, r = U.http("GET", U.API + "/network/provider-locations", timeout=30, proxy=proxy)
    if st != 200 or not isinstance(r, dict):
        raise RuntimeError(f"拉取地区池失败 HTTP={st} {str(r)[:180]}")
    locs = [x for x in r.get("locations") or [] if x.get("location_type") == "country"]
    locs.sort(key=lambda x: -(x.get("provider_count") or 0))
    return locs


def main(argv=None):
    ap = argparse.ArgumentParser(description="查看 URnetwork 可选地区池")
    ap.add_argument("--min", type=int, default=0, help="只显示 provider_count >= 该值的地区")
    ap.add_argument("--privacy", action="store_true", help="只显示 strong_privacy 地区")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--cache", default="", help="把结果写入指定缓存文件，如 locations_cli.json")
    ap.add_argument("--proxy", default="", help="拉取时走的代理，默认直连")
    args = ap.parse_args(argv)

    try:
        locs = fetch(args.proxy)
    except Exception as e:
        print(f"[致命] {e}")
        return 2

    if args.cache:
        U.save_json(args.cache, locs)
        print(f"已写入缓存 {args.cache}（{len(locs)} 条）\n", file=sys.stderr)

    rows = locs
    if args.privacy:
        rows = [x for x in rows if x.get("strong_privacy")]
    if args.min:
        rows = [x for x in rows if (x.get("provider_count") or 0) >= args.min]

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0

    if not rows:
        print("没有符合条件的地区。")
        return 0

    print(f"{'代码':6}{'地区':32}{'提供商':>8}  {'稳定':6}{'强隐私':6}{'location_id'}")
    print("-" * 100)
    for x in rows:
        cc = (x.get("country_code") or "").lower()
        print(f"{cc:6}{(x.get('name') or '')[:30]:32}"
              f"{(x.get('provider_count') or 0):>8}  "
              f"{'yes' if x.get('stable') else 'no':6}"
              f"{'yes' if x.get('strong_privacy') else 'no':6}"
              f"{x.get('location_id')}")
    print(f"\n共 {len(rows)} 个地区（全部 {len(locs)} 个）")
    print("provider_count 越大，抽卡时候选越多；小于 10 的地区通常抽不出干净出口。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
