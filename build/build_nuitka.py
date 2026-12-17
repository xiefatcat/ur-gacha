#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在 CI 中使用 Nuitka 将全部命令行入口打包为单文件可执行程序。

本脚本只负责调用 Nuitka 和整理产物，不会在运行时执行生成的二进制。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = (
    ("ur_register.py", "ur-register"),
    ("ur_draw.py", "ur-draw"),
    ("tools/regions.py", "ur-regions"),
    ("tools/decrypt_release.py", "ur-decrypt-release"),
)
LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def platform_info():
    if sys.platform.startswith("linux"):
        name = "linux"
    elif os.name == "nt":
        name = "windows"
    else:
        raise SystemExit(f"不支持的构建平台: {sys.platform}")
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if not arch:
        raise SystemExit(f"不支持的 CPU 架构: {machine}")
    return name, arch


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(output_dir, label):
    platform_name, arch = platform_info()
    nuitka_root = output_dir / "nuitka-work"
    output_dir.mkdir(parents=True, exist_ok=True)
    if nuitka_root.exists():
        shutil.rmtree(nuitka_root)
    for stale in output_dir.glob("ur-gacha-*.zip*"):
        stale.unlink()
    archive = output_dir.parent / f"ur-gacha-{label}-{platform_name}.zip"
    archive_checksum = archive.with_name(archive.name + ".sha256")
    for stale in (archive, archive_checksum):
        if stale.exists():
            stale.unlink()

    built = []
    for entry, slug in TARGETS:
        entry_path = ROOT / entry
        if not entry_path.is_file():
            raise SystemExit(f"缺少入口文件: {entry}")
        binary_name = f"{slug}-{platform_name}-{arch}"
        if platform_name == "windows":
            binary_name += ".exe"
        work_dir = nuitka_root / slug
        cmd = [
            sys.executable, "-m", "nuitka",
            "--onefile",
            "--assume-yes-for-downloads",
            f"--output-dir={work_dir}",
            f"--output-filename={binary_name}",
            "--include-module=urcommon",
            "--product-name=ur-gacha",
            "--file-description=URnetwork command line tool",
            entry,
        ]
        if platform_name == "windows":
            cmd.insert(3, "--msvc=latest")
            cmd.insert(4, "--product-version=1.0.0")
            cmd.insert(5, "--file-version=1.0.0")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        print(f"[build] {entry} -> {binary_name}", flush=True)
        result = subprocess.run(cmd, cwd=str(ROOT), env=env)
        if result.returncode != 0:
            raise SystemExit(f"Nuitka 构建失败: {entry} (退出码 {result.returncode})")
        source = work_dir / binary_name
        if not source.is_file():
            candidates = list(work_dir.glob(binary_name + "*"))
            if len(candidates) == 1 and candidates[0].is_file():
                source = candidates[0]
            else:
                raise SystemExit(f"未找到构建产物: {source}")
        dest = output_dir / source.name
        shutil.copy2(source, dest)
        if os.name != "nt":
            os.chmod(dest, 0o755)
        built.append(dest)

    # 运行所需的示例配置和说明随产物一起分发；真实 mail_config.json 永远由使用者提供。
    shutil.copy2(ROOT / "mail_config.example.json", output_dir / "mail_config.example.json")
    shutil.copy2(ROOT / "README.md", output_dir / "README.md")

    info = [
        f"label: {label}",
        f"platform: {platform_name}",
        f"architecture: {arch}",
        f"commit: {os.environ.get('GITHUB_SHA', 'workspace')}",
        "binaries: " + ", ".join(path.name for path in built),
        "",
        "将 mail_config.json 放在 ur-register 可执行文件同一目录，或设置 UR_MAIL_CONFIG 指向配置文件。",
        "运行 ur-register/ur-draw/ur-regions 需要系统提供 curl；运行 ur-decrypt-release 还需要 gpg。",
    ]
    (output_dir / "BUILD-INFO.txt").write_text("\n".join(info) + "\n", encoding="utf-8")

    checksums = []
    for path in sorted(output_dir.iterdir()):
        if path.is_file() and path.name != "SHA256SUMS.txt":
            checksums.append(f"{sha256(path)}  {path.name}")
    (output_dir / "SHA256SUMS.txt").write_text("\n".join(checksums) + "\n", encoding="utf-8")

    # 平台压缩包用于 Release 分发；压缩包自身另附 SHA-256。
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(output_dir.iterdir()):
            if path.is_file() and path.name != "SHA256SUMS.txt":
                zf.write(path, arcname=path.name)
        zf.write(output_dir / "SHA256SUMS.txt", arcname="SHA256SUMS.txt")
    archive_checksum.write_text(
        f"{sha256(archive)}  {archive.name}\n", encoding="utf-8")

    shutil.rmtree(nuitka_root, ignore_errors=True)
    print(f"[build] 完成: {', '.join(p.name for p in built)}", flush=True)
    print(f"[build] 压缩包: {archive.name}", flush=True)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="使用 Nuitka 构建 URnetwork 工具可执行文件")
    parser.add_argument("--output-dir", default="dist", help="产物输出目录，默认 dist")
    parser.add_argument("--label", default=os.environ.get("BUILD_LABEL", "dev"),
                        help="构建标签，用于校验产物命名；也可通过 BUILD_LABEL 环境变量传入")
    args = parser.parse_args()
    if not LABEL_RE.fullmatch(args.label):
        raise SystemExit("构建标签只能包含字母、数字、点、下划线和连字符，且不超过 64 个字符")
    output_dir = Path(args.output_dir).expanduser()
    if not output_dir.is_absolute():
        output_dir = (ROOT / output_dir).resolve()
    if output_dir == ROOT or output_dir in ROOT.parents:
        raise SystemExit("输出目录不能是仓库根目录或其父目录")
    build(output_dir, args.label)


if __name__ == "__main__":
    main()
