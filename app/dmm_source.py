#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DMM 大厂封面数据源（移植自 DmmCoverWinUI v2.1 / DmmCore.cs）。

两种封面来源：
  1) DMM 官方 awsimgsrc CDN：pl.jpg 横版（2K 2184×1468 或 800×536 标清）
     ps.jpg 竖版（1032×1468，老番号仅 147×200 缩略图）
  2) tenhow.net 镜像兜底竖版：https://www.tenhow.net/images/{ASIN}.jpg（约 1056×1500）

内置 dmm_map.json.gz 提供 40,783 条「番号 → ASIN / DMM cid」映射。
本模块只依赖 Python 标准库，网络请求由 downloader.py 通过 fetch_bytes 回调注入。
"""
import gzip
import json
import os
import re

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DMM_MAP_BUILTIN = os.path.join(APP_DIR, "dmm_map.json.gz")
AWS_BASE = "https://awsimgsrc.dmm.co.jp/pics_dig/digital/video"
TENHOW_BASE = "https://www.tenhow.net/images"
DMM_REFERER = "https://www.dmm.co.jp/"
TENHOW_REFERER = "https://www.tenhow.net/"
HD_MIN_WIDTH = 1200

CODE_RX = re.compile(r"^([A-Za-z]+)-?(\d+)$")
TAIL_DIGITS_RX = re.compile(r"^(.*?)(\d+)$")
CID_RX = re.compile(r"^[a-z0-9_]+$")

# 番号系列 → DMM content id 常用前缀（取自 mdcx dmm_direct 静态前缀表，2026-12 实测）
SERIES_PREFIX = {
    "abf": "436", "avop": "49", "ayb": "13", "bdsr": "h_1454", "bkd": "17",
    "bokd": "h_995", "cre": "77", "dandy": "1", "dism": "1", "dldss": "1",
    "dok": "41", "dvdes": "1", "fcdss": "1", "fone": "h_491", "fsdss": "1",
    "fset": "1", "gg": "13", "ggg": "h_113", "gs": "1", "gvg": "13",
    "gvh": "13", "hodv": "5642", "hunt": "1", "husr": "h_1454", "hzgd": "h_1100",
    "kmhrs": "1", "ksvr": "h_1374", "madm": "49", "mbd": "433", "milk": "h_1240",
    "mmgh": "1", "momj": "18", "mxgs": "h_068", "nact": "h_237", "ntrd": "18",
    "onez": "118", "ovg": "13", "ppd": "143", "rct": "1", "rctd": "1",
    "sdab": "1", "sdam": "1", "sdde": "1", "sdfk": "1", "sdjs": "1",
    "sdmf": "1", "sdmm": "1", "sdms": "1", "sdmt": "1", "sdmu": "1",
    "sdnm": "1", "skmj": "h_1324", "sma": "42", "ssnd": "h_205", "star": "1",
    "stars": "1", "start": "1", "svdvd": "1", "sw": "1", "t28": "55",
    "umd": "143", "vandr": "1", "vrtm": "h_910", "wanz": "3", "ymd": "h_189",
    "zmen": "h_1371",
}

EXTRA_PREFIXES = {
    "sw": ["h_113"], "bdsr": ["57"], "husr": ["57"],
    "sma": ["83"], "gigl": ["h_860"],
}

COMMON_PREFIXES = ("", "1", "13", "49", "436", "118", "55", "57", "83", "5642")


def parse_code(raw):
    """返回 (规范番号, 厂牌, 数字, 索引键) 或 None。"""
    if not raw:
        return None
    s = str(raw).strip().upper().replace("_", "-")
    m = CODE_RX.match(s)
    if not m:
        return None
    brand, num = m.group(1), m.group(2)
    return (brand + "-" + num, brand, num, key_of(brand, num))


def key_of(brand, num):
    t = str(num).lstrip("0") or "0"
    return brand.upper() + t


def load_map(path=DMM_MAP_BUILTIN):
    """加载内置映射，返回 {索引键: (code, asin, cid)}。"""
    if not os.path.isfile(path):
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    raw = data.get("items", {})
    out = {}
    for key, val in raw.items():
        if not isinstance(val, list) or len(val) < 2:
            continue
        asin, cid = val[0], val[1]
        code = key
        if len(key) >= 2 and key[0].isalpha() and "-" not in key:
            m = CODE_RX.match(key)
            if m:
                code = m.group(1) + "-" + m.group(2)
                key = key_of(m.group(1), m.group(2))
        out[key] = (code, asin, cid)
    return out


def build_items(dmm_map):
    """把映射转为下载器通用目录条目（maker 统一为 dmm，brand 保留原厂牌前缀）。"""
    items = []
    for key, (code, asin, cid) in dmm_map.items():
        parsed = parse_code(code)
        if not parsed:
            continue
        norm, brand, num, _ = parsed
        items.append({
            "id": "dmm/" + norm,
            "maker": "dmm",
            "brand": brand,
            "label": brand,
            "num": num,
            "code": norm,
            "source": "dmm",
            "asin": asin,
            "cid": cid,
            "urls": {},
        })
    items.sort(key=lambda it: it["id"])
    return items


def build_candidates(brand, num, tenhow_cid=None):
    """按命中概率生成 DMM digital cid 候选（去重，复现 DmmCore.cs 规则）。"""
    result, seen = [], set()

    def add(v):
        if not v:
            return
        v = str(v).strip().lower()
        if CID_RX.match(v) and v not in seen:
            seen.add(v)
            result.append(v)

    if tenhow_cid:
        m = TAIL_DIGITS_RX.match(str(tenhow_cid).strip().lower())
        if m and len(m.group(2)) < 5:
            add(m.group(1) + m.group(2).zfill(5))
        add(tenhow_cid)

    series = brand.lower()
    digits = str(num).lstrip("0") or "0"
    base_cid = series + digits.zfill(5)
    if series in SERIES_PREFIX and SERIES_PREFIX[series]:
        add(SERIES_PREFIX[series] + base_cid)
    for p in EXTRA_PREFIXES.get(series, ()):
        add(p + base_cid)
    for p in COMMON_PREFIXES:
        add(p + base_cid)
    add(series + digits)
    return result


def jpeg_size(b):
    """从 JPEG SOF 段读取 (宽, 高)，非 JPEG 返回 None。"""
    if not b or len(b) < 4 or b[0] != 0xFF or b[1] != 0xD8:
        return None
    i = 2
    while i + 9 < len(b):
        if b[i] != 0xFF:
            i += 1
            continue
        m = b[i + 1]
        i += 2
        if m == 0xFF:
            i -= 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            continue
        if m == 0xD9 or m == 0xDA:
            break
        length = (b[i] << 8) | b[i + 1]
        if length < 2:
            return None
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            if i + 7 > len(b):
                return None
            h = (b[i + 3] << 8) | b[i + 4]
            w = (b[i + 5] << 8) | b[i + 6]
            return (w, h)
        i += length
    return None


def pl_url(cid):
    return "%s/%s/%spl.jpg" % (AWS_BASE, cid, cid)


def ps_url(cid):
    return "%s/%s/%sps.jpg" % (AWS_BASE, cid, cid)


def tenhow_url(asin):
    return "%s/%s.jpg" % (TENHOW_BASE, asin)


def referer_for(url):
    """按目标站点动态返回 Referer，避免防盗链拦截。"""
    if "tenhow.net" in url:
        return TENHOW_REFERER
    if "dmm.co.jp" in url:
        return DMM_REFERER
    return ""


def fetch_cover(item, mode, cfg, fetch_bytes, stop_check=None, sink=None):
    """按模式枚举 DMM 候选，返回 (ok, size, err, used_url, used_slot)。

    fetch_bytes(url, referer) -> (bytes, err)：由引擎提供限速/重试/代理/停止支持。
    sink 为可选 dict，命中时写入命中的字节与 URL，避免二次请求。
    """
    def stopped():
        return stop_check is not None and stop_check()

    def accept(b, url, slot):
        if sink is not None:
            sink["data"] = b
            sink["url"] = url
            sink["slot"] = slot
        return True, len(b), "", url, slot

    brand = item.get("brand") or item["code"].split("-")[0]
    num = item.get("num") or item["code"].split("-")[-1]
    cands = build_candidates(brand, num, item.get("cid"))
    strict = bool(cfg.get("strict_hd", False))
    allow_std = bool(cfg.get("allow_full_std", True))
    allow_vstd = bool(cfg.get("allow_vertical_std", True))

    if mode == "full":
        low = None
        for cid in cands:
            if stopped():
                return False, 0, "已停止", "", ""
            url = pl_url(cid)
            b, err = fetch_bytes(url, DMM_REFERER)
            if b is None:
                if err == "已停止":
                    return False, 0, "已停止", "", ""
                continue
            sz = jpeg_size(b)
            if sz is None:
                continue
            w, h = sz
            if w >= HD_MIN_WIDTH and w > h:
                return accept(b, url, "full_hd")
            if w >= 600 and w > h:
                low = (w, h, b, url)  # cid 命中但 DMM 仅提供标清，换候选也无用
                break
        if low:
            w, h, b, url = low
            if not strict and allow_std:
                return accept(b, url, "full_std")
            return False, 0, "无 2K 高清横版（仅 %d×%d）" % (w, h), "", ""
        return False, 0, "未找到 DMM 高清横版", "", ""

    # vertical：优先 DMM 官方 ps.jpg，再走 tenhow 高清竖版兜底
    official_only_thumb = False
    for cid in cands:
        if stopped():
            return False, 0, "已停止", "", ""
        url = ps_url(cid)
        b, err = fetch_bytes(url, DMM_REFERER)
        if b is None:
            if err == "已停止":
                return False, 0, "已停止", "", ""
            continue
        sz = jpeg_size(b)
        if sz is None:
            continue
        w, h = sz
        if w >= 600 and h > w:
            return accept(b, url, "vertical_hd")
        if w > 0:
            official_only_thumb = True  # 仅 147×200 缩略图，换候选无用
            break

    asin = item.get("asin")
    if not allow_vstd or strict:
        reason = "DMM 官方仅提供缩略图" if official_only_thumb else "未找到 DMM 竖版"
        return False, 0, reason + "（未启用 tenhow 兜底）", "", ""
    if not asin:
        reason = "DMM 官方仅提供缩略图，且 tenhow 未收录" if official_only_thumb else "tenhow 未收录此番号"
        return False, 0, reason, "", ""
    if stopped():
        return False, 0, "已停止", "", ""
    url = tenhow_url(asin)
    b, err = fetch_bytes(url, TENHOW_REFERER)
    if b is None:
        return False, 0, "tenhow " + (err or "下载失败"), "", ""
    sz = jpeg_size(b)
    if len(b) < 20000 or sz is None or sz[0] < 600 or sz[1] <= sz[0]:
        return False, 0, "tenhow 图片无效", "", ""
    return accept(b, url, "vertical_std")


def sniff(item, cfg, probe_bytes, stop_check=None):
    """resniff 用：按候选探测有效封面 URL，返回 {slot: url}。"""
    def stopped():
        return stop_check is not None and stop_check()

    brand = item.get("brand") or item["code"].split("-")[0]
    num = item.get("num") or item["code"].split("-")[-1]
    cands = build_candidates(brand, num, item.get("cid"))
    found = {}
    for mode, url_fn, slot, min_w, landscape in (
        ("full", pl_url, "full_hd", HD_MIN_WIDTH, True),
        ("vertical", ps_url, "vertical_hd", 600, False),
    ):
        for cid in cands:
            if stopped():
                return found
            url = url_fn(cid)
            b, _ = probe_bytes(url, DMM_REFERER)
            if b is None:
                continue
            sz = jpeg_size(b)
            if sz and sz[0] >= min_w and ((sz[0] > sz[1]) == landscape):
                found[slot] = url
                break
        if slot == "full_hd" and slot not in found:
            for cid in cands:
                if stopped():
                    return found
                url = pl_url(cid)
                b, _ = probe_bytes(url, DMM_REFERER)
                if b is None:
                    continue
                sz = jpeg_size(b)
                if sz and sz[0] >= 600 and sz[0] > sz[1]:
                    found["full_std"] = url
                    break
    if "vertical_hd" not in found and item.get("asin") and cfg.get("allow_vertical_std", True):
        if not stopped():
            url = tenhow_url(item["asin"])
            b, _ = probe_bytes(url, TENHOW_REFERER)
            if b and len(b) >= 20000:
                sz = jpeg_size(b)
                if sz and sz[0] >= 600 and sz[1] > sz[0]:
                    found["vertical_std"] = url
    return found
