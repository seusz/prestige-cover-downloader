#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""专用封面下载器核心引擎（纯 Python 标准库，无第三方依赖）。

功能：
  - 内置已嗅探地址库 catalog.json.gz，支持用户嗅探结果覆盖
  - 按厂牌 / 画幅（整幅、竖幅）筛选
  - 优先高清，高清缺失自动降级标准图
  - 自定义 HTTP/HTTPS/SOCKS5 代理
  - SQLite 记录已下载状态，已下载图片不重复下载
  - 地址失效后按番号重新嗅探候选并更新地址库
"""
import collections
import gzip
import hashlib
import http.client
import json
import os
import queue
import re
import socket
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import (
    FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait)

BASE = "https://www.prestige-av.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
APP_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_BUILTIN = os.path.join(APP_DIR, "catalog.json.gz")

import dmm_source

DEFAULT_CONFIG = {
    "proxy": "http://127.0.0.1:7890",
    "workers": 6,
    "rate": 8.0,
    "timeout": 20,
    "retries": 2,
    "makers": [],              # 空 = 全部厂牌
    "modes": ["full", "vertical"],  # full / vertical
    "enable_dmm": True,        # 启用 DMM 大厂数据源（内置 40783 条番号映射）
    "allow_full_std": True,    # 整幅高清缺失 -> 标准图
    "allow_vertical_std": True, # 竖幅高清缺失 -> pf_p / tenhow 兜底
    "strict_hd": False,        #  True 时不做任何降级
    "download_dir": "downloads",
    "exclude_downloaded": True,
}

# 重新嗅探候选规则
SNIFF_ROOTS = ("/api/media/goods", "/images/corner/goods")
SNIFF_PREFIX = ("pb", "pf", "pb_e", "pf_p", "pb_e_i", "pf_p_i", "cap_e_i")


class RateLimiter:
    def __init__(self, rate):
        self.interval = 1.0 / rate if rate > 0 else 0
        self.lock = threading.Lock()
        self.next_time = 0.0

    def wait(self, stop_event=None):
        if self.interval <= 0:
            return
        with self.lock:
            now = time.time()
            if now < self.next_time:
                wait_for = self.next_time - now
                self.next_time = self.next_time + self.interval
            else:
                wait_for = 0.0
                self.next_time = now + self.interval
        if wait_for > 0:
            end = time.time() + wait_for
            while True:
                if stop_event is not None and stop_event.is_set():
                    return
                rem = end - time.time()
                if rem <= 0:
                    return
                if stop_event is not None:
                    stop_event.wait(min(rem, 0.5))
                else:
                    time.sleep(min(rem, 0.5))


# ---------- SOCKS5 支持（标准库实现，避免额外依赖） ----------
class _Socks5Connection(http.client.HTTPConnection):
    def __init__(self, host, port=None, timeout=None, proxy=None, context=None):
        super().__init__(host, port, timeout=timeout, context=context)
        self._proxy = proxy

    def connect(self):
        ph, pp, user, pwd = self._proxy
        s = socket.create_connection((ph, pp), timeout=self.timeout)
        try:
            auth = 0x02 if user else 0x00
            s.sendall(bytes([0x05, 1, auth]))
            hdr = s.recv(2)
            if len(hdr) < 2 or hdr[0] != 0x05:
                raise OSError("SOCKS5 握手失败")
            if hdr[1] == 0x02 and user:
                u = user.encode(); p = pwd.encode()
                s.sendall(bytes([0x01, len(u)]) + u + bytes([len(p)]) + p)
                rep = s.recv(2)
                if len(rep) < 2 or rep[1] != 0x00:
                    raise OSError("SOCKS5 认证失败")
            elif hdr[1] != 0x00:
                raise OSError("SOCKS5 不支持的认证方式: %d" % hdr[1])
            host_b = self.host.encode("idna")
            req = bytes([0x05, 0x01, 0x00, 0x03, len(host_b)]) + host_b + self.port.to_bytes(2, "big")
            s.sendall(req)
            resp = s.recv(4)
            if len(resp) < 4 or resp[1] != 0x00:
                raise OSError("SOCKS5 CONNECT 失败: %s" % (resp[1] if len(resp) > 1 else "?"))
            atyp = resp[3]
            if atyp == 0x01:
                s.recv(4)
            elif atyp == 0x04:
                s.recv(16)
            elif atyp == 0x03:
                n = s.recv(1)[0]
                s.recv(n)
            else:
                raise OSError("SOCKS5 未知地址类型")
            s.recv(2)
            if isinstance(self, http.client.HTTPSConnection):
                ctx = self._context or ssl.create_default_context()
                self.sock = ctx.wrap_socket(s, server_hostname=self.host)
            else:
                self.sock = s
        except Exception:
            s.close()
            raise


class _Socks5HTTPSConnection(_Socks5Connection, http.client.HTTPSConnection):
    pass


class _Socks5Handler(urllib.request.AbstractHTTPHandler):
    handler_order = 500

    def __init__(self, proxy, context=None):
        self._proxy = proxy
        self._context = context

    def _do(self, req, https):
        cls = _Socks5HTTPSConnection if https else _Socks5Connection
        return self.do_open(
            lambda host, timeout: cls(host, timeout=timeout, proxy=self._proxy, context=self._context), req)

    def http_open(self, req):
        return self._do(req, False)

    def https_open(self, req):
        return self._do(req, True)


def make_opener(proxy, timeout=20):
    """构建 urllib opener；显式禁用系统代理避免 Windows 死代理干扰。"""
    if not proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    p = proxy.strip()
    if p.lower().startswith("socks5://") or p.lower().startswith("socks5h://"):
        parsed = urllib.parse.urlparse(p)
        user = urllib.parse.unquote(parsed.username) if parsed.username else ""
        pwd = urllib.parse.unquote(parsed.password) if parsed.password else ""
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _Socks5Handler((parsed.hostname, parsed.port or 1080, user, pwd),
                           ssl.create_default_context()))
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": p, "https": p}))


def is_image_bytes(head):
    return head[:2] == b"\xff\xd8" or head[:8] == b"\x89PNG\r\n\x1a\n" or head[:4] == b"RIFF"


def referer_for(url):
    """按目标站点动态选择 Referer；未知站点仍用蚊香社主页。"""
    return dmm_source.referer_for(url) or BASE + "/"


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]", "_", s)


class Downloader:
    def __init__(self, data_dir="data", config=None):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.config_path = os.path.join(self.data_dir, "config.json")
        self.db_path = os.path.join(self.data_dir, "state.db")
        self.override_path = os.path.join(self.data_dir, "catalog_override.json.gz")
        self.cfg = dict(DEFAULT_CONFIG)
        if config:
            self.cfg.update(config)          # 环境变量仅作首次启动默认值
        if os.path.exists(self.config_path):
            try:
                self.cfg.update(json.load(open(self.config_path, encoding="utf-8")))
            except Exception:
                pass                         # 用户网页保存的配置始终优先
        self._resolve_download_dir()

        self.catalog = self._load_catalog()
        self.index = {it["id"]: it for it in self.catalog["items"]}
        self._init_db()
        self._sync_filesystem()
        self._lock = threading.Lock()
        self.log_q = queue.Queue(maxsize=500)
        self.running = False
        self.stop_event = threading.Event()
        self.stats_live = {"total": 0, "done": 0, "failed": 0, "skipped": 0,
                           "started_at": 0, "current": "", "phase": "idle"}
        self._worker_thread = None

    def _resolve_download_dir(self):
        d = self.cfg["download_dir"]
        if not os.path.isabs(d):
            d = os.path.join(self.data_dir, "..", d)
        target = os.path.abspath(d)
        try:
            os.makedirs(target, exist_ok=True)
            self.cfg["_download_dir_abs"] = target
        except OSError as e:
            fallback = os.path.abspath(os.path.join(self.data_dir, "..", "downloads"))
            os.makedirs(fallback, exist_ok=True)
            self.cfg["_download_dir_abs"] = fallback
            self.cfg["download_dir"] = fallback
            if hasattr(self, "log_q"):
                self.log("下载目录不可写 %s (%s)，已回退到 %s" % (target, e, fallback))

    def list_dir(self, path=""):
        """列出目录的直接子目录，供 Web 目录选择器使用。"""
        if not path:
            path = os.path.abspath(os.path.join(self.data_dir, ".."))
        path = os.path.abspath(path)
        blocked = ("/proc", "/sys", "/dev")
        if any(path == b or path.startswith(b + "/") for b in blocked):
            return {"ok": False, "error": "系统目录不允许浏览"}
        if not os.path.isdir(path):
            return {"ok": False, "error": "目录不存在或不可访问: %s" % path}
        dirs = []
        try:
            for name in sorted(os.listdir(path)):
                if name.startswith("."):
                    continue
                full = os.path.join(path, name)
                if os.path.isdir(full) and not os.path.islink(full):
                    dirs.append({"name": name, "path": full})
        except OSError as e:
            return {"ok": False, "error": str(e)}
        parent = os.path.dirname(path)
        return {"ok": True, "path": path,
                "parent": parent if parent != path else "", "dirs": dirs}

    def _load_catalog(self):
        with gzip.open(CATALOG_BUILTIN, "rt", encoding="utf-8") as f:
            data = json.load(f)
        if self.cfg.get("enable_dmm", True):
            dmm_map = dmm_source.load_map()
            if dmm_map:
                data["items"].extend(dmm_source.build_items(dmm_map))
                data["makers"] = sorted(set(it["maker"] for it in data["items"]))
        if os.path.exists(self.override_path):
            try:
                with gzip.open(self.override_path, "rt", encoding="utf-8") as f:
                    ov = json.load(f)
                by_id = {it["id"]: it for it in data["items"]}
                for item in ov.get("items", []):
                    if item["id"] in by_id:
                        by_id[item["id"]]["urls"].update(item.get("urls", {}))
                    else:
                        by_id[item["id"]] = item
                data["items"] = list(by_id.values())
                data["makers"] = sorted(set(it["maker"] for it in data["items"]))
            except Exception as e:
                self.log("读取覆盖地址库失败: %s" % e)
        return data

    def _save_override(self, items):
        """把重嗅探结果增量写入覆盖库。"""
        merged = {}
        if os.path.exists(self.override_path):
            try:
                with gzip.open(self.override_path, "rt", encoding="utf-8") as f:
                    for it in json.load(f).get("items", []):
                        merged[it["id"]] = it
            except Exception:
                pass
        for it in items:
            if it["id"] in merged:
                merged[it["id"]]["urls"].update(it["urls"])
            else:
                merged[it["id"]] = it
        with gzip.open(self.override_path, "wt", encoding="utf-8", compresslevel=9) as f:
            json.dump({"version": "1.0.0", "items": list(merged.values())},
                      f, ensure_ascii=False, separators=(",", ":"))

    def _init_db(self):
        self.db = sqlite3.connect(self.db_path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS downloads (
            id TEXT NOT NULL, mode TEXT NOT NULL, maker TEXT, code TEXT,
            slot TEXT, url TEXT, path TEXT, size INTEGER, status TEXT,
            error TEXT, ts INTEGER, PRIMARY KEY(id, mode))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)""")
        self.db.commit()

    def _sync_filesystem(self):
        """以磁盘文件为准校准数据库，避免已下载文件被重复下载。"""
        base = self.cfg["_download_dir_abs"]
        found = {}
        for root, _, files in os.walk(base):
            for fn in files:
                if fn.lower().endswith(".jpg") and not fn.endswith(".part"):
                    p = os.path.join(root, fn)
                    rel = os.path.relpath(p, base).replace("\\", "/")
                    parts = rel.split("/")
                    fname = parts[-1]
                    maker = parts[-2] if len(parts) > 1 else "unknown"
                    m = re.match(r"^(.+)_(full|vertical)\.jpg$", fname, re.I)
                    if not m:
                        continue
                    code, mode = m.group(1), m.group(2).lower()
                    found[(maker + "/" + code, mode)] = (p, os.path.getsize(p))
        rows = self.db.execute("SELECT id, mode, path, size FROM downloads WHERE status='done'").fetchall()
        for rid, mode, path, size in rows:
            key = (rid, mode)
            if key in found and os.path.exists(path) and os.path.getsize(path) > 1000:
                found.pop(key, None)
        if found:
            now = int(time.time())
            for (rid, mode), (path, size) in found.items():
                maker, code = rid.split("/", 1)
                self.db.execute(
                    "INSERT OR REPLACE INTO downloads VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, mode, maker, code, "external", "", path, size, "done", "", now))
            self.db.commit()

    def log(self, msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        try:
            self.log_q.put_nowait(line)
        except queue.Full:
            try:
                self.log_q.get_nowait()
            except queue.Empty:
                pass
        print(line, flush=True)

    def get_logs(self, n=100):
        out = []
        while not self.log_q.empty():
            try:
                out.append(self.log_q.get_nowait())
            except queue.Empty:
                break
        if len(out) > n:
            out = out[-n:]
        return out

    def save_config(self, patch):
        if self.running and "download_dir" in patch:
            raise ValueError("下载进行中不能切换下载目录，请先停止任务")
        old_dir = self.cfg.get("_download_dir_abs")
        old_dmm = self.cfg.get("enable_dmm", True)
        allowed = [k for k in DEFAULT_CONFIG if not k.startswith("_")]
        for k, v in patch.items():
            if k in allowed:
                self.cfg[k] = v
        if self.cfg.get("enable_dmm", True) != old_dmm:
            self.catalog = self._load_catalog()
            self.index = {it["id"]: it for it in self.catalog["items"]}
        self._resolve_download_dir()
        changed = self.cfg["_download_dir_abs"] != old_dir
        if changed and hasattr(self, "db"):
            self._sync_filesystem()
            self.log("下载目录已切换为 %s" % self.cfg["_download_dir_abs"])
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump({k: self.cfg[k] for k in allowed}, f, ensure_ascii=False, indent=2)
        return self.public_config()

    def public_config(self):
        return {k: self.cfg[k] for k in DEFAULT_CONFIG if not k.startswith("_")}

    def counts(self):
        rows = self.db.execute(
            "SELECT status, COUNT(*) FROM downloads GROUP BY status").fetchall()
        c = dict(rows)
        done_files = sum(1 for r, _, fs in os.walk(self.cfg["_download_dir_abs"])
                         for f in fs if f.lower().endswith(".jpg"))
        return {
            "catalog_items": len(self.index),
            "makers": self.catalog["makers"],
            "record_done": c.get("done", 0),
            "record_failed": c.get("failed", 0),
            "files_on_disk": done_files,
            "download_dir": self.cfg["_download_dir_abs"],
        }

    # ---------- 选择候选地址 ----------
    def choose_url(self, item, mode):
        """返回 (url, slot)。优先高清，缺失时按配置降级标准图。"""
        urls = item.get("urls", {})
        strict = self.cfg.get("strict_hd", False)
        if item.get("source") == "dmm":
            # DMM 条目运行时候选枚举：若已有重嗅探缓存则直接用缓存，否则标记 dynamic
            pair = [("full_hd", "full_std"), ("vertical_hd", "vertical_std")][0 if mode == "full" else 1]
            for s in pair:
                if s in urls:
                    return urls[s], s
            return "dynamic", "dmm_" + mode
        if "single" in urls and mode == "full":
            return urls["single"], "single"
        if mode == "full":
            if "full_hd" in urls:
                return urls["full_hd"], "full_hd"
            if not strict and self.cfg.get("allow_full_std", True) and "full_std" in urls:
                return urls["full_std"], "full_std"
            return None, None
        else:
            if "vertical_hd" in urls:
                return urls["vertical_hd"], "vertical_hd"
            if not strict and self.cfg.get("allow_vertical_std", True) and "vertical_std" in urls:
                return urls["vertical_std"], "vertical_std"
            return None, None

    def select_tasks(self, makers=None, modes=None, include_done=False, ids=None):
        makers = makers if makers is not None else self.cfg["makers"]
        modes = modes if modes is not None else self.cfg["modes"]
        maker_set = set(makers) if makers else None
        mode_set = set(modes) if modes else {"full", "vertical"}
        id_set = set(ids) if ids else None
        done = set(self.db.execute(
            "SELECT id, mode FROM downloads WHERE status='done'").fetchall())
        tasks = []
        for item in self.catalog["items"]:
            if item.get("source") == "dmm" and not self.cfg.get("enable_dmm", True):
                continue
            if maker_set and item["maker"] not in maker_set:
                continue
            if id_set and item["id"] not in id_set:
                continue
            for mode in ("full", "vertical"):
                if mode not in mode_set:
                    continue
                if not include_done and (item["id"], mode) in done:
                    continue
                url, slot = self.choose_url(item, mode)
                if url:
                    tasks.append((item, mode, url, slot))
        return tasks

    def preview(self, makers=None, modes=None):
        tasks = self.select_tasks(makers, modes)
        c = collections.Counter(t[3] for t in tasks)
        return {"pending": len(tasks), "by_slot": dict(c),
                "makers": sorted(set(t[0]["maker"] for t in tasks))}

    # ---------- 下载 ----------
    def _fetch(self, url, dest, timeout, retries, limiter, stop_event):
        """下载单个文件；返回 (ok, size, error)。"""
        for attempt in range(retries + 1):
            if stop_event.is_set():
                return False, 0, "已停止"
            limiter.wait(stop_event)
            if stop_event.is_set():
                return False, 0, "已停止"
            opener = make_opener(self.cfg["proxy"], timeout)
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept": "image/*,*/*;q=0.8", "Referer": referer_for(url),
            })
            tmp = dest + ".part"
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with opener.open(req, timeout=timeout) as r:
                    ct = (r.headers.get("Content-Type") or "").lower()
                    if r.status != 200:
                        return False, 0, "HTTP %d" % r.status
                    if ct and "text/html" in ct:
                        return False, 0, "返回 HTML（地域/防盗链）"
                    total = 0
                    head = b""
                    with open(tmp, "wb") as f:
                        while True:
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            if not head:
                                head = chunk[:16]
                            f.write(chunk)
                            total += len(chunk)
                    if total < 1000 or not is_image_bytes(head):
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                        return False, 0, "非有效图片(%d B, %s)" % (total, ct)
                    os.replace(tmp, dest)
                    return True, total, ""
            except urllib.error.HTTPError as e:
                err = "HTTP %d" % e.code
                if e.code in (403, 404, 410):
                    return False, 0, err + "（失效，可重嗅探）"
            except Exception as e:
                err = "%s: %s" % (type(e).__name__, str(e)[:80])
            finally:
                try:
                    opener.close()
                except Exception:
                    pass
            if attempt < retries and not stop_event.is_set():
                time.sleep(0.6 * (attempt + 1))
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False, 0, err

    def _fetch_bytes(self, url, referer, timeout, retries, limiter, stop_event, head_only=False):
        """拉取单张图片字节，供 DMM 多候选探测与下载复用；返回 (bytes, err)。"""
        last = "下载失败"
        for attempt in range(retries + 1):
            if stop_event.is_set():
                return None, "已停止"
            limiter.wait(stop_event)
            if stop_event.is_set():
                return None, "已停止"
            opener = make_opener(self.cfg["proxy"], timeout)
            headers = {"User-Agent": UA, "Accept": "image/*,*/*;q=0.8",
                       "Referer": referer or referer_for(url)}
            if head_only:
                headers["Range"] = "bytes=0-65535"
            try:
                with opener.open(urllib.request.Request(url, headers=headers),
                                 timeout=timeout) as r:
                    final = r.geturl() or ""
                    if "noimage" in final.lower():
                        return None, "占位图"
                    ct = (r.headers.get("Content-Type") or "").lower()
                    if r.status != 200 and r.status != 206:
                        return None, "HTTP %d" % r.status
                    if ct and "text/html" in ct:
                        return None, "返回 HTML（地域/防盗链）"
                    b = r.read(65536) if head_only else r.read()
                    if not is_image_bytes(b[:16]):
                        return None, "非有效图片"
                    return b, None
            except urllib.error.HTTPError as e:
                err = "HTTP %d" % e.code
                if e.code in (403, 404, 410):
                    return None, err
                last = err
            except Exception as e:
                last = "%s: %s" % (type(e).__name__, str(e)[:80])
            finally:
                try:
                    opener.close()
                except Exception:
                    pass
            if attempt < retries and not stop_event.is_set():
                time.sleep(0.6 * (attempt + 1))
        return None, last

    def _save_bytes(self, dest, data):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)

    def _fetch_task(self, item, mode, url, slot, dest, timeout, retries, limiter, stop_event):
        """统一任务入口；DMM 数据源走多候选动态解析，返回 (ok, size, err, used_url, used_slot)。"""
        if item.get("source") == "dmm" and url == "dynamic":
            fb = lambda u, ref: self._fetch_bytes(u, ref, timeout, retries, limiter, stop_event)
            sink = {}
            ok, size, err, used_url, used_slot = dmm_source.fetch_cover(
                item, mode, self.cfg, fb, stop_check=stop_event.is_set, sink=sink)
            if ok:
                try:
                    self._save_bytes(dest, sink["data"])
                except OSError as e:
                    return False, 0, "写入失败: %s" % e, used_url, used_slot
            return ok, size, err, used_url, used_slot
        ok, size, err = self._fetch(url, dest, timeout, retries, limiter, stop_event)
        return ok, size, err, url, slot

    def _record(self, item, mode, slot, url, path, size, ok, error=""):
        with self._lock:
            self.db.execute(
                "INSERT OR REPLACE INTO downloads VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (item["id"], mode, item["maker"], item["code"], slot, url, path, size,
                 "done" if ok else "failed", error, int(time.time())))
            self.db.commit()
            s = self.stats_live
            if ok:
                s["done"] += 1
            else:
                s["failed"] += 1

    def start_download(self, makers=None, modes=None, run_async=True, limit=0, ids=None):
        if self.running:
            return False, "已有下载任务在运行"
        tasks = self.select_tasks(makers, modes, ids=ids)
        if limit and limit > 0:
            tasks = tasks[:limit]
        if not tasks:
            return False, "没有待下载任务（可能已全部下载或筛选条件无匹配）"
        self.stop_event.clear()
        self.running = True
        self.stats_live = {"total": len(tasks), "done": 0, "failed": 0, "skipped": 0,
                           "started_at": time.time(), "current": "", "phase": "downloading"}
        self.log("开始下载 %d 项，厂牌=%s，画幅=%s，代理=%s" % (
            len(tasks), ",".join(makers or ["全部"]) if makers else "全部",
            ",".join(modes or ["full", "vertical"]), self.cfg["proxy"] or "直连"))
        if run_async:
            self._worker_thread = threading.Thread(target=self._run_download, args=(tasks,), daemon=True)
            self._worker_thread.start()
            return True, "任务已启动，共 %d 项" % len(tasks)
        self._run_download(tasks)
        return True, "完成"

    def stop(self):
        if not self.running and self.stats_live.get("phase") != "resniff":
            return False
        self.stop_event.set()
        self.log("收到停止指令，等待当前请求结束…")
        return True

    def _handle_future(self, fut, entry):
        """处理一个完成的下载 future；返回是否记入数据库。"""
        item, mode, slot, url, dest = entry
        ok, size, err, used_url, used_slot = fut.result()
        self.stats_live["current"] = "%s [%s]" % (item["id"], mode)
        if err == "已停止":
            self.stats_live["skipped"] += 1
            return False
        slot = used_slot or (slot.replace("dmm_", "") if slot.startswith("dmm_") else slot)
        if ok:
            self.log("OK  %s %s %s (%.1f MB)" % (item["id"], mode, slot, size / 1048576))
        else:
            self.log("FAIL %s %s %s -> %s" % (item["id"], mode, slot, err))
        self._record(item, mode, slot, used_url or url, dest, size, ok, err)
        return True

    def _run_download(self, tasks):
        limiter = RateLimiter(float(self.cfg["rate"]))
        workers = max(1, min(32, int(self.cfg["workers"])))
        timeout = float(self.cfg["timeout"])
        retries = int(self.cfg["retries"])
        base = self.cfg["_download_dir_abs"]
        try:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {}
                it = iter(tasks)
                # 滑动窗口派发：最多在途 workers*2 个请求，停止时不会大量排队
                while not self.stop_event.is_set():
                    while len(futs) < workers * 2:
                        try:
                            item, mode, url, slot = next(it)
                        except StopIteration:
                            break
                        dest = os.path.join(base, safe_name(item["maker"]),
                                            safe_name(item["code"]) + "_" + mode + ".jpg")
                        futs[ex.submit(self._fetch_task, item, mode, url, slot, dest,
                                       timeout, retries, limiter, self.stop_event)] = (
                                           item, mode, slot, url, dest)
                    if not futs:
                        break
                    done, _ = wait(list(futs.keys()), timeout=0.8,
                                   return_when=FIRST_COMPLETED)
                    for fut in done:
                        entry = futs.pop(fut)
                        self._handle_future(fut, entry)
                # 停止收尾：取消尚未开始的 future，等待已开始的请求结束
                for fut in list(futs.keys()):
                    fut.cancel()
                    entry = futs.pop(fut)
                    if fut.cancelled():
                        self.stats_live["skipped"] += 1
                        continue
                    self._handle_future(fut, entry)
        finally:
            self.running = False
            self.stats_live["phase"] = "idle"
            self.stats_live["current"] = ""
            s = self.stats_live
            stopped = s.get("skipped", 0)
            self.log("任务结束: 成功 %d, 失败 %d%s, 总计 %d" % (
                s["done"], s["failed"], ", 停止未下载 %d" % stopped if stopped else "",
                s["total"]))

    # ---------- 失效后重新嗅探 ----------
    def _head_ok(self, url, limiter, opener=None, stop_event=None):
        if stop_event is not None and stop_event.is_set():
            return False
        limiter.wait(stop_event)
        if stop_event is not None and stop_event.is_set():
            return False
        own = opener is None
        opener = opener or make_opener(self.cfg["proxy"], self.cfg["timeout"])
        try:
            req = urllib.request.Request(url, method="HEAD", headers={
                "User-Agent": UA, "Accept": "image/*,*/*;q=0.8", "Referer": referer_for(url)})
            with opener.open(req, timeout=float(self.cfg["timeout"])) as r:
                ct = (r.headers.get("Content-Type") or "").lower()
                cl = int(r.headers.get("Content-Length") or 0)
                return r.status == 200 and cl > 1000 and (
                    "image" in ct or ct == "application/octet-stream")
        except Exception:
            return False
        finally:
            if own:
                try:
                    opener.close()
                except Exception:
                    pass

    def sniff_candidates(self, maker, label, num, limiter=None, stop_event=None):
        """按番号生成全套候选并 HEAD 验证，返回 {slot: url}。"""
        limiter = limiter or RateLimiter(float(self.cfg["rate"]))
        candidate_slots = {}
        for root in SNIFF_ROOTS:
            for pfx in SNIFF_PREFIX:
                fn = "%s_%s-%s.jpg" % (pfx, label, num)
                u = "%s%s/%s/%s/%s/%s" % (BASE, root, maker, label, num, fn)
                slot = PREFIX_SLOT.get(pfx)
                if slot:
                    candidate_slots.setdefault(slot, []).append(u)
        for pfx in ("pb", "pf", "pb_e", "pf_p"):
            tkt_label = label[3:] if label.startswith("tkt") else "tkt" + label
            u = "%s/api/media/goods/%s/%s/%s/%s_%s-%s.jpg" % (
                BASE, maker, tkt_label, num, pfx, tkt_label, num)
            slot = PREFIX_SLOT.get(pfx)
            if slot and slot in candidate_slots:
                candidate_slots[slot].append(u)

        opener = make_opener(self.cfg["proxy"], self.cfg["timeout"])
        found = {}
        try:
            for slot, urls in candidate_slots.items():
                if stop_event and stop_event.is_set():
                    break
                for u in urls:
                    limiter.wait(stop_event)
                    if stop_event and stop_event.is_set():
                        break
                    req = urllib.request.Request(u, method="HEAD", headers={
                        "User-Agent": UA, "Accept": "image/*,*/*;q=0.8", "Referer": referer_for(u)})
                    try:
                        with opener.open(req, timeout=float(self.cfg["timeout"])) as r:
                            ct = (r.headers.get("Content-Type") or "").lower()
                            cl = int(r.headers.get("Content-Length") or 0)
                            if r.status == 200 and "image" in ct and cl > 1000:
                                found[slot] = u
                                break
                    except Exception:
                        continue
        finally:
            try:
                opener.close()
            except Exception:
                pass
        return found

    def resniff(self, item_ids=None, limit=0, retry_download=False):
        """对失效条目（或指定条目）重新嗅探并更新内置覆盖地址库。"""
        if self.running:
            return False, "下载中，请先停止再嗅探"
        if item_ids:
            targets = [self.index[i] for i in item_ids if i in self.index]
        else:
            failed_ids = sorted(set(r[0] for r in self.db.execute(
                "SELECT id FROM downloads WHERE status='failed'").fetchall()))
            if limit > 0:
                failed_ids = failed_ids[:limit]
            targets = [self.index[i] for i in failed_ids if i in self.index]
        if not targets:
            return False, "没有需要重新嗅探的条目"
        limiter = RateLimiter(float(self.cfg["rate"]))
        updated = []
        self.stop_event.clear()
        self.running = True
        self.stats_live["phase"] = "resniff"
        self.stats_live["total"] = len(targets)
        self.stats_live["done"] = 0
        self.stats_live["failed"] = 0
        self.stats_live["skipped"] = 0
        self.log("开始重新嗅探 %d 个番号…" % len(targets))
        stopped = False
        for i, item in enumerate(targets, 1):
            if self.stop_event.is_set():
                stopped = True
                self.stats_live["skipped"] += len(targets) - i + 1
                break
            if item["maker"] == "hash":
                u = item["urls"].get("single")
                if u and self._head_ok(u, limiter, stop_event=self.stop_event):
                    self.db.execute("DELETE FROM downloads WHERE id=? AND status='failed'", (item["id"],))
                    self.db.commit()
                    updated.append(item)
                    self.log("哈希媒体复核通过 %s" % item["id"])
                else:
                    self.log("哈希媒体仍失效 %s" % item["id"])
                self.stats_live["done"] = i
                self.stats_live["current"] = item["id"]
                continue
            if item.get("source") == "dmm":
                probe = lambda u, ref: self._fetch_bytes(
                    u, ref, float(self.cfg["timeout"]), 0, limiter, self.stop_event, head_only=True)
                urls = dmm_source.sniff(item, self.cfg, probe,
                                        stop_check=self.stop_event.is_set)
                if urls:
                    it = dict(item)
                    it["urls"] = dict(item.get("urls", {}))
                    it["urls"].update(urls)
                    updated.append(it)
                    self.db.execute("DELETE FROM downloads WHERE id=? AND status='failed'", (item["id"],))
                    self.db.commit()
                    self.log("嗅探命中 %s: %s" % (item["id"], ",".join(sorted(urls))))
                else:
                    self.log("嗅探无结果 %s" % item["id"])
                self.stats_live["done"] = i
                self.stats_live["current"] = item["id"]
                continue
            urls = self.sniff_candidates(item["maker"], item["label"], item["num"],
                                         limiter, stop_event=self.stop_event)
            if urls:
                it = dict(item)
                it["urls"] = dict(item.get("urls", {}))
                it["urls"].update(urls)
                updated.append(it)
                self.db.execute("DELETE FROM downloads WHERE id=? AND status='failed'", (item["id"],))
                self.db.commit()
                self.log("嗅探命中 %s: %s" % (item["id"], ",".join(sorted(urls))))
            else:
                self.log("嗅探无结果 %s" % item["id"])
            self.stats_live["done"] = i
            self.stats_live["current"] = item["id"]
        if updated:
            self._save_override(updated)
            for it in updated:
                self.index[it["id"]]["urls"] = it["urls"]
        self.db.commit()
        self.running = False
        self.stats_live["phase"] = "idle"
        self.stats_live["current"] = ""
        if stopped:
            self.log("重新嗅探已停止: 已处理 %d/%d，恢复 %d 个番号" % (
                self.stats_live["done"], len(targets), len(updated)))
            return True, "已停止，恢复 %d 个番号" % len(updated)
        self.log("重新嗅探完成: 恢复 %d/%d 个番号" % (len(updated), len(targets)))
        if retry_download and updated:
            return self.start_download()
        return True, "恢复 %d/%d 个番号" % (len(updated), len(targets))

    def failed_list(self, limit=200):
        rows = self.db.execute(
            "SELECT id, mode, slot, url, error, ts FROM downloads WHERE status='failed' ORDER BY ts DESC LIMIT ?",
            (limit,)).fetchall()
        return [{"id": r[0], "mode": r[1], "slot": r[2], "url": r[3],
                 "error": r[4], "ts": r[5]} for r in rows]

    def status(self):
        s = dict(self.stats_live)
        c = self.counts()
        s.update(c)
        s["running"] = self.running
        s["config"] = self.public_config()
        return s


