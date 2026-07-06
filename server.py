"""
server.py
=========
Lightweight local HTTP server that backs the Superior LMS Suite desktop app.

- Serves the static UI from ``web/``.
- Routes ``POST /api/<method>`` to the matching ``backend.Api`` method. The
  request body is a JSON array of positional arguments; the JSON return value
  of the method is sent back.
- ``GET /api/drain`` returns buffered log/progress events for the UI to poll.

Only bound to 127.0.0.1 (localhost) — nothing is exposed to the network.
"""

import os
import sys
import json
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

# When packaged with PyInstaller the web/ assets live under the bundle dir
# (sys._MEIPASS); from source they sit next to this file.
if getattr(sys, "frozen", False):
    BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")

# Methods on Api that the frontend is allowed to call.
ALLOWED = {
    "ping", "get_saved", "pick_folder", "open_path",
    "login", "logout", "is_authed",
    "check_folder", "create_missing",
    "preview_renames", "apply_renames",
    "start_scrape", "cancel_scrape",
    "drain",
    # ERP automation
    "erp_get_saved", "erp_login", "erp_logout", "erp_is_authed",
    "erp_fetch_classes", "erp_create_assessments", "erp_cancel",
}


class Handler(SimpleHTTPRequestHandler):
    api = None  # injected below

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=WEB_DIR, **kwargs)

    # silence the default per-request stderr logging
    def log_message(self, *args):
        pass

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "" :
            self.path = "/index.html"
        if self.path.startswith("/api/"):
            method = self.path[len("/api/"):].split("?")[0]
            return self._dispatch(method, [])
        return super().do_GET()

    def do_POST(self):
        if not self.path.startswith("/api/"):
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        method = self.path[len("/api/"):].split("?")[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"[]"
        try:
            args = json.loads(raw.decode("utf-8") or "[]")
            if not isinstance(args, list):
                args = [args]
        except Exception:
            args = []
        self._dispatch(method, args)

    def _dispatch(self, method, args):
        if method not in ALLOWED or not hasattr(self.api, method):
            self._send_json({"ok": False, "error": f"unknown method: {method}"}, 404)
            return
        try:
            result = getattr(self.api, method)(*args)
            self._send_json(result if result is not None else {"ok": True})
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, 500)


def start_server(api, host="127.0.0.1", port=0):
    """Start the server on a background-friendly ThreadingHTTPServer.

    Returns (httpd, port). Call httpd.serve_forever() yourself or in a thread.
    """
    Handler.api = api
    httpd = ThreadingHTTPServer((host, port), Handler)
    return httpd, httpd.server_address[1]
