#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把已嗅探的三份清单打包成下载器内置地址库 catalog.json.gz。

用法: python build_catalog.py [工作区根目录]
"""
import collections
import gzip
import json
import os
import re
import sys
import time

GOODS = re.compile(
    r"^https://www\.prestige-av\.com/api/media/goods/([a-z0-9]+)/([a-z0-9]+)/([0-9]+)/([a-z0-9_]+)_([a-z0-9-]+)\.jpg$"
)
HASH = re.compile(
    r"^https://www\.prestige-av\.com/api/media/([0-9a-f]/[0-9a-f]/[0-9a-f-]+\.jpg)$"
)
PREFIX_MAP = {
    "pb": "full_hd",       # 2535x3762 整幅高清
    "pb_e": "full_std",    # 539x800   整幅标准
    "pf": "vertical_hd",   # 2535x1783 竖幅高清
    "pf_p": "vertical_std",# 258x182   竖幅缩略(备用)
}


def build(root):
    out_dir = os.path.join(root, "prestige-downloader", "app")
    files = [
        ("cover_urls.txt", "prestige"),
        ("cover_urls_other.txt", "other"),
        ("cover_urls_hash.txt", "hash"),
    ]
    groups = {}
    hash_items = {}

    for fn, _ in files:
        path = os.path.join(root, fn)
        if not os.path.exists(path):
            print("缺文件，跳过:", path)
            continue
        for line in open(path, encoding="utf-8"):
            u = line.strip()
            if not u:
                continue
            m = GOODS.match(u)
            if m:
                maker, label, num, pfx, code = m.groups()
                key = (maker, label, num)
                g = groups.setdefault(key, {"maker": maker, "label": label, "num": num,
                                            "code": "%s-%s" % (label.upper(), num), "urls": {}})
                slot = PREFIX_MAP.get(pfx)
                if slot:
                    g["urls"][slot] = u
                continue
            m = HASH.match(u)
            if m:
                rel = m.group(1)
                name = rel.split("/")[-1]
                hash_items[rel] = {
                    "maker": "hash",
                    "label": "hash",
                    "num": name.split("-")[0],
                    "code": name.replace(".jpg", ""),
                    "urls": {"single": u},
                }

    items = []
    for key in sorted(groups):
        g = groups[key]
        g["id"] = "%s/%s" % (g["maker"], g["code"])
        items.append(g)
    for rel in sorted(hash_items):
        g = hash_items[rel]
        g["id"] = "hash/%s" % g["code"]
        items.append(g)

    makers = sorted(set(g["maker"] for g in items))
    data = {
        "version": "1.0.0",
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "api/sku/sitemap + HEAD verified",
        "makers": makers,
        "items": items,
    }
    out = os.path.join(out_dir, "catalog.json.gz")
    with gzip.open(out, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("条目数: %d (goods %d + hash %d), 厂牌 %d" % (len(items), len(groups), len(hash_items), len(makers)))
    print("厂牌:", ", ".join(makers))
    print("输出:", out, os.path.getsize(out), "bytes")
    c = collections.Counter()
    for g in items:
        for s in g["urls"]:
            c[s] += 1
    print("槽位分布:", dict(c))


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else os.getcwd())
