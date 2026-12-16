# -*- coding: utf-8 -*-
"""ur_register.py — URnetwork 注册机

输入：账号数量、保存文件位置
自检：通过正式注册所用的同一代理检查出口 IP 与 URnetwork 可达性
输出：可直接被 ur_draw.py 读取的完整账号 JSON
续跑：中间状态写入独立的 .register-state.json，失败不会重复创建账号。
"""
import argparse
import random
import string
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import urcommon as U


def rand(n=10):
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def selfcheck(proxy=""):
    print("=" * 62)
    print("URnetwork 注册机 · 自检")
    ip = U.current_ip(proxy=proxy)
    print(f"  注册出口自检 : {'正常' if ip else '获取失败'}")
    ok, detail = U.ur_reachable(proxy=proxy)
    print(f"  URnetwork   : {'可达' if ok else '不可达'}")
    print("=" * 62)
    if not ok:
        print("[致命] 注册出口无法访问 URnetwork API，终止运行。")
        sys.exit(2)
    if not ip:
        print("[警告] 取不到注册出口 IP，继续尝试注册。")


def public_account(state):
    """下游只接收完整、稳定的账号字段，不暴露续跑用会话状态。"""
    return {"email": state["email"], "password": state["password"],
            "network": state["network"], "user_name": state["user_name"],
            "api_key": state["api_key"], "auth_code": state["auth_code"],
            "created": int(state.get("created") or time.time())}


def checkpoint(state, state_path):
    if state_path is not None:
        U.save_json(state_path, state)


