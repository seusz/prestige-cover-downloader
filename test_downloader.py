#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载器本地端到端自测：用本地 HTTP 服务器验证下载/去重/失效重嗅探。"""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app"))
import downloader as D

IMG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "covers", "ABW-276__pb_e_abw-276.jpg")
DATA = open(IMG, "rb").read()
STATE = {"fail": False}


class TestServer(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_HEAD(self):
        if STATE["fail"] and "pb_abw-276" in self.path:
            self.send_response(403); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(DATA)))
        self.end_headers()

    def do_GET(self):
        self.do_HEAD()
        if not (STATE["fail"] and "pb_abw-276" in self.path):
            self.wfile.write(DATA)


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), TestServer)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    tmp = tempfile.mkdtemp(prefix="cd_test_")
    try:
        d = D.Downloader(os.path.join(tmp, "data"), {"proxy": "", "rate": 0, "retries": 0})
        item = d.index["prestige/ABW-276"]
        item["urls"]["full_hd"] = base + "/pb_abw-276.jpg"
        item["urls"]["full_std"] = base + "/pb_e_abw-276.jpg"
        url, slot = d.choose_url(item, "full")
        assert slot == "full_hd", slot
        print("1. 高清优先:", slot, "OK")

        dest = os.path.join(d.cfg["_download_dir_abs"], "prestige", "ABW-276_full.jpg")
        ok, size, err = d._fetch(url, dest, 10, 0, D.RateLimiter(0), D.threading.Event())
        assert ok and size == len(DATA) and open(dest, "rb").read() == DATA, (ok, size, err)
        d._record(item, "full", slot, url, dest, size, True, "")
        print("2. 下载与文件校验:", size, "bytes OK")

        assert not any(t[0]["id"] == "prestige/ABW-276" and t[1] == "full"
                       for t in d.select_tasks(["prestige"], ["full"]))
        print("3. 已下载跳过 OK")

        # 换一个干净实例，验证从磁盘同步
        d2 = D.Downloader(os.path.join(tmp, "data"), {"proxy": ""})
        assert not any(t[0]["id"] == "prestige/ABW-276" and t[1] == "full"
                       for t in d2.select_tasks(["prestige"], ["full"]))
        print("4. 重启后磁盘校准去重 OK")

        # 强制高清失效 -> 降级标准图
        STATE["fail"] = True
        d2.cfg["strict_hd"] = False
        ok, size, err = d2._fetch(url, dest + ".2", 10, 0, D.RateLimiter(0), D.threading.Event())
        assert not ok and "403" in err, (ok, err)
        u2, s2 = d2.choose_url(item, "full")
        assert s2 == "full_hd"  # 内置库仍记录高清地址
        del item["urls"]["full_hd"]
        u2, s2 = d2.choose_url(item, "full")
        assert s2 == "full_std", s2
        print("5. 高清缺失降级标准图:", s2, "OK")

        # 模拟嗅探命中新地址并写入覆盖库
        new_url = base + "/pb_e_abw-276.jpg"
        d2._save_override([{"id": item["id"], "maker": item["maker"], "label": item["label"],
                            "num": item["num"], "code": item["code"],
                            "urls": {"full_hd": new_url}}])
        d3 = D.Downloader(os.path.join(tmp, "data"), {"proxy": ""})
        assert d3.index["prestige/ABW-276"]["urls"]["full_hd"] == new_url
        print("6. 重嗅探覆盖地址库持久化 OK")

        STATE["fail"] = False
        ok, size, err = d3._fetch(new_url, dest + ".3", 10, 0, D.RateLimiter(0), D.threading.Event())
        assert ok and size == len(DATA)
        print("7. 重嗅探后重新下载 OK")

        print("全部自测通过")
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
