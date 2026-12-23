#!/usr/bin/env python3
"""image-gallery 独立服务（默认 127.0.0.1:8199）。

用法：
  python gallery_server.py
  python gallery_server.py --output "D:\\ComfyUI\\output"
  python gallery_server.py --config "D:\\my-config.json" --port 8199

配置文件查找顺序：
  1) --config 指定
  2) 环境变量 IMAGE_GALLERY_CONFIG
  3) 本目录 config.json
  4) 系统用户配置目录（Windows: %APPDATA%\\image-gallery\\config.json）
找不到任何配置时会自动生成一份默认配置。
"""

import argparse
import json
import mimetypes
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gallery_core as core  # noqa: E402

global_holder = {}


def _settings():
    return core.load_settings(
        repo_dir=global_holder["repo_dir"],
        config_path=global_holder.get("config_path"),
        overrides=global_holder.get("overrides"),
    )


def main():
    ap = argparse.ArgumentParser(description="image-gallery standalone server")
    ap.add_argument("--config", default=None, help="config.json 路径")
    ap.add_argument("--output", default=None, help="ComfyUI output 目录（覆盖配置）")
    ap.add_argument("--saved-dir", default=None, help="收藏保存地址（覆盖配置）")
    ap.add_argument("--save-mode", default=None, choices=["favorites", "copy", "move"])
    ap.add_argument("--group-by", default=None, choices=["filename", "metadata"])
    ap.add_argument("--state-dir", default=None, help="状态目录（state.json 存放处）")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", default=None, type=int)
    args = ap.parse_args()

    repo_dir = os.path.dirname(os.path.abspath(__file__))
    overrides = {
        "output_dir": args.output,
        "saved_dir": args.saved_dir,
        "save_mode": args.save_mode,
        "group_by": args.group_by,
        "state_dir": args.state_dir,
        "host": args.host,
        "port": args.port,
    }
    if args.config:
        overrides["config_path"] = os.path.abspath(os.path.expanduser(args.config))
    try:
        settings = core.load_settings(repo_dir=repo_dir, config_path=args.config, overrides=overrides)
    except core.GalleryError as exc:
        print("[x] %s" % exc)
        return 1

    global_holder.update({
        "repo_dir": repo_dir,
        "config_path": args.config,
        "overrides": overrides,
    })

    host, port = settings["host"], settings["port"]
    srv = ThreadingHTTPServer((host, port), Handler)
    print("image-gallery 已启动: http://%s:%d/image-gallery" % (host, port))
    print("  设置页      : http://%s:%d/image-gallery/settings" % (host, port))
    print("  output      : %s" % (settings["output_dir"] or "(未找到，请在设置页或 config.json 指定 output_dir)"))
    print("  save_mode   : %s%s" % (
        settings["save_mode"],
        (" -> " + settings["saved_dir"]) if settings.get("saved_dir") else "",
    ))
    print("  group_by    : %s" % settings["group_by"])
    print("  config      : %s%s" % (settings["config_path"], "（新建）" if settings["config_created"] else ""))
    print("  state       : %s" % settings["state_path"])
    if settings.get("config_error"):
        print("  [!] %s" % settings["config_error"])
    print("  Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


class Handler(BaseHTTPRequestHandler):
    server_version = "image-gallery/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ---------- 基础响应 ----------
    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _fail(self, exc, code=400):
        self._json({"ok": False, "error": str(exc)}, code)

    def _read_json_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            raise core.GalleryError("bad json")
        if not isinstance(data, dict):
            raise core.GalleryError("bad json")
        return data

    def _serve_page(self, filename):
        html_path = os.path.join(global_holder["repo_dir"], "web", filename)
        try:
            with open(html_path, "rb") as fh:
                body = fh.read()
        except OSError as exc:
            self._send(500, ("页面读取失败：%s" % exc).encode("utf-8"), "text/plain; charset=utf-8")
            return
        self._send(200, body, "text/html; charset=utf-8")

    # ---------- GET ----------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/image-gallery"):
            self._serve_page("gallery.html")
            return
        if path == "/image-gallery/settings":
            self._serve_page("settings.html")
            return

        try:
            settings = _settings()
            if path == "/image-gallery/config":
                self._json(core.client_config(settings))
                return
            if path == "/image-gallery/settings/data":
                self._json(core.settings_info(settings))
                return
            if path == "/image-gallery/browse":
                self._json(core.browse_dirs((qs.get("path") or [""])[0]))
                return
            if path == "/image-gallery/list":
                try:
                    limit = int(qs.get("limit", ["800"])[0])
                except ValueError:
                    limit = 800
                limit = max(1, min(limit, 5000))
                self._json(core.list_payload(settings, limit=limit))
                return
            if path == "/view":
                name = (qs.get("filename") or [""])[0]
                sub = (qs.get("subfolder") or [""])[0]
                fpath = core.resolve_output(settings, name, sub)
                if not fpath or not os.path.isfile(fpath):
                    self._send(404, b"not found", "text/plain; charset=utf-8")
                    return
                ctype = mimetypes.guess_type(fpath)[0] or "application/octet-stream"
                with open(fpath, "rb") as fh:
                    body = fh.read()
                extra = {"Cache-Control": "max-age=60"}
                if (qs.get("download") or [""])[0] == "1":
                    fn = os.path.basename(name.replace("\\", "/")) or "image"
                    ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\/' else "_" for ch in fn) or "image"
                    extra["Content-Disposition"] = (
                        "attachment; filename=\"%s\"; filename*=UTF-8''%s"
                        % (ascii_name, urllib.parse.quote(fn))
                    )
                    extra["Cache-Control"] = "no-store"
                self._send(200, body, ctype, extra)
                return
            self._send(404, b"not found", "text/plain; charset=utf-8")
        except core.GalleryError as exc:
            self._fail(exc, 503)
        except OSError as exc:
            self._fail(exc, 500)
        except Exception as exc:  # noqa: BLE001
            self._fail(exc, 500)

    # ---------- POST ----------
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            data = self._read_json_body()
        except core.GalleryError as exc:
            self._fail(exc, 400)
            return
        try:
            settings = _settings()
            if path == "/image-gallery/copy":
                self._json(core.save_item(settings, str(data.get("name") or ""), str(data.get("subfolder") or "")))
                return
            if path == "/image-gallery/unsave":
                self._json(core.unsave_item(settings, str(data.get("name") or ""), str(data.get("subfolder") or "")))
                return
            if path == "/image-gallery/delete":
                self._json(core.delete_output(settings, str(data.get("name") or ""), str(data.get("subfolder") or "")))
                return
            if path == "/image-gallery/mark":
                self._json(core.mark_item(settings, data))
                return
            if path == "/image-gallery/settings":
                self._json(core.save_settings(settings, data))
                return
            if path == "/image-gallery/settings/migrate":
                self._json(core.migrate_saved_dir(settings, str(data.get("from") or ""), str(data.get("to") or "")))
                return
            if path == "/image-gallery/setup":
                self._json(core.setup_first_run(settings, data))
                return
            self._fail(core.GalleryError("not found"), 404)
        except core.GalleryError as exc:
            self._fail(exc, 400)
        except Exception as exc:  # noqa: BLE001
            self._fail(exc, 500)


if __name__ == "__main__":
    sys.exit(main())