def one_account(idx, prefix, wait_code, proxy, state=None, state_path=None, display=print):
    """创建或恢复一个账号；每个远端阶段成功后立即保存检查点。

    display 只接收不含凭据的阶段与状态文字，因此无论显示模式如何都不会泄露密钥。
    """
    state = state if isinstance(state, dict) else {}
    if state.get("stage") == "complete":
        return public_account(state)

    state.setdefault("idx", idx)
    state.setdefault("user_name", f"{prefix}{idx}{rand(4).lower()}")
    state.setdefault("network", state["user_name"] + "net")
    state.setdefault("password", "Ur" + rand(10) + "9z")
    state.setdefault("created", int(time.time()))
    checkpoint(state, state_path)

    if not state.get("mailbox_jwt"):
        st, mailbox = U.mailbox(state["user_name"], proxy=proxy)
        if st != 200 or not isinstance(mailbox, dict) \
                or not mailbox.get("address") or not mailbox.get("jwt"):
            raise RuntimeError(f"创建临时邮箱失败 HTTP={st}")
        state["email"] = mailbox["address"]
        state["mailbox_jwt"] = mailbox["jwt"]
        checkpoint(state, state_path)

    email = state["email"]
    if not state.get("signup_done"):
        st, response = U.signup(email, state["password"], state["network"],
                                state["user_name"], proxy=proxy)
        msg = response if isinstance(response, str) else (response or {}).get("error") or response
        if st != 200 or not isinstance(response, dict):
            code = msg.get("code") if isinstance(msg, dict) else ""
            raise RuntimeError(f"网络创建失败 HTTP={st}" + (f" {code}" if code else ""))
        state["signup_done"] = True
        checkpoint(state, state_path)

        verification = response.get("verification_required") or {}
        err = verification.get("send_error") or {}
        if err:
            wait = int(err.get("retry_after_seconds") or 300)
            display(f"  [i] 发码被限速({err.get('code')})，等待 {wait}s")
            time.sleep(wait + 5)
            st2, resent = U.verify_send(email, proxy=proxy)
            if st2 != 200:
                display(f"  [!] 补发验证码 HTTP={st2}，继续轮询邮箱")

    if not state.get("network_jwt") and not state.get("verify_code"):
        deadline = time.monotonic() + wait_code
        resend_at = time.monotonic() + 150
        while time.monotonic() < deadline and not state.get("verify_code"):
            st, mail_response = U.mails(state["mailbox_jwt"], proxy=proxy)
            if st != 200 or not isinstance(mail_response, dict):
                raise RuntimeError(f"读取邮箱失败 HTTP={st}")
            for mail in mail_response.get("results") or []:
                code = U.extract_code(mail.get("raw") or "")
                if code:
                    state["verify_code"] = code
                    checkpoint(state, state_path)
                    break
            if not state.get("verify_code"):
                if time.monotonic() > resend_at:
                    st2, resent = U.verify_send(email, proxy=proxy)
                    retry = 150
                    if isinstance(resent, dict):
                        error = resent.get("error") or {}
                        retry = max(retry, int(error.get("retry_after_seconds") or 0))
                    resend_at = time.monotonic() + retry
                    if st2 != 200:
                        display(f"  [!] 重发验证码 HTTP={st2}，{retry}s 后再试")
                time.sleep(8)
        if not state.get("verify_code"):
            raise RuntimeError("收码超时（验证码未到）；续跑状态已保留")

    if not state.get("network_jwt"):
        st, verified = U.verify(email, state["verify_code"], proxy=proxy)
        jwt = ((verified or {}).get("network") or {}).get("by_jwt") if isinstance(verified, dict) else None
        if not jwt:
            raise RuntimeError(f"验证码校验失败 HTTP={st}")
        state["network_jwt"] = jwt
        checkpoint(state, state_path)

    if not state.get("session_jwt"):
        last_error = None
        for attempt in range(2):
            if not state.get("auth_code"):
                st, created = U.code_create(state["network_jwt"], proxy=proxy)
                auth_code = created.get("auth_code") if isinstance(created, dict) else None
                if not auth_code:
                    raise RuntimeError(f"取授权码失败 HTTP={st}")
                state["auth_code"] = auth_code
                checkpoint(state, state_path)
            st, logged_in = U.code_login(state["auth_code"], proxy=proxy)
            session = logged_in.get("by_jwt") if isinstance(logged_in, dict) else None
            if session:
                state["session_jwt"] = session
                checkpoint(state, state_path)
                break
            last_error = f"HTTP={st}"
            # 授权码可能已使用或过期；保留 network_jwt，下次重新生成授权码。
            state.pop("auth_code", None)
            checkpoint(state, state_path)
        if not state.get("session_jwt"):
            raise RuntimeError(f"授权码兑换失败 {last_error}；续跑状态已保留")

    if not state.get("api_key"):
        st, key_response = U.make_api_key(state["session_jwt"], proxy=proxy)
        key = key_response.get("api_key") if isinstance(key_response, dict) else None
        if not key:
            raise RuntimeError(f"创建 API Key 失败 HTTP={st}；续跑状态已保留")
        state["api_key"] = key
        state["stage"] = "complete"
        checkpoint(state, state_path)

    return public_account(state)


def build_parser():
    ap = argparse.ArgumentParser(description="URnetwork 注册机")
    ap.add_argument("--count", type=int, required=True, help="本次新增账号数量")
    ap.add_argument("--out", required=True, help="完整账号保存文件（JSON，追加写）")
    ap.add_argument("--proxy", default="", help="注册走的代理，如 http://user:pass@host:port（默认直连当前网络）")
    ap.add_argument("--prefix", default="urnet", help="邮箱/网络名前缀")
    ap.add_argument("--wait-code", type=int, default=300, help="单账号收码最长等待秒数")
    ap.add_argument("--max-fail", type=int, default=3, help="连续失败多少次后终止")
    ap.add_argument("--state", default="", help="续跑状态文件（默认与账号文件同名 .register-state.json）")
    visibility = ap.add_mutually_exclusive_group()
    visibility.add_argument("--show-credentials", dest="show_credentials", action="store_true",
                            help="仅在可信的本地终端显示邮箱、密码、用户名和 API Key")
    visibility.add_argument("--hide-credentials", dest="show_credentials", action="store_false",
                            help="隐藏凭据并只输出不含机密的进度；未指定任一方时默认隐藏")
    ap.set_defaults(show_credentials=False)
    return ap


