#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建飞牛 fnOS 应用包 (.fpk)。

优先调用官方 fnpack 1.3.4 (`fnpack build --nosign`) 打包，保证与飞牛应用中心
的包格式校验完全一致；若本机没有 fnpack，则退回到等价的纯标准库打包实现。

关键规范（官方 developer.fnnas.com）：
- 根目录必须包含 manifest、app.tgz、cmd/(9 个脚本)、config/(privilege,resource)、
  wizard/、ICON.PNG(64x64)、ICON_256.PNG(256x256)
- manifest.checksum = app.tgz 字节内容的 MD5
- app.tgz 内含 ui/config、ui/images/icon_64.png 与 icon_256.png
"""
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib

ROOT = os.path.dirname(os.path.abspath(__file__))
FPK_SRC = os.path.join(ROOT, "fpk")
WORKSPACE = os.path.dirname(ROOT)


def get_version():
    """从 fpk/manifest 读取版本号，用于输出文件名。"""
    mf = open(os.path.join(FPK_SRC, "manifest"), encoding="utf-8").read()
    for l in mf.splitlines():
        if "=" in l and l.split("=", 1)[0].strip() == "version":
            return l.split("=", 1)[1].strip()
    return "1.0.0"


OUT = os.path.join(ROOT, "dist", "prestigecoverdl-%s.fpk" % get_version())

FONT = {
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
}

LIFECYCLE_STUB = """#!/bin/bash

