#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建飞牛 fnOS 应用包 (.fpk)。

.fpk 为 gzip 压缩 tar，外层含 manifest、app.tgz、cmd/、config/、图标；
manifest.checksum 为 app.tgz 字节内容的 MD5。
依赖：仅 Python 标准库。
"""
import hashlib
import io
import os
import shutil
import struct
import tarfile
import tempfile
import zlib

ROOT = os.path.dirname(os.path.abspath(__file__))
FPK_SRC = os.path.join(ROOT, "fpk")
OUT = os.path.join(ROOT, "dist", "prestigecoverdl-1.0.0.fpk")

FONT = {
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
}


def make_png(path, size):
    """生成圆角蓝紫渐变 + 白色 CD 字样的 PNG 图标（纯标准库）。"""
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
            # 圆角裁切
            dx = max(radius - x, 0, x - (size - 1 - radius))
            dy = max(radius - y, 0, y - (size - 1 - radius))
            if dx * dx + dy * dy > radius * radius:
                row.extend((0, 0, 0, 0))
                continue
            t = (x + y) / (2.0 * size)
            r = int(37 + (124 - 37) * t)
            g = int(99 + (58 - 99) * t)
            b = int(235 + (237 - 235) * t)
            # 字母点阵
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

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def add_tree(tf, src, arcname):
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in sorted(files):
            if fn.endswith(".pyc") or fn.endswith(".log") or fn == ".DS_Store":
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, src).replace("\\", "/")
            tf.add(full, arcname + "/" + rel if arcname else rel)


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="fpk_build_")
    try:
        # 1) 生成图标
        make_png(os.path.join(tmp, "ICON.PNG"), 512)
        make_png(os.path.join(tmp, "ICON_256.PNG"), 256)
        os.makedirs(os.path.join(tmp, "app", "ui", "images"), exist_ok=True)
        shutil.copyfile(os.path.join(tmp, "ICON_256.PNG"),
                        os.path.join(tmp, "app", "ui", "images", "icon_256.png"))
        make_png(os.path.join(tmp, "app", "ui", "images", "icon_64.png"), 64)

        # 2) 打包 app.tgz（应用源码 + ui 入口 + 入口图标）
        app_tgz = os.path.join(tmp, "app.tgz")
        with tarfile.open(app_tgz, "w:gz", compresslevel=9) as tf:
            add_tree(tf, os.path.join(ROOT, "app"), "")
            add_tree(tf, os.path.join(FPK_SRC, "app"), "")
            add_tree(tf, os.path.join(tmp, "app"), "")

        # 3) manifest + checksum
        manifest = open(os.path.join(FPK_SRC, "manifest"), encoding="utf-8").read()
        md5 = hashlib.md5(open(app_tgz, "rb").read()).hexdigest()
        lines = [l for l in manifest.splitlines() if not l.startswith("checksum=")]
        lines.append("checksum=" + md5)
        with open(os.path.join(tmp, "manifest"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")

        for sub in ("cmd", "config", "wizard"):
            s = os.path.join(FPK_SRC, sub)
            if os.path.isdir(s):
                shutil.copytree(s, os.path.join(tmp, sub))
        for fn in ("ICON.PNG", "ICON_256.PNG"):
            os.chmod(os.path.join(tmp, fn), 0o644)
        for root, _, files in os.walk(os.path.join(tmp, "cmd")):
            for fn in files:
                os.chmod(os.path.join(root, fn), 0o755)

        # 4) 外层 .fpk（不含临时 app/ 解压目录）
        shutil.rmtree(os.path.join(tmp, "app"), ignore_errors=True)
        with tarfile.open(OUT, "w:gz", compresslevel=9) as tf:
            add_tree(tf, tmp, "")
        sha = hashlib.sha256(open(OUT, "rb").read()).hexdigest()
        print("构建完成:", OUT, os.path.getsize(OUT), "bytes")
        print("app.tgz md5:", md5)
        print("fpk sha256:", sha)
        with tarfile.open(OUT, "r:gz") as tf:
            print("包内文件:", ", ".join(tf.getnames()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
