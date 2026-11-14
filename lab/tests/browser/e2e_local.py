"""Browser acceptance test (local simulation). Needs Playwright with Chromium.

Starts the app on a copy of the demo database, blocks every request that is not
localhost (so the no-AI path is shown to work offline), replaces the AgeLens site
with a local stand-in page, and checks timing, reload, copy, popup reuse, double
click, issue reports, network retries, export and restart.

usage: python tests/browser/e2e_local.py <work dir>
"""
import csv
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORK = sys.argv[1]
PORT = 5077
BASE = f"http://127.0.0.1:{PORT}"
DB = os.path.join(WORK, "e2e.db")
PY = os.path.join(ROOT, ".venv", "bin", "python") if os.name != "nt" else os.path.join(ROOT, ".venv", "Scripts", "python.exe")
results = []


def check(name, ok, info=""):
    results.append((name, bool(ok), info))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)


def start_server():
    p = subprocess.Popen([PY, os.path.join(ROOT, "lab_app.py"), "--demo", "--db", DB, "--port", str(PORT)],
                         cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            urllib.request.urlopen(BASE + "/", timeout=1)
            return p
        except Exception:
            time.sleep(0.1)
    raise SystemExit("server did not start")


def q(sql, *a):
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    r = c.execute(sql, a).fetchall()
    c.close()
    return r


def main():
    os.makedirs(WORK, exist_ok=True)
    for f in os.listdir(WORK):
        if f.startswith("e2e.db"):
            os.remove(os.path.join(WORK, f))
    server = start_server()
    external = []

    def route(r):
        url = r.request.url
        if url.startswith(BASE):
            return r.continue_()
        if url.startswith("https://agelens-sepol425.onrender.com"):
            return r.fulfill(status=200, content_type="text/html",
                             body="<html><body><h1>AgeLens stand-in</h1><textarea></textarea></body></html>")
        external.append(url)
        return r.abort()

    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            # ---------------------------------------------------------- admin starts the demo experiment
            adm = br.new_context()
            adm.route("**/*", route)
            a = adm.new_page()
            a.goto(BASE + "/admin/login")
            a.fill("#pw", "demo1234")
            a.click("button[type=submit]")
            a.goto(BASE + "/admin/experiments/1")
            a.fill("#seed", "e2e-seed")
            a.check("input[name=confirm]")
            a.click("button[value=start]")
            check("admin starts experiment (N=8)", "正式实验已开始" in a.content())

            # ---------------------------------------------------------- participant 1
            ctx = br.new_context(permissions=["clipboard-read", "clipboard-write"])
            ctx.route("**/*", route)
            p = ctx.new_page()
            p.on("dialog", lambda d: d.accept())
            p.goto(BASE + "/")
            p.fill("#name", "测试者甲")
            p.click("button.primary")
            check("participant id shown", "测试者 001" in p.content())
            with ctx.expect_page() as pop_info:
                p.click("#prep-open")
            popup = pop_info.value
            popup.wait_for_load_state()
            check("prep window opens AgeLens url without materials", "agelens-sepol425" in popup.url and "演示" not in popup.content(), popup.url)
            p.check("input[name=confirm]")
            p.click("button.primary[type=submit]")
            trials = q("SELECT t.*, ec.cv_text, ec.ad_text FROM trials t JOIN experiment_cases ec "
                       "ON ec.experiment_id = t.experiment_id AND ec.case_id = t.case_id WHERE participant_id = 1 ORDER BY trial_order")
            check("8 trials, 4 AI", len(trials) == 8 and sum(t["treatment"] for t in trials) == 4)
            check("nothing started before the trial page", all(t["started_at"] is None for t in trials))

            def open_trial(order):
                p.wait_for_selector("#go")
                t_go = time.time()
                p.click("#go")
                p.wait_for_selector(".progress")
                assert f"第 {order} / 8 题" in p.inner_text(".progress")
                for _ in range(50):     # wait via Playwright so the request routes keep being served
                    if q("SELECT status FROM trials WHERE participant_id=1 AND trial_order=?", order)[0]["status"] == "shown":
                        break
                    p.wait_for_timeout(50)
                return t_go

            ai_done = noai_done = retry_done = False
            for t in trials:
                o = t["trial_order"]
                p.wait_for_timeout(1200)          # ready page pause: must not count
                t_open = open_trial(o)            # just before clicking "开始"; display comes slightly later
                cv_shown = p.inner_text("#cv-text")
                check(f"trial {o} shows the CV and ad", t["cv_text"].strip()[:30] in cv_shown and p.inner_text("#ad-text").strip()[:20] in t["ad_text"])
                has_tools = p.locator("#open-ai").count() == 1
                check(f"trial {o} tools match treatment={t['treatment']}", has_tools == bool(t["treatment"]))
                if t["treatment"] and not ai_done:
                    ai_done = True
                    for which, expect in (("cv", t["cv_text"]), ("ad", t["ad_text"]),
                                          ("all", "【CV】\n" + t["cv_text"] + "\n\n【招聘广告】\n" + t["ad_text"])):
                        p.click(f"[data-copy={which}]")
                        p.wait_for_function("document.getElementById('copy-msg').textContent.length > 0")
                        clip = p.evaluate("navigator.clipboard.readText()")
                        check(f"copy {which} is the exact original text", clip == expect, f"{len(clip)} vs {len(expect)}")
                    p.click("#open-ai")
                    p.wait_for_timeout(300)
                    check("open AgeLens reuses the prepared window", len(ctx.pages) == 2)
                    popup.bring_to_front()
                    popup.wait_for_timeout(3000)          # reading AgeLens in the other window
                    p.bring_to_front()
                    t_click = time.time()
                    p.click(".answer.yes")
                    p.wait_for_selector("#go")
                    r = q("SELECT * FROM trials WHERE participant_id=1 AND trial_order=?", o)[0]
                    wall = t_click - t_open
                    check("AI trial: time keeps running while in AgeLens window (incl. copying)",
                          3.0 <= r["duration_seconds"] <= wall,
                          f"saved {r['duration_seconds']} s, measured by test {wall:.3f} s")
                    check("AI trial: copy/open flags and declaration saved",
                          (r["cv_copy_clicked"], r["ad_copy_clicked"], r["all_copy_clicked"], r["ai_open_clicked"], r["ai_followed_declared"]) == (1, 1, 1, 1, 1))
                    check("ready page pause (1.2 s) not counted", r["duration_seconds"] <= wall)
                    ev = [e["event"] for e in q("SELECT event FROM events WHERE participant_id=1 AND trial_order=?", o)]
                    check("window switch logged as event", "window_blur" in ev or "page_hidden" in ev, ",".join(sorted(set(ev))))
                elif not t["treatment"] and not noai_done:
                    noai_done = True
                    p.wait_for_timeout(1000)
                    p.reload()                         # refresh after the start
                    p.wait_for_selector(".progress")
                    check("reload stays on the same trial", f"第 {o} / 8 题" in p.inner_text(".progress"))
                    p.wait_for_timeout(1000)
                    p.dblclick(".answer.no")           # double click
                    p.wait_for_selector("#go")
                    r = q("SELECT * FROM trials WHERE participant_id=1 AND trial_order=?", o)[0]
                    check("reload does not reset timing", r["duration_seconds"] >= 2.0, r["duration_seconds"])
                    check("reload flagged", "reloaded" in r["timing_flag"] and r["timing_method"] == "wallclock_after_reload", r["timing_flag"])
                    check("double click: one answer", r["qualify"] == 0 and r["ai_followed_declared"] is None)
                    n_saved = q("SELECT COUNT(*) n FROM events WHERE participant_id=1 AND trial_order=? AND event='answer_saved'", o)[0]["n"]
                    check("double click: answer saved once", n_saved == 1, n_saved)
                elif o == 8:
                    if t["treatment"]:
                        p.click("#ai-ambiguous")       # confirm() accepted by the handler
                    else:
                        p.click("#report")
                        p.check("input[value=display_error]")
                        p.fill("#issue-note", "字体显示不全（测试）")
                        p.click("#issue-form button[type=submit]")
                    p.wait_for_url("**/done")
                    r = q("SELECT * FROM trials WHERE participant_id=1 AND trial_order=8")[0]
                    check("issue report: qualify empty, time kept, status set",
                          r["qualify"] is None and r["status"] in ("ai_ambiguous", "display_error") and r["elapsed_at_issue_seconds"] > 0,
                          f"{r['status']} {r['elapsed_at_issue_seconds']}")
                else:
                    if not retry_done:
                        retry_done = True
                        # simulate a network failure on the first two submissions
                        fails = {"n": 0}

                        def flaky(r):
                            if fails["n"] < 2:
                                fails["n"] += 1
                                return r.abort()
                            return r.continue_()
                        p.route("**/api/p/*/answer", flaky)
                        p.click(".answer.yes")
                        p.wait_for_selector("#go", timeout=15000)
                        p.unroute("**/api/p/*/answer")
                        r = q("SELECT * FROM trials WHERE participant_id=1 AND trial_order=?", o)[0]
                        check("network retry: saved once, flagged", r["qualify"] == 1 and "submit_retry" in r["timing_flag"], r["timing_flag"])
                    else:
                        p.click(".answer.yes")
                        p.wait_for_selector("#go")
            check("network retry test ran", retry_done)
            p.wait_for_url("**/done")
            check("finish page shown", "测试已完成" in p.content())
            p.goto(BASE + "/p/" + q("SELECT token FROM participants WHERE participant_id=1")[0]["token"] + "/trial")
            check("after finishing, the trial page cannot be redone", "/done" in p.url)

            # ---------------------------------------------------------- participant 2 (complementary)
            ctx2 = br.new_context()
            ctx2.route("**/*", route)
            p2 = ctx2.new_page()
            p2.on("dialog", lambda d: d.accept())
            p2.goto(BASE + "/")
            p2.fill("#name", "测试者乙")
            p2.click("button.primary")
            p2.check("input[name=confirm]")
            p2.click("button.primary[type=submit]")
            for i in range(8):
                p2.click("#go")
                p2.wait_for_selector(".answer.no")
                p2.wait_for_timeout(200)
                p2.click(".answer.no")
            p2.wait_for_url("**/done")
            t1 = {r["case_id"]: r["treatment"] for r in q("SELECT * FROM trials WHERE participant_id=1")}
            t2 = {r["case_id"]: r["treatment"] for r in q("SELECT * FROM trials WHERE participant_id=2")}
            check("two participants complementary", set(t1) == set(t2) and all(t1[c] + t2[c] == 1 for c in t1))
            o1 = [r["case_id"] for r in q("SELECT case_id FROM trials WHERE participant_id=1 ORDER BY trial_order")]
            o2 = [r["case_id"] for r in q("SELECT case_id FROM trials WHERE participant_id=2 ORDER BY trial_order")]
            check("orders differ", o1 != o2)

            # ---------------------------------------------------------- export via the admin page
            with a.expect_download() as d:
                a.goto(BASE + "/admin/experiments/1")
                a.click("text=主表（每人每题一行）")
            path = d.value.path()
            raw = open(path, "rb").read()
            rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
            check("export has BOM and 16 rows", raw.startswith(b"\xef\xbb\xbf") and len(rows) == 16, len(rows))
            ok = all((x["correct"] == "" if x["qualify"] == "" else x["correct"] == str(int(x["qualify"] == x["gold_match"])))
                     for x in rows)
            check("correct = (qualify == gold_match), blank if unanswered", ok)
            shutil.copy(path, os.path.join(WORK, "DEMO_exp1_trials_long.csv"))
            for what in ("events", "summary", "dictionary"):
                with a.expect_download() as d:
                    a.click({"events": "text=事件日志", "summary": "text=描述统计汇总", "dictionary": "text=字段说明"}[what])
                shutil.copy(d.value.path(), os.path.join(WORK, f"DEMO_exp1_{what}.csv"))
            check("participant pages made no external requests", not external, ";".join(external[:3]))
            br.close()
    finally:
        server.terminate()
        server.wait()

    # ---------------------------------------------------------- restart
    before = q("SELECT COUNT(*) n FROM trials WHERE status='completed'")[0]["n"]
    server = start_server()
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            pg = br.new_page()
            pg.goto(BASE + "/admin/login")
            pg.fill("#pw", "demo1234")
            pg.click("button[type=submit]")
            pg.goto(BASE + "/admin/experiments/1")
            check("after restart: data still there", "测试者乙" in pg.content() and before >= 14, before)
            br.close()
    finally:
        server.terminate()
        server.wait()
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