PREFIX_SLOT = {
    "pb": "full_hd", "pb_e": "full_std", "pb_e_i": "full_std", "cap_e_i": "full_std",
    "pf": "vertical_hd", "pf_p": "vertical_std", "pf_p_i": "vertical_std",
}


# ---------- CLI ----------
def cli():
    import argparse
    ap = argparse.ArgumentParser(description="封面专用下载器")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--download-dir", default=None)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--makers", default="", help="逗号分隔，空为全部")
    ap.add_argument("--modes", default="full,vertical", help="full,vertical")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--rate", type=float, default=None)
    ap.add_argument("--strict-hd", action="store_true")
    ap.add_argument("--no-dmm", action="store_true", help="禁用 DMM 大厂数据源")
    ap.add_argument("--resniff", action="store_true", help="重新嗅探失效地址")
    ap.add_argument("--preview", action="store_true", help="仅预览待下载数量")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()
    patch = {}
    for k in ("download_dir", "proxy", "workers", "rate"):
        if getattr(args, k) is not None:
            patch[k] = getattr(args, k)
    if args.strict_hd:
        patch["strict_hd"] = True
    if args.no_dmm:
        patch["enable_dmm"] = False
    d = Downloader(args.data_dir, patch)
    if args.status:
        print(json.dumps({k: v for k, v in d.status().items() if k != "config"},
                         ensure_ascii=False, indent=2))
        return
    makers = [x.strip() for x in args.makers.split(",") if x.strip()] or None
    modes = [x.strip() for x in args.modes.split(",") if x.strip()]
    if args.preview:
        print(json.dumps(d.preview(makers, modes), ensure_ascii=False, indent=2))
        return
    if args.resniff:
        ok, msg = d.resniff()
        print(msg)
        if not ok:
            return
    ok, msg = d.start_download(makers, modes, run_async=False)
    print(msg)


if __name__ == "__main__":
    cli()
