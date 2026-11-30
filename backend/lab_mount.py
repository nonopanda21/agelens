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


# The site's own default question for a pasted ad (frontend/pages/seeker.js DEFAULT_Q.paste)
AI_QUESTION = "What does the age wording in this ad mean for me, and what should I ask the employer?"
CV_FILL_CHARS = 1000   # "Fill in from one sentence" reads at most this much, as on the site


def ai_enabled():
    """Embedded AgeLens on AI trials. Off with AGELENS_LAB_AI=0. When the site is invite-only, it stays off unless
    AGELENS_LAB_AI=1, so the open /lab/ page never gives anonymous visitors model access the rest of the site does not.
    Model spending is capped by the site's own daily limit either way (llm.py)."""
    from . import api_access
    flag = os.environ.get("AGELENS_LAB_AI", "").strip()
    if flag == "0":
        return False
    if api_access.gate_enabled():
        return flag == "1"
    return True


def run_agelens(cv_text, ad_text):
    """One AgeLens check for a CV–ad pair, exactly as a visitor would get it on the site: the CV is read by
    "Fill in for me" (rules, first 1000 characters), the ad goes through Check an ad (rules first, then the model if
    connected). Returns only display text; the gold answer is never involved."""
    from . import api_seeker, profile_text
    profile = profile_text.parse(cv_text[:CV_FILL_CHARS]).get("fields", {})
    b = api_seeker.check_pasted({"text": ad_text, "question": AI_QUESTION, "question_default": True, "profile": profile})
    summ = b.get("summary") or {}
    sections = [{"key": h["key"], "title": h["title"], "items": [st.get("text") or "" for st in b["answer"].get(h["key"], [])]}
                for h in b.get("headings", [])]
    read = "、".join(f"{k} {v}" for k, v in (("年龄", profile.get("age")), ("学历", profile.get("education")),
                                             ("工作年限", profile.get("years_experience"))) if v not in (None, ""))
    notes = ["AgeLens 从 CV 中读到：" + (read or "没有读到年龄等信息")]
    if b.get("ai_status") != "used" and b.get("ai_note"):
        notes.append(b["ai_note"])
    return {"summary": [x for x in (summ.get("states"), summ.get("relates")) if x],
            "sections": sections, "note": " ".join(notes),
            "ai_status": b.get("ai_status"), "generation_mode": b.get("generation_mode")}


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
            import secrets
            bank_loader.load(path, name="AgeLens 匹配实验", ai_url="/#/seeker", start=True,
                             seed="web-" + secrets.token_hex(4))
            _app = lab_app.create_app(path, web=True, ai_runner=run_agelens if ai_enabled() else None)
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