### This script is called during application lifecycle.
exit 0
"""


def make_png(size):
    """生成圆角蓝紫渐变 + 白色 CD 字样的 PNG 图标（纯标准库），返回 PNG 字节。"""
    rows = []
    radius = size * 0.22
    letter_w, letter_h = 5, 7
    gap = 1
    total_w = letter_w * 2 + gap
    scale = size * 0.56 / total_w
    sx, sy = scale, scale * 1.05
    ox = (size - total_w * sx) / 2
    oy = (size - letter_h * sy) / 2
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            dx = max(radius - x, 0, x - (size - 1 - radius))
            dy = max(radius - y, 0, y - (size - 1 - radius))
            if dx * dx + dy * dy > radius * radius:
                row.extend((0, 0, 0, 0))
                continue
            t = (x + y) / (2.0 * size)
            r = int(37 + (124 - 37) * t)
            g = int(99 + (58 - 99) * t)
            b = int(235 + (237 - 235) * t)
            in_letter = False
            for ci, ch in enumerate("CD"):
                bx = ox + ci * (letter_w + gap) * sx
                if bx <= x < bx + letter_w * sx and oy <= y < oy + letter_h * sy:
                    gx = int((x - bx) / sx)
                    gy = int((y - oy) / sy)
                    if 0 <= gy < letter_h and 0 <= gx < letter_w and FONT[ch][gy][gx] == "1":
                        in_letter = True
                        break
            if in_letter:
                r, g, b = 255, 255, 255
            row.extend((r, g, b, 255))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def add_tree(tf, src, arcname):
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in sorted(files):
            if fn.endswith(".pyc") or fn.endswith(".log") or fn == ".DS_Store":
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, src).replace("\\", "/")
            tf.add(full, arcname + "/" + rel if arcname else rel)


def find_fnpack():
    env = os.environ.get("FNPACK")
    if env and os.path.isfile(env):
        return env
    candidates = [
        os.path.join(WORKSPACE, "fnpack-1.3.4-windows-amd64.exe"),
        os.path.join(WORKSPACE, "fnpack", "fnpack"),
        os.path.join(ROOT, "tools", "fnpack-1.3.4-windows-amd64.exe"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return shutil.which("fnpack")


def prepare_stage(stage):
    """准备符合官方 fnpack 布局的打包目录。"""
    os.makedirs(stage, exist_ok=True)
    # 1) 包图标：必须 64x64 与 256x256
    with open(os.path.join(stage, "ICON.PNG"), "wb") as f:
        f.write(make_png(64))
    with open(os.path.join(stage, "ICON_256.PNG"), "wb") as f:
        f.write(make_png(256))

    # 2) app/ 内容（fnpack 会打包 app/ 下的文件到 app.tgz）
    app_dst = os.path.join(stage, "app")
    for sub in ("bin", "server", "www", "ui", "ui/images"):
        os.makedirs(os.path.join(app_dst, sub), exist_ok=True)
    # 复制应用源码（排除运行时数据与日志）
    for fn in sorted(os.listdir(os.path.join(ROOT, "app"))):
        src = os.path.join(ROOT, "app", fn)
        dst = os.path.join(app_dst, fn)
        if os.path.isdir(src):
            if fn == "__pycache__":
                continue
            shutil.copytree(src, dst, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.log"))
        elif not fn.endswith((".pyc", ".log")):
            shutil.copyfile(src, dst)
    # 入口配置与图标
    shutil.copyfile(os.path.join(FPK_SRC, "app", "ui", "config"),
                    os.path.join(app_dst, "ui", "config"))
    shutil.copyfile(os.path.join(stage, "ICON.PNG"),
                    os.path.join(app_dst, "ui", "images", "icon_64.png"))
    shutil.copyfile(os.path.join(stage, "ICON_256.PNG"),
                    os.path.join(app_dst, "ui", "images", "icon_256.png"))

    # 3) cmd/：9 个生命周期脚本齐全
    cmd_dst = os.path.join(stage, "cmd")
    os.makedirs(cmd_dst, exist_ok=True)
    required = ["main", "install_init", "install_callback", "upgrade_init",
                "upgrade_callback", "uninstall_init", "uninstall_callback",
                "config_init", "config_callback"]
    for name in required:
        src = os.path.join(FPK_SRC, "cmd", name)
        if os.path.isfile(src):
            shutil.copyfile(src, os.path.join(cmd_dst, name))
        else:
            with open(os.path.join(cmd_dst, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(LIFECYCLE_STUB)
        os.chmod(os.path.join(cmd_dst, name), 0o755)

    # 4) config/ 与 wizard/
    for sub in ("config", "wizard"):
        src = os.path.join(FPK_SRC, sub)
        dst = os.path.join(stage, sub)
        os.makedirs(dst, exist_ok=True)
        if os.path.isdir(src):
            for fn in os.listdir(src):
                full = os.path.join(src, fn)
                if os.path.isfile(full):
                    shutil.copyfile(full, os.path.join(dst, fn))

    # 5) manifest（checksum 由 fnpack 或 fallback 生成）
    manifest = open(os.path.join(FPK_SRC, "manifest"), encoding="utf-8").read()
    lines = [l for l in manifest.splitlines() if not l.startswith("checksum=")]
    with open(os.path.join(stage, "manifest"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def build_with_fnpack(stage, fnpack):
    print("使用官方 fnpack 打包:", fnpack)
    res = subprocess.run([fnpack, "build", "-d", stage, "--nosign"],
                         cwd=os.path.dirname(stage), capture_output=True, text=True)
    print(res.stdout.strip())
    if res.returncode != 0:
        print(res.stderr.strip(), file=sys.stderr)
        return False
    produced = os.path.join(os.path.dirname(stage), "prestigecoverdl.fpk")
    if not os.path.isfile(produced):
        print("未找到 fnpack 输出:", produced, file=sys.stderr)
        return False
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    shutil.copyfile(produced, OUT)
    return True


def build_fallback(stage):
    """无 fnpack 时的纯标准库等价实现。"""
    print("未找到 fnpack，使用纯标准库打包")
    app_tgz = os.path.join(stage, "app.tgz")
    with tarfile.open(app_tgz, "w:gz", compresslevel=9) as tf:
        add_tree(tf, os.path.join(stage, "app"), "")
    md5 = hashlib.md5(open(app_tgz, "rb").read()).hexdigest()
    manifest = open(os.path.join(stage, "manifest"), encoding="utf-8").read().rstrip()
    with open(os.path.join(stage, "manifest"), "w", encoding="utf-8", newline="\n") as f:
        f.write(manifest + "\nchecksum=" + md5 + "\n")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with tarfile.open(OUT, "w:gz", compresslevel=9) as tf:
        # 显式写入目录项，保证 wizard/ 等空目录存在
        for sub in ("cmd", "config", "wizard"):
            tf.add(os.path.join(stage, sub), sub, recursive=False)
        for fn in ("manifest", "app.tgz", "ICON.PNG", "ICON_256.PNG"):
            tf.add(os.path.join(stage, fn), fn)
        add_tree(tf, os.path.join(stage, "cmd"), "cmd")
        add_tree(tf, os.path.join(stage, "config"), "config")
    return True


def verify(out):
    with tarfile.open(out, "r:gz") as tf:
        names = set(tf.getnames())
        required = {"manifest", "app.tgz", "cmd/main", "cmd/install_init",
                    "config/privilege", "config/resource", "wizard",
                    "ICON.PNG", "ICON_256.PNG"}
        missing = required - names
        if missing:
            raise RuntimeError("FPK 缺少必需项: " + ", ".join(sorted(missing)))
        mf = tf.extractfile("manifest").read().decode("utf-8")
        ck = [l.split("=", 1)[1].strip() for l in mf.splitlines()
              if "=" in l and l.split("=", 1)[0].strip() == "checksum"][0]
        app = tf.extractfile("app.tgz").read()
        assert ck == hashlib.md5(app).hexdigest(), "checksum 不匹配"
        icons = {}
        for icon in ("ICON.PNG", "ICON_256.PNG"):
            d = tf.extractfile(icon).read()
            icons[icon] = struct.unpack(">II", d[16:24])
        assert icons["ICON.PNG"] == (64, 64), "ICON.PNG 必须为 64x64"
        assert icons["ICON_256.PNG"] == (256, 256), "ICON_256.PNG 必须为 256x256"
    print("校验通过:", out, os.path.getsize(out), "bytes")
    print("图标尺寸:", icons, "app.tgz md5:", ck)


def main():
    tmp = tempfile.mkdtemp(prefix="fpk_stage_")
    try:
        stage = os.path.join(tmp, "prestigecoverdl")
        prepare_stage(stage)
        fnpack = find_fnpack()
        ok = build_with_fnpack(stage, fnpack) if fnpack else build_fallback(stage)
        if not ok:
            build_fallback(stage)
        verify(OUT)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
