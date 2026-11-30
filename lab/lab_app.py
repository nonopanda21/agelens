"""AgeLens CV–招聘广告匹配实验：本地实验 App。

运行：python lab_app.py            正式数据库 data/agelens_lab.db
      python lab_app.py --demo     演示数据库 data/demo.db（与正式数据完全分开）
网站版：AgeLens 网站在 /lab/ 下挂载本 App（web=True），只作演示和彩排，见 backend/lab_mount.py。
"""
import argparse
import functools
import hashlib
import json
import os
import random
import secrets
import sys
import time

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import assignment
import exporter
import importers
import lab_db
from lab_db import now_iso

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_AI_URL = "https://agelens-sepol425.onrender.com/#/seeker"
DEMO_PASSWORD = "demo1234"
DEFAULT_AI_STEPS = (
    "1. 点“复制广告”，在 AgeLens 的“Paste the ad you are looking at”框中粘贴。不要把 CV 粘贴进广告框。\n"
    "2. 点“复制 CV”，在“Fill in from one sentence”框中粘贴，点“Fill in for me”，确认年龄等信息已经填入。"
    "（该框最多 1000 字，超出部分会被截掉。）\n"
    "3. 点“Check this ad”，等待结果（通常 10–20 秒）。\n"
    "4. 阅读结果“In short”中的“How it relates to you”，按照 AgeLens 的说明选择 Yes 或 No。"
    "如果它没有说明是否符合，请点“AI 未给出明确判断”。"
)
WEB_MAX_PARTICIPANTS = 2000   # site demo only: stops the open join form from filling the database
ISSUE_TYPES = {
    "ai_unavailable": "AI 网站无法打开",
    "ai_no_output": "AI 没有输出",
    "ai_ambiguous": "AI 没有明确判断",
    "display_error": "材料显示异常",
    "interrupted": "测试中断",
}
AI_ONLY_ISSUES = ("ai_unavailable", "ai_no_output", "ai_ambiguous")
KIND = {"cv": ("cvs", "cv_id", "CV"), "ad": ("ads", "ad_id", "招聘广告")}