def main():
    ap = build_parser()
    args = ap.parse_args()
    if args.count < 1 or args.wait_code < 1 or args.max_fail < 1:
        ap.error("--count/--wait-code/--max-fail 必须大于 0")

    out = Path(args.out)
    state_path = Path(args.state) if args.state else out.with_suffix(".register-state.json")
    if out.resolve() == state_path.resolve():
        ap.error("账号文件与续跑状态文件必须使用不同路径")
    try:
        U.mail_config()
    except RuntimeError as e:
        print(f"[致命] {e}")
        return 2
    selfcheck(args.proxy)

    try:
        accounts = U.load_json(out, []) or []
        if not isinstance(accounts, list):
            raise RuntimeError(f"账号文件 {out} 顶层必须是数组")
        state = U.load_json(state_path, {}) or {}
        if not isinstance(state, dict):
            raise RuntimeError(f"续跑文件 {state_path} 顶层必须是对象")
        print(f"  目标数量    : {args.count}")
        print(f"  保存位置    : {out}")
        print(f"  已有账号    : {len(accounts)}")
        print(f"  续跑状态    : {state.get('stage', '新建')}")
        print(f"  凭据显示    : {'开启（仅可信终端）' if args.show_credentials else '隐藏'}")
        print("=" * 62)

        started = time.time()
        succeeded = failed = streak = 0
        while succeeded < args.count:
            idx = int(state.get("idx") or (len(accounts) + 1))
            print(f"\n[{idx}] {'恢复' if state else '注册'}中 …", flush=True)
            try:
                acct = one_account(idx, args.prefix, args.wait_code, args.proxy,
                                   state=state, state_path=state_path)
                # 若上次已写账号文件、但未删除 complete 状态，先去重再继续新账号。
                if any(x.get("email") == acct["email"] for x in accounts if isinstance(x, dict)):
                    if args.show_credentials:
                        print(f"  [i] 账号 {acct['email']} 已落盘，清除续跑状态")
                    else:
                        print("  [i] 该账号已落盘，清除续跑状态", flush=True)
                    state = {}
                    state_path.unlink(missing_ok=True)
                    continue
                accounts.append(acct)
                try:
                    U.save_json(out, accounts)
                except Exception:
                    accounts.pop()
                    raise
                state = {}
                state_path.unlink(missing_ok=True)
            except Exception as e:
                failed += 1
                streak += 1
                if args.show_credentials:
                    print(f"  [x] 失败: {e}", flush=True)
                else:
                    print(f"  [x] 失败（HTTP/阶段错误，已隐藏详情）", flush=True)
                if "Too many accounts" in str(e) or "429" in str(e):
                    print("  [!] 命中注册限速；保留续跑状态，可换出口后继续")
                if streak >= args.max_fail:
                    print(f"  [!] 连续失败 {streak} 次，终止运行")
                    break
                time.sleep(5)
                continue
            succeeded += 1
            streak = 0
            if args.show_credentials:
                print(f"  [✓] 邮箱   : {acct['email']}")
                print(f"      密码   : {acct['password']}")
                print(f"      名称   : {acct['network']} (user_name={acct['user_name']})")
                print(f"      API_KEY: {acct['api_key']}")
            else:
                print(f"  [✓] 账号 #{idx} 已保存（凭据已隐藏）")

        el = time.time() - started
        total = succeeded + failed
        rate = (succeeded / total * 100) if total else 0.0
        print("\n" + "=" * 62)
        print(f"用时      : {int(el // 60)}分{int(el % 60)}秒")
        print(f"目标数量  : {args.count}")
        print(f"成功数量  : {succeeded}")
        print(f"失败次数  : {failed}")
        print(f"成功率    : {rate:.1f}%")
        print(f"账号文件  : {out}  (共 {len(accounts)} 条，可直接给 ur_draw.py)")
        print(f"续跑文件  : {state_path}")
        print("=" * 62)
        return 0 if succeeded >= args.count else 1
    except KeyboardInterrupt:
        print("\n[!] 用户中断，续跑状态已保留")
        return 130
    except Exception as e:
        if args.show_credentials:
            print("\n[致命] 脚本异常，原文件未被清空：")
            traceback.print_exc()
        else:
            print(f"\n[致命] 脚本异常（{type(e).__name__}），原文件未被清空；详细内容已隐藏")
        return 2


if __name__ == "__main__":
    sys.exit(main())
