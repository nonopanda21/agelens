"""Serves the matching experiment (lab/, a small Flask app) under /lab/ on the AgeLens server.

The site version is for demonstration and rehearsal only: it uses its own database (data/lab_web_bank.db),
fictional demo materials, and on a host without a persistent disk everything is lost at restart.
Formal runs use the same code as a local app on the experiment computer (lab/README.md).
The admin desk opens only when AGELENS_LAB_ADMIN_PASSWORD (8+ characters) is set in the server environment.
"""
import io
import os
import sys
import threading

from . import db

PREFIX = "/lab"
_app = None
_lock = threading.Lock()


def _lab_dir():
    from .server import ROOT
    return ROOT / "lab"


def get_app():
    global _app
    with _lock:
        if _app is None:
            d = str(_lab_dir())
            if d not in sys.path:
                sys.path.append(d)   # appended, so lab modules never shadow the site's own
            import bank_loader
            import lab_app
            # next to the site's own database (data/ by default; a temp dir in tests)
            path = os.environ.get("AGELENS_LAB_DB") or str(db.DB_PATH.parent / "lab_web_bank.db")
            # the 100-question bank, with the experiment already started so visitors can answer at once
            bank_loader.load(path, name="AgeLens 匹配实验（演示）", ai_url="/#/seeker", start=True, seed="web-demo")
            _app = lab_app.create_app(path, web=True)
        return _app


def handle(h):
    """h: the server's BaseHTTPRequestHandler. Runs the request through the lab WSGI app and writes the reply."""
    from urllib.parse import urlparse
    u = urlparse(h.path)
    length = int(h.headers.get("Content-Length") or 0)
    from .server import MAX_BODY
    if length > MAX_BODY:
        h.send_error(413)
        return
    body = h.rfile.read(length) if length else b""
    proto = "https" if (h.headers.get("X-Forwarded-Proto") or "").lower() == "https" else "http"
    host = h.headers.get("Host") or "localhost"
    environ = {
        "REQUEST_METHOD": h.command,
        "SCRIPT_NAME": PREFIX,
        "PATH_INFO": u.path[len(PREFIX):] or "/",
        "QUERY_STRING": u.query,
        "CONTENT_TYPE": h.headers.get("Content-Type") or "",
        "CONTENT_LENGTH": str(len(body)),
        "SERVER_NAME": host.split(":")[0],
        "SERVER_PORT": str(h.server.server_address[1]),
        "SERVER_PROTOCOL": h.request_version,
        "REMOTE_ADDR": h.client_address[0],
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": proto,
        "wsgi.input": io.BytesIO(body),
        "wsgi.errors": sys.stderr,
        "wsgi.multithread": True,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
    }
    for k, v in h.headers.items():
        key = k.upper().replace("-", "_")
        if key not in ("CONTENT_TYPE", "CONTENT_LENGTH"):
            environ["HTTP_" + key] = v
    out = {}

    def start_response(status, headers, exc_info=None):
        out["status"], out["headers"] = status, headers
        return lambda data: None

    result = get_app()(environ, start_response)
    try:
        payload = b"".join(result)
    finally:
        if hasattr(result, "close"):
            result.close()
    code = int(out["status"].split()[0])
    h.send_response(code)
    names = set()
    for k, v in out["headers"]:
        if k.lower() == "content-length":
            continue
        names.add(k.lower())
        h.send_header(k, v)
    h.send_header("Content-Length", str(len(payload)))
    if "x-frame-options" not in names:
        h.send_header("X-Frame-Options", "DENY")
    if os.environ.get("AGELENS_PUBLIC") == "1":
        h.send_header("X-Robots-Tag", "noindex, nofollow")
        h.send_header("Strict-Transport-Security", "max-age=31536000")
    h.end_headers()
    if h.command != "HEAD":
        h.wfile.write(payload)
