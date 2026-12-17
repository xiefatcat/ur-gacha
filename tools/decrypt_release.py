#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动下载、校验并解密 URnetwork 加密账号 Release。

用法:
    python tools/decrypt_release.py
    python tools/decrypt_release.py --tag urnet-1.2.0 --output accounts.json
    python tools/decrypt_release.py --asset urnet-accounts-1.2.0.json.gpg

脚本默认从 xiefatcat/ur-gacha 的最新 GitHub Release 下载唯一的 .json.gpg
密文及其 .sha256 校验文件，校验通过后调用 GPG 对称解密，并在写入前验证
账号 JSON 结构。口令只能通过隐藏输入或 --passphrase-file 提供，不会出现在
命令行参数、日志或脚本输出中。

退出码: 0 成功 / 2 失败
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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

DEFAULT_REPO = "xiefatcat/ur-gacha"
USER_AGENT = "ur-gacha-decrypt/1.0"
MAX_META_BYTES = 4 * 1024 * 1024
MAX_ASSET_BYTES = 32 * 1024 * 1024
MAX_ACCOUNT_BYTES = 32 * 1024 * 1024
ACCOUNT_TEXT_FIELDS = ("email", "password", "network", "user_name", "api_key", "auth_code")
ASSET_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.json\.gpg")
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
CHECKSUM_RE = re.compile(r"([0-9a-fA-F]{64})(?:\s+\*?(.+))?")


class DecryptError(RuntimeError):
    """可向用户展示的错误，不包含口令、密文或响应正文。"""


