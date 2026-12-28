#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""封面专用下载器 Web 服务（Python 标准库 http.server，无第三方依赖）。

环境变量：
  PORT        监听端口，默认 7788
  BIND_HOST   监听地址，默认 127.0.0.1（Docker 中设为 0.0.0.0）
  DATA_DIR    配置与数据库目录，默认 ./data
  DOWNLOAD_DIR 图片保存目录，默认 ./downloads
  PROXY       初始代理地址，可覆盖配置文件
"""
import json
import mimetypes
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from downloader import Downloader

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(APP_DIR), "data"))
DL_DIR = os.environ.get("DOWNLOAD_DIR", os.path.join(os.path.dirname(APP_DIR), "downloads"))
PORT = int(os.environ.get("PORT", "7788"))
BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")

env_patch = {"download_dir": DL_DIR}
if os.environ.get("PROXY") is not None:
    env_patch["proxy"] = os.environ["PROXY"]
DL = Downloader(DATA_DIR, env_patch if os.environ.get("PROXY") or os.environ.get("DOWNLOAD_DIR") else None)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/status":
            return self._send(200, DL.status())
        if path == "/api/logs":
            return self._send(200, {"logs": DL.get_logs(200)})
        if path == "/api/failed":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return self._send(200, {"items": DL.failed_list(int(q.get("limit", ["200"])[0]))})
        if path == "/api/preview":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            makers = q.get("makers", [""])[0].split(",") if q.get("makers", [""])[0] else None
            modes = q.get("modes", ["full,vertical"])[0].split(",")
            return self._send(200, DL.preview(makers, modes))
        if path == "/api/list-dir":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return self._send(200, DL.list_dir(q.get("path", [""])[0]))
        if path.startswith("/api/"):
            return self._send(404, {"error": "not found"})
        # 静态资源
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.abspath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(os.path.abspath(STATIC_DIR)) or not os.path.isfile(full):
            return self._send(404, "Not Found", "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        return self._send(200, open(full, "rb").read(), ctype)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        data = self._body()
        if path == "/api/config":
            try:
                return self._send(200, {"ok": True, "config": DL.save_config(data),
                                        "download_dir_abs": DL.cfg["_download_dir_abs"]})
            except ValueError as e:
                return self._send(400, {"ok": False, "message": str(e)})
        if path == "/api/start":
            ok, msg = DL.start_download(data.get("makers"), data.get("modes"),
                                        limit=int(data.get("limit", 0)), ids=data.get("ids"))
            return self._send(200 if ok else 400, {"ok": ok, "message": msg})
        if path == "/api/stop":
            ok = DL.stop()
            return self._send(200, {"ok": ok, "message": "已发出停止指令" if ok else "当前无运行任务"})
        if path == "/api/resniff":
            ok, msg = DL.resniff(data.get("item_ids"), int(data.get("limit", 0)),
                                 bool(data.get("retry_download", False)))
            return self._send(200 if ok else 400, {"ok": ok, "message": msg})
        if path == "/api/preview":
            return self._send(200, DL.preview(data.get("makers"), data.get("modes")))
        return self._send(404, {"error": "not found"})


def main():
    srv = ThreadingHTTPServer((BIND_HOST, PORT), Handler)
    DL.log("服务已启动 http://%s:%d  数据目录=%s  下载目录=%s" % (
        BIND_HOST, PORT, DATA_DIR, DL.cfg["_download_dir_abs"]))
    print("Cover Downloader running at http://%s:%d" % (BIND_HOST, PORT), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