def create_app(db_path, demo=False, web=False, ai_runner=None):
    """web=True: mounted inside the public AgeLens site. The admin password comes from
    AGELENS_LAB_ADMIN_PASSWORD (unset = admin closed); data does not survive a server restart.
    ai_runner: callable(cv_text, ad_text) -> dict, given by the site (backend/lab_mount.py). When set, AI trials show
    AgeLens's own output inside the page instead of sending the participant to another window."""
    if web:
        demo = True
    app = Flask(__name__, template_folder=os.path.join(BASE, "templates"),
                static_folder=os.path.join(BASE, "static"))
    lab_db.init(db_path)
    conn = lab_db.connect(db_path)
    secret = lab_db.get_setting(conn, "secret_key")
    if web:
        env_pw = os.environ.get("AGELENS_LAB_ADMIN_PASSWORD") or ""
        if len(env_pw) >= 8:
            lab_db.set_setting(conn, "admin_password_hash", generate_password_hash(env_pw))
        else:
            conn.execute("DELETE FROM settings WHERE key = 'admin_password_hash'")
    elif demo and lab_db.get_setting(conn, "admin_password_hash") is None:
        lab_db.set_setting(conn, "admin_password_hash", generate_password_hash(DEMO_PASSWORD))
    conn.close()
    app.config.update(DB=db_path, DEMO=demo, WEB=web, SECRET_KEY=secret, AI_RUNNER=ai_runner,
                      MAX_CONTENT_LENGTH=50 * 1024 * 1024,
                      SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SECURE=web and os.environ.get("AGELENS_PUBLIC") == "1",
                      SESSION_COOKIE_PATH="/lab" if web else None,
                      SESSION_COOKIE_NAME="agelens_lab_web" if web else "agelens_lab_demo" if demo else "agelens_lab")

    # ------------------------------------------------------------------ helpers
    def db():
        if "db" not in g:
            g.db = lab_db.connect(app.config["DB"])
        return g.db

    @app.teardown_appcontext
    def _close(_exc):
        c = g.pop("db", None)
        if c is not None:
            c.close()

    @app.after_request
    def _headers(resp):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    @app.context_processor
    def _ctx():
        return {"DEMO": app.config["DEMO"], "WEB": app.config["WEB"], "is_admin": bool(session.get("admin")),
                "AI_EMBEDDED": app.config["AI_RUNNER"] is not None}

    def active_experiment():
        return db().execute("SELECT * FROM experiments WHERE status = 'active' "
                            "ORDER BY experiment_id DESC LIMIT 1").fetchone()

    def admin_required(view):
        @functools.wraps(view)
        def wrapped(*a, **kw):
            if lab_db.get_setting(db(), "admin_password_hash") is None:
                return redirect(url_for("admin_setup"))
            if not session.get("admin"):
                if request.path.startswith("/admin/api"):
                    abort(403)
                return redirect(url_for("admin_login", next=request.path))
            return view(*a, **kw)
        return wrapped

    def participant(token):
        p = db().execute("SELECT * FROM participants WHERE token = ?", (token,)).fetchone()
        if p is None:
            abort(404)
        return p

    def current_trial(pid):
        return db().execute("SELECT * FROM trials WHERE participant_id = ? AND status IN ('not_started', 'shown') "
                            "ORDER BY trial_order LIMIT 1", (pid,)).fetchone()

    def label(pid):
        return "测试者 %03d" % pid

    app.jinja_env.globals["plabel"] = label

    # ============================================================ participant side
    @app.route("/")
    def index():
        exp = active_experiment()
        return render_template("start.html", exp=exp)

    @app.post("/join")
    def join():
        exp = active_experiment()
        if exp is None:
            flash("目前没有正在进行的实验，请联系管理员。")
            return redirect(url_for("index"))
        name = (request.form.get("name") or "").strip()
        if not name or len(name) > 60:
            flash("请输入姓名（1–60 个字）。")
            return redirect(url_for("index"))
        token = secrets.token_urlsafe(18)
        c = db()
        if app.config["WEB"] and c.execute("SELECT COUNT(*) FROM participants WHERE experiment_id = ?",
                                           (exp["experiment_id"],)).fetchone()[0] >= WEB_MAX_PARTICIPANTS:
            flash("演示版的测试者人数已达上限，请联系管理员。")
            return redirect(url_for("index"))
        cur = c.execute("INSERT INTO participants (experiment_id, name, token, created_at) VALUES (?, ?, ?, ?)",
                        (exp["experiment_id"], name, token, now_iso()))
        lab_db.log_event(c, "joined", exp["experiment_id"], cur.lastrowid)
        return redirect(url_for("intro", token=token))

    @app.post("/resume")
    def resume():
        """Return to a test after the browser was closed: participant number + the same name."""
        raw = (request.form.get("number") or "").strip()
        name = (request.form.get("name") or "").strip()
        digits = "".join(ch for ch in raw if ch.isdigit())
        p = None
        if digits:
            p = db().execute("SELECT p.* FROM participants p JOIN experiments e USING (experiment_id) "
                             "WHERE p.participant_id = ? AND p.name = ? AND e.status = 'active'",
                             (int(digits), name)).fetchone()
        if p is None:
            flash("没有找到这个编号和姓名的组合（或该实验已结束）。")
            return redirect(url_for("index"))
        lab_db.log_event(db(), "resume_login", p["experiment_id"], p["participant_id"])
        if p["assignment_block"] is None:
            return redirect(url_for("intro", token=p["token"]))
        return redirect(url_for("ready", token=p["token"]))

    @app.route("/p/<token>/intro")
    def intro(token):
        p = participant(token)
        if p["assignment_block"] is not None:
            return redirect(url_for("ready", token=token))
        exp = db().execute("SELECT * FROM experiments WHERE experiment_id = ?", (p["experiment_id"],)).fetchone()
        return render_template("intro.html", p=p, exp=exp)

    @app.post("/p/<token>/begin")
    def begin(token):
        p = participant(token)
        if request.form.get("confirm") != "1":
            flash("请先勾选确认已阅读说明。")
            return redirect(url_for("intro", token=token))
        c = db()
        c.execute("BEGIN IMMEDIATE")
        try:
            exp = c.execute("SELECT * FROM experiments WHERE experiment_id = ?", (p["experiment_id"],)).fetchone()
            if exp["status"] != "active":
                c.execute("ROLLBACK")
                flash("该实验已经结束。")
                return redirect(url_for("index"))
            fresh = c.execute("SELECT assignment_block FROM participants WHERE participant_id = ?",
                              (p["participant_id"],)).fetchone()["assignment_block"] is None
            assignment.assign(c, exp, p["participant_id"])
            if fresh:
                row = c.execute("SELECT assignment_block, block_slot, block_table FROM participants "
                                "WHERE participant_id = ?", (p["participant_id"],)).fetchone()
                lab_db.log_event(c, "assigned", exp["experiment_id"], p["participant_id"],
                                 detail=f"block={row['assignment_block']} slot={row['block_slot']} table={row['block_table']}")
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
        return redirect(url_for("ready", token=token))

    @app.route("/p/<token>/next")
    def ready(token):
        p = participant(token)
        if p["assignment_block"] is None:
            return redirect(url_for("intro", token=token))
        t = current_trial(p["participant_id"])
        if t is None:
            return redirect(url_for("done", token=token))
        exp = db().execute("SELECT * FROM experiments WHERE experiment_id = ?", (p["experiment_id"],)).fetchone()
        n = exp["n_trials"]
        lab_db.log_event(db(), "ready_page", p["experiment_id"], p["participant_id"],
                         t["case_id"], t["trial_order"])
        return render_template("ready.html", p=p, t=t, n=n, exp=exp, first=(t["trial_order"] == 1))

    @app.route("/p/<token>/trial")
    def trial(token):
        p = participant(token)
        if p["assignment_block"] is None:
            return redirect(url_for("intro", token=token))
        t = current_trial(p["participant_id"])
        if t is None:
            return redirect(url_for("done", token=token))
        exp = db().execute("SELECT * FROM experiments WHERE experiment_id = ?", (p["experiment_id"],)).fetchone()
        mat = db().execute("SELECT cv_id, ad_id, cv_title, cv_text, ad_title, ad_text FROM experiment_cases "
                           "WHERE experiment_id = ? AND case_id = ?", (exp["experiment_id"], t["case_id"])).fetchone()
        embedded = bool(t["treatment"]) and app.config["AI_RUNNER"] is not None
        # Only what the participant may see. No gold answer, no reason, no case id.
        data = {
            "token": token, "api_base": request.script_root + "/api/p/" + token,
            "trial_order": t["trial_order"], "n": exp["n_trials"],
            "ai": bool(t["treatment"]), "ai_url": exp["ai_url"] if t["treatment"] and not embedded else None,
            "ai_embedded": embedded,
            "cv_text": mat["cv_text"], "ad_text": mat["ad_text"],
            "started_epoch_ms": t["started_epoch_ms"],
        }
        issues = {k: v for k, v in ISSUE_TYPES.items() if t["treatment"] or k not in AI_ONLY_ISSUES}
        if embedded:   # nothing to open and no verdict to follow: the participant judges after reading the output
            issues = {k: v for k, v in issues.items() if k not in ("ai_unavailable", "ai_ambiguous")}
        return render_template("trial.html", p=p, t=t, exp=exp, mat=mat, data=data, ai_embedded=embedded,
                               issue_types=issues)

    @app.route("/p/<token>/done")
    def done(token):
        p = participant(token)
        if p["assignment_block"] is None:
            return redirect(url_for("intro", token=token))
        if current_trial(p["participant_id"]) is not None:
            return redirect(url_for("ready", token=token))
        if p["finished_at"] is None:
            db().execute("UPDATE participants SET finished_at = ? WHERE participant_id = ?",
                         (now_iso(), p["participant_id"]))
            lab_db.log_event(db(), "finished", p["experiment_id"], p["participant_id"])
        return render_template("done.html", p=p)

    @app.route("/p/<token>/prep-open", methods=["POST"])
    def prep_open(token):
        p = participant(token)
        lab_db.log_event(db(), "prep_open_ai", p["experiment_id"], p["participant_id"],
                         client_time=(request.get_json(silent=True) or {}).get("client_time"))
        return jsonify(ok=True)

    # ------------------------------------------------------ participant JSON API
    def api_trial(token, body):
        p = participant(token)
        order = body.get("trial_order")
        t = db().execute("SELECT * FROM trials WHERE participant_id = ? AND trial_order = ?",
                         (p["participant_id"], order)).fetchone()
        if t is None:
            abort(404)
        return p, t

    @app.post("/api/p/<token>/start")
    def api_start(token):
        body = request.get_json(force=True, silent=True) or {}
        p, t = api_trial(token, body)
        c = db()
        if t["status"] == "not_started":
            epoch = body.get("client_epoch_ms")
            if not isinstance(epoch, (int, float)):
                abort(400)
            c.execute("UPDATE trials SET status = 'shown', started_at = ?, started_epoch_ms = ?, started_server_at = ? "
                      "WHERE trial_id = ? AND status = 'not_started'",
                      (str(body.get("client_iso") or ""), int(epoch), now_iso(), t["trial_id"]))
            lab_db.log_event(c, "material_shown", p["experiment_id"], p["participant_id"], t["case_id"],
                             t["trial_order"], body.get("client_iso"))
            return jsonify(ok=True, resumed=False, started_epoch_ms=int(epoch))
        if t["status"] == "shown":
            if "reloaded" not in t["timing_flag"].split(";"):
                c.execute("UPDATE trials SET timing_flag = ? WHERE trial_id = ?",
                          (_add_flag(t["timing_flag"], "reloaded"), t["trial_id"]))
            lab_db.log_event(c, "resumed_after_reload", p["experiment_id"], p["participant_id"], t["case_id"],
                             t["trial_order"], body.get("client_iso"))
            return jsonify(ok=True, resumed=True, started_epoch_ms=t["started_epoch_ms"])
        return jsonify(ok=False, finished=True, next=url_for("ready", token=token)), 409

    COUNT_FLAG = {"copy_cv": "cv_copy_clicked", "copy_ad": "ad_copy_clicked",
                  "copy_all": "all_copy_clicked", "open_ai": "ai_open_clicked"}
    CLIENT_EVENTS = set(COUNT_FLAG) | {"copy_failed", "open_ai_blocked", "page_hidden", "page_visible",
                                       "window_blur", "window_focus", "offline", "online", "answer_click", "ai_shown"}

    @app.post("/api/p/<token>/event")
    def api_event(token):
        body = request.get_json(force=True, silent=True) or {}
        ev = body.get("event")
        if ev not in CLIENT_EVENTS:
            abort(400)
        p, t = api_trial(token, body)
        c = db()
        if ev in COUNT_FLAG and t["treatment"] == 1 and t["status"] in ("not_started", "shown"):
            c.execute(f"UPDATE trials SET {COUNT_FLAG[ev]} = 1 WHERE trial_id = ?", (t["trial_id"],))
        if ev == "offline" and t["status"] == "shown":
            c.execute("UPDATE trials SET timing_flag = ? WHERE trial_id = ?",
                      (_add_flag(t["timing_flag"], "offline"), t["trial_id"]))
        if ev == "ai_shown" and t["status"] == "shown":
            # seconds from "materials shown" to "analysis on screen"; kept only the first time (not after a reload)
            try:
                after = float(body.get("detail"))
            except (TypeError, ValueError):
                after = None
            if after is not None and after >= 0:
                c.execute("UPDATE ai_outputs SET shown_after_seconds = ? WHERE trial_id = ? AND status = 'ok' "
                          "AND shown_after_seconds IS NULL", (round(after, 3), t["trial_id"]))
        lab_db.log_event(c, ev, p["experiment_id"], p["participant_id"], t["case_id"], t["trial_order"],
                         body.get("client_time"), str(body.get("detail") or "")[:500] or None)
        return jsonify(ok=True)

    AI_STALE_SECONDS = 150   # a "running" claim older than this is treated as lost (worker died) and may be retried

    @app.post("/api/p/<token>/ai")
    def api_ai(token):
        """Embedded AgeLens: run the site's own check for this trial's CV and ad, once, and keep the output.
        Called by the trial page right after the materials are shown. Never sees or sends the gold answer."""
        runner = app.config["AI_RUNNER"]
        if runner is None:
            abort(404)
        body = request.get_json(force=True, silent=True) or {}
        p, t = api_trial(token, body)
        if t["treatment"] != 1:
            abort(400)
        c = db()
        row = c.execute("SELECT * FROM ai_outputs WHERE trial_id = ?", (t["trial_id"],)).fetchone()
        if row is not None and row["status"] == "ok":
            return jsonify(ok=True, cached=True, output=json.loads(row["output_json"]),
                           latency_seconds=row["latency_seconds"])
        if t["status"] != "shown":   # the model is asked only while the trial is on screen and being timed
            return jsonify(ok=False, error="本题不在作答中"), 409
        now_ms = int(time.time() * 1000)
        c.execute("BEGIN IMMEDIATE")
        try:
            row = c.execute("SELECT * FROM ai_outputs WHERE trial_id = ?", (t["trial_id"],)).fetchone()
            busy = row is not None and row["status"] == "running" and \
                now_ms - (row["requested_epoch_ms"] or 0) < AI_STALE_SECONDS * 1000
            if busy:
                c.execute("COMMIT")
                return jsonify(ok=False, pending=True)
            c.execute("INSERT OR REPLACE INTO ai_outputs (trial_id, status, requested_at, requested_epoch_ms) "
                      "VALUES (?, 'running', ?, ?)", (t["trial_id"], now_iso(), now_ms))
            c.execute("COMMIT")
        except Exception:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        lab_db.log_event(c, "ai_requested", p["experiment_id"], p["participant_id"], t["case_id"], t["trial_order"])
        mat = c.execute("SELECT cv_text, ad_text FROM experiment_cases WHERE experiment_id = ? AND case_id = ?",
                        (t["experiment_id"], t["case_id"])).fetchone()
        started = time.monotonic()
        try:
            out, err = runner(mat["cv_text"], mat["ad_text"]), None
        except Exception as e:  # the site's own error text is meant for users; nothing else leaks
            out, err = None, (getattr(e, "message", None) or str(e) or e.__class__.__name__)[:300]
        latency = round(time.monotonic() - started, 3)
        if err is None:
            c.execute("UPDATE ai_outputs SET status = 'ok', received_at = ?, latency_seconds = ?, output_json = ?, "
                      "error = NULL WHERE trial_id = ?",
                      (now_iso(), latency, json.dumps(out, ensure_ascii=False), t["trial_id"]))
            lab_db.log_event(c, "ai_received", p["experiment_id"], p["participant_id"], t["case_id"], t["trial_order"],
                             detail=f"latency={latency}s")
            return jsonify(ok=True, cached=False, output=out, latency_seconds=latency)
        c.execute("UPDATE ai_outputs SET status = 'error', received_at = ?, latency_seconds = ?, error = ? "
                  "WHERE trial_id = ?", (now_iso(), latency, err, t["trial_id"]))
        lab_db.log_event(c, "ai_failed", p["experiment_id"], p["participant_id"], t["case_id"], t["trial_order"],
                         detail=err)
        return jsonify(ok=False, error=err), 502

    def _finish(token, body, kind):
        """Shared by answer and issue: idempotent, one record per trial."""
        p, t = api_trial(token, body)
        submit_id = str(body.get("submit_id") or "")[:64]
        if not submit_id:
            abort(400)
        c = db()
        c.execute("BEGIN IMMEDIATE")
        try:
            t = c.execute("SELECT * FROM trials WHERE trial_id = ?", (t["trial_id"],)).fetchone()
            if t["status"] not in ("not_started", "shown"):
                same = t["submit_id"] == submit_id
                lab_db.log_event(c, "duplicate_submit_ignored", p["experiment_id"], p["participant_id"],
                                 t["case_id"], t["trial_order"], body.get("client_time"),
                                 "same submission (retry)" if same else "different submission; first answer kept")
                c.execute("COMMIT")
                return jsonify(ok=True, duplicate=True, next=url_for("ready", token=token))
            flags = t["timing_flag"]
            started_iso, started_epoch = t["started_at"], t["started_epoch_ms"]
            if t["status"] == "not_started":
                # the start call never reached the server; take the start from the submission
                started_iso, started_epoch = body.get("started_iso"), body.get("started_epoch_ms")
                flags = _add_flag(flags, "start_not_recorded")
            if body.get("reloaded"):
                flags = _add_flag(flags, "reloaded")
            if body.get("offline_seen"):
                flags = _add_flag(flags, "offline")
            if body.get("retries"):
                flags = _add_flag(flags, "submit_retry")
            dur = body.get("duration_seconds")
            dur = float(dur) if isinstance(dur, (int, float)) and dur >= 0 else None
            end_epoch = body.get("end_epoch_ms")
            if dur is not None and isinstance(end_epoch, (int, float)) and isinstance(started_epoch, (int, float)):
                if abs((end_epoch - started_epoch) / 1000.0 - dur) > 2.0:
                    flags = _add_flag(flags, "clock_mismatch")
            received = now_iso()
            if kind == "answer":
                q = body.get("qualify")
                if q not in (0, 1):
                    c.execute("ROLLBACK")
                    abort(400)
                declared = (1 if body.get("ai_declared") else 0) if t["treatment"] == 1 else None
                c.execute("""UPDATE trials SET status = 'completed', qualify = ?, answered_at = ?,
                             server_received_at = ?, duration_seconds = ?, timing_method = ?, timing_flag = ?,
                             ai_followed_declared = ?, submit_id = ?, started_at = ?, started_epoch_ms = ?
                             WHERE trial_id = ?""",
                          (q, body.get("answered_iso"), received, dur, body.get("timing_method"), flags,
                           declared, submit_id, started_iso, started_epoch, t["trial_id"]))
                lab_db.log_event(c, "answer_saved", p["experiment_id"], p["participant_id"], t["case_id"],
                                 t["trial_order"], body.get("answered_iso"), f"qualify={q}")
            else:
                it = body.get("issue_type")
                if it not in ISSUE_TYPES or (it in AI_ONLY_ISSUES and t["treatment"] != 1):
                    c.execute("ROLLBACK")
                    abort(400)
                c.execute("""UPDATE trials SET status = ?, issue_type = ?, issue_note = ?, issue_reported_at = ?,
                             server_received_at = ?, elapsed_at_issue_seconds = ?, timing_flag = ?, submit_id = ?,
                             started_at = ?, started_epoch_ms = ? WHERE trial_id = ?""",
                          (it, it, str(body.get("note") or "")[:1000] or None, body.get("answered_iso"), received,
                           dur, flags, submit_id, started_iso, started_epoch, t["trial_id"]))
                lab_db.log_event(c, "issue_saved", p["experiment_id"], p["participant_id"], t["case_id"],
                                 t["trial_order"], body.get("answered_iso"), it)
            c.execute("COMMIT")
        except Exception:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        return jsonify(ok=True, duplicate=False, next=url_for("ready", token=token))

    @app.post("/api/p/<token>/answer")
    def api_answer(token):
        return _finish(token, request.get_json(force=True, silent=True) or {}, "answer")

    @app.post("/api/p/<token>/issue")
    def api_issue(token):
        return _finish(token, request.get_json(force=True, silent=True) or {}, "issue")

    # ================================================================== admin
    @app.route("/admin/setup", methods=["GET", "POST"])
    def admin_setup():
        if app.config["WEB"]:
            return render_template("admin_closed.html"), 403
        if lab_db.get_setting(db(), "admin_password_hash") is not None:
            return redirect(url_for("admin_login"))
        if request.remote_addr not in ("127.0.0.1", "::1"):
            abort(403)
        if request.method == "POST":
            pw, pw2 = request.form.get("password") or "", request.form.get("password2") or ""
            if len(pw) < 6 or pw != pw2:
                flash("密码至少 6 位，且两次输入要一致。")
            else:
                lab_db.set_setting(db(), "admin_password_hash", generate_password_hash(pw))
                session.clear()
                session["admin"] = True
                return redirect(url_for("admin_home"))
        return render_template("admin_setup.html")

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        h = lab_db.get_setting(db(), "admin_password_hash")
        if h is None:
            return redirect(url_for("admin_setup"))
        if request.method == "POST":
            if check_password_hash(h, request.form.get("password") or ""):
                session.clear()
                session["admin"] = True
                nxt = request.args.get("next") or ""
                ok = nxt.startswith("/admin") and "//" not in nxt and "\\" not in nxt
                return redirect(request.script_root + nxt if ok else url_for("admin_home"))
            flash("密码错误。")
        show = DEMO_PASSWORD if app.config["DEMO"] and not app.config["WEB"] else None
        return render_template("admin_login.html", demo_password=show)

    @app.post("/admin/logout")
    def admin_logout():
        session.clear()
        return redirect(url_for("index"))

    @app.route("/admin/password", methods=["GET", "POST"])
    @admin_required
    def admin_password():
        if app.config["WEB"]:
            flash("网站版的管理员密码由服务器环境变量 AGELENS_LAB_ADMIN_PASSWORD 设置，不能在页面上修改。", "error")
            return redirect(url_for("admin_home"))
        if request.method == "POST":
            old = request.form.get("old") or ""
            pw, pw2 = request.form.get("password") or "", request.form.get("password2") or ""
            if not check_password_hash(lab_db.get_setting(db(), "admin_password_hash"), old):
                flash("原密码错误。")
            elif len(pw) < 6 or pw != pw2:
                flash("新密码至少 6 位，且两次输入要一致。")
            else:
                lab_db.set_setting(db(), "admin_password_hash", generate_password_hash(pw))
                flash("密码已修改。")
                return redirect(url_for("admin_home"))
        return render_template("admin_password.html")

    @app.route("/admin")
    @admin_required
    def admin_home():
        c = db()
        counts = {k: c.execute(f"SELECT COUNT(*) FROM {k}").fetchone()[0]
                  for k in ("cvs", "ads", "cases", "experiments", "participants")}
        exps = c.execute("SELECT e.*, (SELECT COUNT(*) FROM participants p WHERE p.experiment_id = e.experiment_id) "
                         "AS n_people FROM experiments e ORDER BY experiment_id DESC").fetchall()
        return render_template("admin_home.html", counts=counts, exps=exps, db_path=app.config["DB"])

    # ---------------------------------------------------------- materials
    @app.route("/admin/materials/<kind>")
    @admin_required
    def admin_materials(kind):
        if kind not in KIND:
            abort(404)
        table, idcol, name = KIND[kind]
        rows = db().execute(f"SELECT {idcol} AS id, title, length(text) AS n, source, updated_at FROM {table} "
                            f"ORDER BY {idcol}").fetchall()
        _, fcv, fad = lab_db.frozen_case_ids(db())
        frozen = fcv if kind == "cv" else fad
        return render_template("admin_materials.html", kind=kind, name=name, idcol=idcol, rows=rows, frozen=frozen)

    def _insert_material(kind, mid, title, text, source):
        table, idcol, name = KIND[kind]
        if not importers.valid_id(mid):
            raise importers.ImportFail(f"编号“{mid}”无效：只能用字母、数字、汉字、_ . -，最长 64 位")
        text = importers.check_text(text)
        if db().execute(f"SELECT 1 FROM {table} WHERE {idcol} = ?", (mid,)).fetchone():
            raise importers.ImportFail(f"编号 {mid} 已存在，未覆盖。如需修改请打开该条目编辑")
        t = now_iso()
        db().execute(f"INSERT INTO {table} ({idcol}, title, text, source, created_at, updated_at) "
                     f"VALUES (?, ?, ?, ?, ?, ?)", (mid, (title or mid).strip()[:200], text, source, t, t))

    @app.post("/admin/materials/<kind>/import")
    @admin_required
    def admin_import(kind):
        if kind not in KIND:
            abort(404)
        table, idcol, name = KIND[kind]
        mode = request.form.get("mode")
        ok, errors = [], []
        if mode == "files":
            for f in request.files.getlist("files"):
                if not f or not f.filename:
                    continue
                mid = importers.id_from_filename(f.filename)
                try:
                    text = importers.extract_file(f.filename, f.read())
                    _insert_material(kind, mid, mid, text, "file:" + os.path.basename(f.filename))
                    ok.append(mid)
                except importers.ImportFail as e:
                    errors.append(f"{f.filename}：{e}")
        elif mode == "paste":
            mid = (request.form.get("id") or "").strip()
            try:
                _insert_material(kind, mid, request.form.get("title") or mid, request.form.get("text") or "", "paste")
                ok.append(mid)
            except importers.ImportFail as e:
                errors.append(str(e))
        elif mode == "csv":
            f = request.files.get("csv")
            try:
                if not f or not f.filename:
                    raise importers.ImportFail("请选择 CSV 文件")
                rows = importers.read_csv(f.read(), [idcol, "title", "text"])
                for line, r in rows:
                    try:
                        _insert_material(kind, r[idcol].strip(), r["title"], r["text"], "csv")
                        ok.append(r[idcol].strip())
                    except importers.ImportFail as e:
                        errors.append(f"第 {line} 行：{e}")
            except importers.ImportFail as e:
                errors.append(str(e))
        else:
            abort(400)
        if ok:
            flash(f"已导入 {len(ok)} 条{name}：" + "、".join(ok[:20]) + ("…" if len(ok) > 20 else ""))
        for e in errors:
            flash("未导入 — " + e, "error")
        if not ok and not errors:
            flash("没有选择任何内容。", "error")
        return redirect(url_for("admin_materials", kind=kind))

    @app.route("/admin/materials/<kind>/<mid>", methods=["GET", "POST"])
    @admin_required
    def admin_material(kind, mid):
        if kind not in KIND:
            abort(404)
        table, idcol, name = KIND[kind]
        row = db().execute(f"SELECT * FROM {table} WHERE {idcol} = ?", (mid,)).fetchone()
        if row is None:
            abort(404)
        _, fcv, fad = lab_db.frozen_case_ids(db())
        frozen = mid in (fcv if kind == "cv" else fad)
        used = db().execute(f"SELECT case_id FROM cases WHERE {idcol} = ? ORDER BY case_id", (mid,)).fetchall()
        if request.method == "POST":
            action = request.form.get("action")
            if frozen:
                flash("该条目已被开始的正式实验使用，已冻结。要修改请用新编号导入一份新版本。", "error")
            elif action == "delete":
                if used:
                    flash("该条目已被配对使用，请先删除相关配对。", "error")
                else:
                    db().execute(f"DELETE FROM {table} WHERE {idcol} = ?", (mid,))
                    flash(f"已删除 {mid}。")
                    return redirect(url_for("admin_materials", kind=kind))
            else:
                try:
                    text = importers.check_text(request.form.get("text") or "")
                    db().execute(f"UPDATE {table} SET title = ?, text = ?, updated_at = ? WHERE {idcol} = ?",
                                 ((request.form.get("title") or mid).strip()[:200], text, now_iso(), mid))
                    flash("已保存修改。")
                except importers.ImportFail as e:
                    flash(str(e), "error")
            return redirect(url_for("admin_material", kind=kind, mid=mid))
        return render_template("admin_material.html", kind=kind, name=name, row=row, mid=mid,
                               frozen=frozen, used=used)

    # ---------------------------------------------------------- cases
    def _insert_case(case_id, cv_id, ad_id, gold, reason):
        c = db()
        if not importers.valid_id(case_id):
            raise importers.ImportFail(f"配对编号“{case_id}”无效")
        if c.execute("SELECT 1 FROM cases WHERE case_id = ?", (case_id,)).fetchone():
            raise importers.ImportFail(f"配对编号 {case_id} 已存在，未覆盖")
        if not c.execute("SELECT 1 FROM cvs WHERE cv_id = ?", (cv_id,)).fetchone():
            raise importers.ImportFail(f"CV {cv_id} 不存在")
        if not c.execute("SELECT 1 FROM ads WHERE ad_id = ?", (ad_id,)).fetchone():
            raise importers.ImportFail(f"广告 {ad_id} 不存在")
        if str(gold).strip() not in ("0", "1"):
            raise importers.ImportFail(f"标准答案 gold_match 只能是 0 或 1（收到“{gold}”）")
        dup = c.execute("SELECT case_id FROM cases WHERE cv_id = ? AND ad_id = ?", (cv_id, ad_id)).fetchone()
        if dup:
            raise importers.ImportFail(f"CV {cv_id} 与广告 {ad_id} 的配对已存在（{dup['case_id']}）")
        t = now_iso()
        c.execute("INSERT INTO cases (case_id, cv_id, ad_id, gold_match, gold_reason, created_at, updated_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)", (case_id, cv_id, ad_id, int(str(gold).strip()),
                                                   (reason or "").strip() or None, t, t))

    def _next_case_id():
        n = db().execute("SELECT COUNT(*) FROM cases").fetchone()[0] + 1
        while db().execute("SELECT 1 FROM cases WHERE case_id = ?", ("C%04d" % n,)).fetchone():
            n += 1
        return "C%04d" % n

    @app.route("/admin/cases", methods=["GET", "POST"])
    @admin_required
    def admin_cases():
        c = db()
        if request.method == "POST":
            mode = request.form.get("mode")
            ok, errors = [], []
            if mode == "single":
                cid = (request.form.get("case_id") or "").strip() or _next_case_id()
                try:
                    if request.form.get("gold_match") not in ("0", "1"):
                        raise importers.ImportFail("必须人工选择标准答案：1 = 匹配 或 0 = 不匹配")
                    _insert_case(cid, request.form.get("cv_id") or "", request.form.get("ad_id") or "",
                                 request.form.get("gold_match"), request.form.get("gold_reason"))
                    ok.append(cid)
                except importers.ImportFail as e:
                    errors.append(str(e))
            elif mode == "csv":
                f = request.files.get("csv")
                try:
                    if not f or not f.filename:
                        raise importers.ImportFail("请选择 CSV 文件")
                    rows = importers.read_csv(f.read(), ["case_id", "cv_id", "ad_id", "gold_match", "gold_reason"])
                    for line, r in rows:
                        try:
                            _insert_case(r["case_id"].strip(), r["cv_id"].strip(), r["ad_id"].strip(),
                                         r["gold_match"], r["gold_reason"])
                            ok.append(r["case_id"].strip())
                        except importers.ImportFail as e:
                            errors.append(f"第 {line} 行：{e}")
                except importers.ImportFail as e:
                    errors.append(str(e))
            if ok:
                flash(f"已建立 {len(ok)} 道配对：" + "、".join(ok[:20]) + ("…" if len(ok) > 20 else ""))
            for e in errors:
                flash("未导入 — " + e, "error")
            return redirect(url_for("admin_cases"))
        rows = c.execute("SELECT k.*, v.title AS cv_title, a.title AS ad_title FROM cases k "
                         "JOIN cvs v USING (cv_id) JOIN ads a USING (ad_id) ORDER BY case_id").fetchall()
        fcase, _, _ = lab_db.frozen_case_ids(c)
        cvs = c.execute("SELECT cv_id, title FROM cvs ORDER BY cv_id").fetchall()
        ads = c.execute("SELECT ad_id, title FROM ads ORDER BY ad_id").fetchall()
        return render_template("admin_cases.html", rows=rows, cvs=cvs, ads=ads, frozen=fcase,
                               next_id=_next_case_id())

    @app.route("/admin/cases/<cid>", methods=["GET", "POST"])
    @admin_required
    def admin_case(cid):
        c = db()
        row = c.execute("SELECT * FROM cases WHERE case_id = ?", (cid,)).fetchone()
        if row is None:
            abort(404)
        fcase, _, _ = lab_db.frozen_case_ids(c)
        frozen = cid in fcase
        if request.method == "POST":
            if frozen:
                flash("该配对已被开始的正式实验使用，已冻结。要修改请新建一个配对编号。", "error")
            elif request.form.get("action") == "delete":
                in_draft = c.execute("SELECT experiment_id FROM experiment_cases WHERE case_id = ?", (cid,)).fetchall()
                if in_draft:
                    flash("该配对已被草稿实验选中，请先在实验中取消选择。", "error")
                else:
                    c.execute("DELETE FROM cases WHERE case_id = ?", (cid,))
                    flash(f"已删除配对 {cid}。")
                    return redirect(url_for("admin_cases"))
            else:
                g_ = request.form.get("gold_match")
                if g_ not in ("0", "1"):
                    flash("标准答案只能是 0 或 1。", "error")
                else:
                    c.execute("UPDATE cases SET gold_match = ?, gold_reason = ?, updated_at = ? WHERE case_id = ?",
                              (int(g_), (request.form.get("gold_reason") or "").strip() or None, now_iso(), cid))
                    flash("已保存。")
            return redirect(url_for("admin_case", cid=cid))
        cv = c.execute("SELECT * FROM cvs WHERE cv_id = ?", (row["cv_id"],)).fetchone()
        ad = c.execute("SELECT * FROM ads WHERE ad_id = ?", (row["ad_id"],)).fetchone()
        return render_template("admin_case.html", row=row, cv=cv, ad=ad, frozen=frozen)

    # ---------------------------------------------------------- experiments
    @app.post("/admin/experiments/new")
    @admin_required
    def admin_exp_new():
        t = now_iso()
        cur = db().execute("INSERT INTO experiments (name, criteria, n_trials, ai_url, ai_steps, created_at) "
                           "VALUES (?, ?, 8, ?, ?, ?)", ("新实验 " + t[:10], "", DEFAULT_AI_URL, DEFAULT_AI_STEPS, t))
        return redirect(url_for("admin_exp", eid=cur.lastrowid))

    def _exp_problems(c, exp, selected):
        probs = []
        n = exp["n_trials"]
        if not exp["name"].strip():
            probs.append("请填写实验名称。")
        if not exp["criteria"].strip():
            probs.append("请填写向测试者展示的匹配判定标准。")
        if n < 2 or n % 2:
            probs.append("每人题数 N 必须是大于或等于 2 的偶数。")
        bank = c.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        if bank < n:
            probs.append(f"题库只有 {bank} 道配对，不足 N = {n}，请补充题目。")
        if len(selected) != n:
            probs.append(f"已选 {len(selected)} 道配对，需要恰好 N = {n} 道。")
        pairs = [(r["cv_id"], r["ad_id"]) for r in selected]
        if len(set(pairs)) != len(pairs):
            probs.append("所选配对中有重复的 CV–广告组合。")
        if not (exp["ai_url"].startswith("https://") or exp["ai_url"].startswith("http://")):
            probs.append("AI 网址必须以 http:// 或 https:// 开头。")
        if exp["status"] == "draft":
            other = c.execute("SELECT experiment_id FROM experiments WHERE status = 'active' AND experiment_id != ?",
                              (exp["experiment_id"],)).fetchone()
            if other:
                probs.append(f"实验 #{other['experiment_id']} 正在进行，同一时间只能进行一个实验，请先结束它。")
        return probs

    def _selected(c, eid):
        return c.execute("SELECT ec.case_id, ec.position, COALESCE(ec.cv_id, k.cv_id) AS cv_id, "
                         "COALESCE(ec.ad_id, k.ad_id) AS ad_id, COALESCE(ec.gold_match, k.gold_match) AS gold_match "
                         "FROM experiment_cases ec LEFT JOIN cases k USING (case_id) "
                         "WHERE ec.experiment_id = ? ORDER BY ec.position", (eid,)).fetchall()

    @app.route("/admin/experiments/<int:eid>", methods=["GET", "POST"])
    @admin_required
    def admin_exp(eid):
        c = db()
        exp = c.execute("SELECT * FROM experiments WHERE experiment_id = ?", (eid,)).fetchone()
        if exp is None:
            abort(404)
        if request.method == "POST":
            action = request.form.get("action")
            if exp["status"] != "draft" and action not in ("close", "new_version"):
                flash("实验已开始，设置和题目已冻结。如需修改，请“复制为新版本”。", "error")
                return redirect(url_for("admin_exp", eid=eid))
            if action == "save":
                try:
                    n = int(request.form.get("n_trials") or 0)
                except ValueError:
                    n = 0
                c.execute("UPDATE experiments SET name = ?, criteria = ?, n_trials = ?, ai_url = ?, ai_steps = ? "
                          "WHERE experiment_id = ?",
                          ((request.form.get("name") or "").strip()[:200], (request.form.get("criteria") or "").strip(),
                           n, (request.form.get("ai_url") or "").strip() or DEFAULT_AI_URL,
                           (request.form.get("ai_steps") or "").strip(), eid))
                ids = request.form.getlist("case_ids")
                existing = {r["case_id"] for r in c.execute("SELECT case_id FROM cases")}
                ids = [i for i in dict.fromkeys(ids) if i in existing]
                c.execute("DELETE FROM experiment_cases WHERE experiment_id = ?", (eid,))
                for pos, cid in enumerate(ids, start=1):
                    c.execute("INSERT INTO experiment_cases (experiment_id, case_id, position) VALUES (?, ?, ?)",
                              (eid, cid, pos))
                flash("已保存设置。")
                if n < 2 or n % 2:
                    flash("N 必须是大于或等于 2 的偶数。", "error")
            elif action == "draw":
                n = exp["n_trials"]
                pool = [r["case_id"] for r in c.execute("SELECT case_id FROM cases ORDER BY case_id")]
                if n < 2 or n % 2:
                    flash("请先把 N 设为大于或等于 2 的偶数并保存。", "error")
                elif len(pool) < n:
                    flash(f"题库只有 {len(pool)} 道配对，不足 N = {n}。", "error")
                else:
                    pick = random.SystemRandom().sample(pool, n)
                    pick.sort()
                    c.execute("DELETE FROM experiment_cases WHERE experiment_id = ?", (eid,))
                    for pos, cid in enumerate(pick, start=1):
                        c.execute("INSERT INTO experiment_cases (experiment_id, case_id, position) VALUES (?, ?, ?)",
                                  (eid, cid, pos))
                    flash(f"已随机抽取 {n} 道配对并勾选，请检查后再开始实验。可以手动调整后保存。")
            elif action == "start":
                c.execute("BEGIN IMMEDIATE")
                try:
                    exp = c.execute("SELECT * FROM experiments WHERE experiment_id = ?", (eid,)).fetchone()
                    sel = _selected(c, eid)
                    probs = _exp_problems(c, exp, sel)
                    if request.form.get("confirm") != "1":
                        probs.append("请勾选确认：开始后材料、配对、标准答案和设置都将冻结。")
                    if probs:
                        c.execute("ROLLBACK")
                        for p_ in probs:
                            flash(p_, "error")
                        return redirect(url_for("admin_exp", eid=eid))
                    snap = []
                    for r in sel:
                        k = c.execute("SELECT k.*, v.title AS cv_title, v.text AS cv_text, a.title AS ad_title, "
                                      "a.text AS ad_text FROM cases k JOIN cvs v USING (cv_id) JOIN ads a USING (ad_id) "
                                      "WHERE case_id = ?", (r["case_id"],)).fetchone()
                        c.execute("""UPDATE experiment_cases SET cv_id = ?, ad_id = ?, cv_title = ?, cv_text = ?,
                                     ad_title = ?, ad_text = ?, gold_match = ?, gold_reason = ?
                                     WHERE experiment_id = ? AND case_id = ?""",
                                  (k["cv_id"], k["ad_id"], k["cv_title"], k["cv_text"], k["ad_title"], k["ad_text"],
                                   k["gold_match"], k["gold_reason"], eid, k["case_id"]))
                        snap.append([k["case_id"], k["cv_id"], k["ad_id"], k["cv_text"], k["ad_text"],
                                     k["gold_match"], exp["criteria"], exp["n_trials"], exp["ai_steps"]])
                    digest = hashlib.sha256(json.dumps(snap, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]
                    seed = (request.form.get("seed") or "").strip()[:64] or secrets.token_hex(8)
                    c.execute("UPDATE experiments SET status = 'active', started_at = ?, random_seed = ?, "
                              "dataset_version = ? WHERE experiment_id = ?",
                              (now_iso(), seed, f"ds-{eid}-{digest}", eid))
                    c.execute("COMMIT")
                    flash("正式实验已开始。材料、配对、标准答案和设置已冻结。")
                except Exception:
                    if c.in_transaction:
                        c.execute("ROLLBACK")
                    raise
            elif action == "close":
                if exp["status"] == "active":
                    c.execute("UPDATE experiments SET status = 'closed', closed_at = ? WHERE experiment_id = ?",
                              (now_iso(), eid))
                    flash("实验已结束，测试者不能再加入或继续。数据保留，可继续导出。")
            elif action == "new_version":
                t = now_iso()
                cur = c.execute("INSERT INTO experiments (name, criteria, n_trials, ai_url, ai_steps, parent_id, created_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)", (exp["name"] + "（新版本）", exp["criteria"],
                                                                 exp["n_trials"], exp["ai_url"], exp["ai_steps"], eid, t))
                for r in c.execute("SELECT case_id, position FROM experiment_cases WHERE experiment_id = ? "
                                   "ORDER BY position", (eid,)).fetchall():
                    if c.execute("SELECT 1 FROM cases WHERE case_id = ?", (r["case_id"],)).fetchone():
                        c.execute("INSERT INTO experiment_cases (experiment_id, case_id, position) VALUES (?, ?, ?)",
                                  (cur.lastrowid, r["case_id"], r["position"]))
                flash(f"已复制为新的草稿实验 #{cur.lastrowid}，原实验和作答记录不变。")
                return redirect(url_for("admin_exp", eid=cur.lastrowid))
            elif action == "delete_draft" and exp["status"] == "draft":
                c.execute("DELETE FROM experiment_cases WHERE experiment_id = ?", (eid,))
                c.execute("DELETE FROM experiments WHERE experiment_id = ?", (eid,))
                flash("已删除草稿实验。")
                return redirect(url_for("admin_home"))
            return redirect(url_for("admin_exp", eid=eid))

        sel = _selected(c, eid)
        selected_ids = {r["case_id"] for r in sel}
        bank = c.execute("SELECT k.*, v.title AS cv_title, a.title AS ad_title FROM cases k "
                         "JOIN cvs v USING (cv_id) JOIN ads a USING (ad_id) ORDER BY case_id").fetchall()
        problems = _exp_problems(c, exp, sel) if exp["status"] == "draft" else []
        people, long, summary, issues = [], [], [], []
        if exp["status"] != "draft":
            people = c.execute("""SELECT p.*,
                   (SELECT COUNT(*) FROM trials t WHERE t.participant_id = p.participant_id) AS n_total,
                   (SELECT COUNT(*) FROM trials t WHERE t.participant_id = p.participant_id AND t.status = 'completed') AS n_done,
                   (SELECT COUNT(*) FROM trials t WHERE t.participant_id = p.participant_id
                        AND t.status NOT IN ('completed', 'not_started', 'shown')) AS n_issue,
                   (SELECT COUNT(*) FROM trials t WHERE t.participant_id = p.participant_id AND t.timing_flag != '') AS n_flag
                   FROM participants p WHERE experiment_id = ? ORDER BY participant_id""", (eid,)).fetchall()
            long = exporter.long_rows(c, eid)
            summary = [r for r in exporter.summary_rows(long) if r["level"] == "by_condition"]
            issues = [r for r in long if r["status"] not in ("completed", "not_started") or r["timing_flag"]]
        return render_template("admin_exp.html", exp=exp, sel=sel, selected_ids=selected_ids, bank=bank,
                               problems=problems, people=people, summary=summary, issues=issues,
                               status_text=exporter.STATUS_TEXT)

    def _csv_response(data, filename):
        return Response(data, mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename={filename}"})

    @app.route("/admin/experiments/<int:eid>/export/<what>.csv")
    @admin_required
    def admin_export(eid, what):
        c = db()
        exp = c.execute("SELECT * FROM experiments WHERE experiment_id = ?", (eid,)).fetchone()
        if exp is None:
            abort(404)
        prefix = ("DEMO_" if app.config["DEMO"] else "") + f"exp{eid}_"
        if what == "trials_long":
            return _csv_response(exporter.to_csv(exporter.LONG_COLUMNS, exporter.long_rows(c, eid)),
                                 prefix + "trials_long.csv")
        if what == "events":
            return _csv_response(exporter.to_csv(exporter.EVENT_COLUMNS, exporter.event_rows(c, eid)),
                                 prefix + "events.csv")
        if what == "summary":
            return _csv_response(exporter.to_csv(exporter.SUMMARY_COLUMNS,
                                                 exporter.summary_rows(exporter.long_rows(c, eid))),
                                 prefix + "summary.csv")
        if what == "dictionary":
            return _csv_response(exporter.to_csv(["table", "field", "meaning", "coding", "empty"],
                                                 exporter.dictionary_rows()), "data_dictionary.csv")
        abort(404)

    return app


def _add_flag(flags, flag):
    parts = [f for f in (flags or "").split(";") if f]
    if flag not in parts:
        parts.append(flag)
    return ";".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description="AgeLens CV–招聘广告匹配实验")
    ap.add_argument("--demo", action="store_true", help="使用独立的演示数据库 data/demo.db")
    ap.add_argument("--db", help="数据库文件路径（默认 data/agelens_lab.db）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=None, help="端口（默认正式 5000，演示 5001）")
    ap.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = ap.parse_args(argv)
    if args.port is None:
        args.port = 5001 if args.demo else 5000
    db_path = args.db or os.path.join(BASE, "data", "demo.db" if args.demo else "agelens_lab.db")
    if args.demo:
        import demo_data
        demo_data.ensure(db_path)
    if not args.demo:
        import bank_loader
        print(bank_loader.load(db_path))
    app = create_app(db_path, demo=args.demo)
    print(f"数据库：{db_path}")
    print(f"请在浏览器打开 http://{args.host}:{args.port}/   （管理员入口 /admin）")
    if args.demo:
        print(f"演示模式：管理员密码 {DEMO_PASSWORD}")
    print("关闭本窗口即停止服务；已保存的数据不会丢失。")
    if args.open:
        import threading
        import webbrowser
        threading.Timer(1.5, webbrowser.open, (f"http://{args.host}:{args.port}/",)).start()
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    sys.exit(main())