def _github_json(url, timeout):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_META_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise DecryptError("未找到 Release 或资源（HTTP 404）；可用 --tag 指定已存在的标签") from None
        raise DecryptError(f"GitHub API 请求失败 HTTP={exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise DecryptError(f"GitHub API 请求失败：{reason}") from None
    if len(raw) > MAX_META_BYTES:
        raise DecryptError("GitHub API 响应过大")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise DecryptError("GitHub API 返回的不是有效 JSON") from None


def _download(url, dest, timeout):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise DecryptError("Release 资产下载地址不是 HTTPS")
    req = urllib.request.Request(url, headers={
        "Accept": "application/octet-stream",
        "User-Agent": USER_AGENT,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as out:
            total = 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_ASSET_BYTES:
                    raise DecryptError("下载的资产超过大小上限")
                out.write(chunk)
    except DecryptError:
        raise
    except urllib.error.HTTPError as exc:
        raise DecryptError(f"下载 Release 资产失败 HTTP={exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise DecryptError(f"下载 Release 资产失败：{reason}") from None
    if total == 0:
        raise DecryptError("下载到的 Release 资产为空")


def _release_info(repo, tag, timeout):
    if not REPO_RE.fullmatch(repo or ""):
        raise DecryptError("--repo 必须是 owner/repo 格式")
    if tag:
        if any(ch.isspace() or ord(ch) < 32 for ch in tag):
            raise DecryptError("--tag 不能包含空白或控制字符")
        url = "https://api.github.com/repos/{}/releases/tags/{}".format(
            repo, urllib.parse.quote(tag, safe=""))
    else:
        url = f"https://api.github.com/repos/{repo}/releases/latest"
    release = _github_json(url, timeout)
    if not isinstance(release, dict):
        raise DecryptError("GitHub API 返回的 Release 格式无效")
    return release


def _select_assets(release):
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise DecryptError("Release 中缺少 assets 列表")
    encrypted = []
    for asset in assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            continue
        name = asset["name"]
        if name.endswith(".json.gpg"):
            if not ASSET_NAME_RE.fullmatch(name) or ".." in name:
                raise DecryptError("Release 中的密文资产名不符合预期")
            encrypted.append(asset)
    if len(encrypted) != 1:
        raise DecryptError(f"Release 中应恰好包含一个 .json.gpg 密文资产，实际找到 {len(encrypted)} 个")
    cipher = encrypted[0]
    checksum_name = cipher["name"] + ".sha256"
    checksums = [
        asset for asset in assets
        if isinstance(asset, dict) and asset.get("name") == checksum_name
    ]
    if len(checksums) != 1:
        raise DecryptError("Release 中缺少唯一的密文 .sha256 校验资产")
    for asset in (cipher, checksums[0]):
        size = asset.get("size")
        if isinstance(size, int) and size > MAX_ASSET_BYTES:
            raise DecryptError("Release 资产超过大小上限")
        url = asset.get("browser_download_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise DecryptError("Release 资产缺少 HTTPS 下载地址")
    return {
        "name": cipher["name"],
        "cipher_url": cipher["browser_download_url"],
        "checksum_url": checksums[0]["browser_download_url"],
    }


def _find_gpg(explicit):
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("GPG_EXE"):
        candidates.append(os.environ["GPG_EXE"])
    candidates.extend(filter(None, (shutil.which("gpg"), shutil.which("gpg.exe"))))
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            git_root = Path(git).resolve().parent.parent
            candidates.append(str(git_root / "usr" / "bin" / "gpg.exe"))
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                candidates.append(str(Path(base) / "Git" / "usr" / "bin" / "gpg.exe"))
    seen = set()
    for candidate in candidates:
        path = Path(candidate).expanduser()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            return str(path)
    raise DecryptError(
        "未找到 GPG；请安装 GnuPG，或把 gpg 加入 PATH，"
        "也可以用 --gpg 指定可执行文件路径"
    )


def _read_passphrase(path):
    if path:
        pass_path = Path(path).expanduser()
        try:
            raw = pass_path.read_text("utf-8")
        except (OSError, UnicodeError):
            raise DecryptError("无法读取口令文件") from None
        passphrase = raw.rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            raise DecryptError("当前不是交互终端；请使用 --passphrase-file 指定口令文件")
        passphrase = getpass.getpass("URnetwork Release 解密口令: ")
    if not passphrase:
        raise DecryptError("口令为空")
    if any(ch in passphrase for ch in ("\r", "\n", "\x00")):
        raise DecryptError("口令文件只能包含一行口令")
    return passphrase


def _read_checksum(checksum_path, expected_name):
    try:
        raw = checksum_path.read_text("utf-8")
    except (OSError, UnicodeError):
        raise DecryptError("无法读取 .sha256 校验文件") from None
    if len(raw) > 4096:
        raise DecryptError(".sha256 校验文件格式无效")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(lines) != 1:
        raise DecryptError(".sha256 校验文件应只包含一行")
    match = CHECKSUM_RE.fullmatch(lines[0])
    if not match:
        raise DecryptError(".sha256 校验文件格式无效")
    expected = match.group(1).lower()
    listed_name = match.group(2)
    if listed_name is not None and listed_name.strip() != expected_name:
        raise DecryptError(".sha256 校验文件中的文件名与密文不一致")
    return expected


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        while True:
            chunk = fp.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _verify_checksum(cipher_path, checksum_path, expected_name):
    expected = _read_checksum(checksum_path, expected_name)
    actual = _sha256_file(cipher_path)
    if actual != expected:
        raise DecryptError("密文 SHA-256 校验失败，文件可能不完整或被修改")


def _decrypt_with_gpg(gpg, cipher_path, output_path, passphrase):
    cmd = [
        gpg, "--batch", "--yes", "--no-tty",
        "--pinentry-mode", "loopback", "--passphrase-fd", "0",
        "--output", str(output_path), "--decrypt", str(cipher_path),
    ]
    try:
        result = subprocess.run(
            cmd, input=passphrase.encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=600, check=False,
        )
    except subprocess.TimeoutExpired:
        raise DecryptError("GPG 解密超时") from None
    except OSError:
        raise DecryptError("无法启动 GPG") from None
    if result.returncode != 0 or not output_path.is_file():
        raise DecryptError(f"GPG 解密失败（退出码 {result.returncode}）；口令错误或密文损坏")
    try:
        os.chmod(output_path, 0o600)
    except OSError:
        pass


def _load_and_validate_accounts(path):
    try:
        raw = path.read_bytes()
    except OSError:
        raise DecryptError("无法读取解密结果") from None
    if not raw or len(raw) > MAX_ACCOUNT_BYTES:
        raise DecryptError("解密结果为空或过大")
    try:
        accounts = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise DecryptError("解密结果不是有效的 UTF-8 JSON") from None
    if not isinstance(accounts, list) or not accounts:
        raise DecryptError("解密结果必须是非空账号数组")
    for index, account in enumerate(accounts, 1):
        if not isinstance(account, dict):
            raise DecryptError(f"第 {index} 条账号不是 JSON 对象")
        for field in ACCOUNT_TEXT_FIELDS:
            value = account.get(field)
            if not isinstance(value, str) or not value.strip():
                raise DecryptError(f"第 {index} 条账号缺少有效字段 {field}")
        created = account.get("created")
        if isinstance(created, bool) or not isinstance(created, (int, float)):
            raise DecryptError(f"第 {index} 条账号缺少有效字段 created")
    return accounts


def _write_atomic(output, accounts):
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            json.dump(accounts, fp, ensure_ascii=False, indent=1)
            fp.write("\n")
            fp.flush()
            os.fsync(fp.fileno())
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            pass
        os.replace(temp_path, output)
        try:
            os.chmod(output, 0o600)
        except OSError:
            pass
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def build_parser():
    parser = argparse.ArgumentParser(
        description="自动下载、校验并解密 URnetwork GitHub Release 中的账号 JSON")
    parser.add_argument("--repo", default=DEFAULT_REPO,
                        help=f"GitHub 仓库，默认 {DEFAULT_REPO}")
    parser.add_argument("--tag", default="",
                        help="Release 标签；省略时使用最新 Release")
    parser.add_argument("--asset", default="",
                        help="不下载 Release，直接解密本地 .json.gpg；同目录需有 .sha256")
    parser.add_argument("--output", default="accounts.json",
                        help="解密后的账号 JSON 输出路径，默认 accounts.json")
    parser.add_argument("--passphrase-file", default="",
                        help="从文件读取口令；省略时在终端隐藏输入。不要把口令写入命令行参数")
    parser.add_argument("--gpg", default="",
                        help="GPG 可执行文件路径；省略时从 GPG_EXE、PATH 和 Git 安装目录查找")
    parser.add_argument("--force", action="store_true",
                        help="允许覆盖已存在的输出文件")
    parser.add_argument("--timeout", type=int, default=90,
                        help="网络请求超时秒数，默认 90")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout 必须大于 0")
    if args.asset and args.tag:
        parser.error("--asset 与 --tag 不能同时使用")
    output = Path(args.output).expanduser()
    try:
        if output.exists() and not args.force:
            raise DecryptError("输出文件已存在；如需覆盖请加 --force")
        gpg = _find_gpg(args.gpg)
        passphrase = _read_passphrase(args.passphrase_file)
        output.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix=".urnet-decrypt-", dir=str(output.parent)) as tmp:
            temp_dir = Path(tmp)
            if args.asset:
                cipher_path = Path(args.asset).expanduser()
                if not cipher_path.is_file():
                    raise DecryptError("指定的密文文件不存在")
                checksum_path = cipher_path.with_name(cipher_path.name + ".sha256")
                if not checksum_path.is_file():
                    raise DecryptError("密文同目录下缺少 .sha256 校验文件")
                if output.resolve() in (cipher_path.resolve(), checksum_path.resolve()):
                    raise DecryptError("--output 不能与密文或校验文件相同")
                expected_name = cipher_path.name
            else:
                release = _release_info(args.repo, args.tag, args.timeout)
                info = _select_assets(release)
                expected_name = info["name"]
                cipher_path = temp_dir / "asset.json.gpg"
                checksum_path = temp_dir / "asset.json.gpg.sha256"
                _download(info["cipher_url"], cipher_path, args.timeout)
                _download(info["checksum_url"], checksum_path, args.timeout)

            _verify_checksum(cipher_path, checksum_path, expected_name)
            decrypted_path = temp_dir / "accounts.json"
            _decrypt_with_gpg(gpg, cipher_path, decrypted_path, passphrase)
            accounts = _load_and_validate_accounts(decrypted_path)
            if output.exists() and not args.force:
                raise DecryptError("输出文件已存在；如需覆盖请加 --force")
            _write_atomic(output, accounts)
    except DecryptError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130
    print(f"解密成功：{len(accounts)} 条账号已写入 {output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
