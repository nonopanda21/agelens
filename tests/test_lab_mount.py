"""The matching experiment (lab/) served by the site under /lab/: routing, prefix-aware links, the closed
admin desk, a password from the environment, and one participant answer through the real HTTP server.
The lab's own acceptance tests are in lab/tests/."""
import http.cookiejar
import json
import os
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request

_tmp = tempfile.mkdtemp()
os.environ.setdefault("AGELENS_DB", os.path.join(_tmp, "t.db"))
os.environ["AGELENS_LAB_DB"] = os.path.join(_tmp, "lab_web.db")

from http.server import ThreadingHTTPServer  # noqa: E402
from backend import db, lab_mount, server  # noqa: E402

PW = "lab-admin-pass-for-tests"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class LabMount(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["AGELENS_LAB_ADMIN_PASSWORD"] = PW
        lab_mount._app = None
        db.init_schema()
        server.load_routes()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        os.environ.pop("AGELENS_LAB_ADMIN_PASSWORD", None)
        lab_mount._app = None

    def client(self, follow=True):
        jar = http.cookiejar.CookieJar()
        hs = [urllib.request.HTTPCookieProcessor(jar)] + ([] if follow else [NoRedirect()])
        return urllib.request.build_opener(*hs), jar

    def go(self, op, method, path, data=None, json_body=None):
        body, headers = None, {}
        if json_body is not None:
            body, headers = json.dumps(json_body).encode(), {"Content-Type": "application/json"}
        elif data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode()
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
        req = urllib.request.Request(self.base + path, body, headers, method=method)
        try:
            r = op.open(req)
            return r.status, r.read().decode("utf-8"), r
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), e

    def test_routing_and_prefix(self):
        op, _ = self.client(follow=False)
        s, _, r = self.go(op, "GET", "/lab")
        self.assertEqual((s, r.headers["Location"]), (301, "/lab/"))
        op, _ = self.client()
        s, page, r = self.go(op, "GET", "/lab/")
        self.assertEqual(s, 200)
        self.assertNotIn("demo-banner", page)                               # participants see no demo or data warning
        self.assertIn("请使用化名", page)
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        for href in re.findall(r'(?:href|src|action)="([^"]+)"', page):
            if href.startswith("/"):
                self.assertTrue(href.startswith("/lab/"), href)
        self.assertEqual(self.go(op, "GET", "/lab/static/trial.js")[0], 200)
        self.assertEqual(self.go(op, "GET", "/api/health")[0], 200)     # the site itself still works
        self.assertEqual(self.go(op, "GET", "/")[0], 200)

    def test_separate_test_site_flags(self):
        op, _ = self.client(follow=False)
        try:
            os.environ["AGELENS_LAB_URL"] = "https://lab.example.org/"   # main site: the test lives elsewhere
            s, _, r = self.go(op, "GET", "/lab/p/abc/intro?x=1")
            self.assertEqual((s, r.headers["Location"]), (302, "https://lab.example.org/lab/p/abc/intro?x=1"))
            self.assertEqual(self.go(op, "GET", "/")[0], 200)                # the site itself is unchanged
            os.environ.pop("AGELENS_LAB_URL")
            os.environ["AGELENS_LAB_ONLY"] = "1"                              # test site: its address opens the test
            s, _, r = self.go(op, "GET", "/")
            self.assertEqual((s, r.headers["Location"]), (302, "/lab/"))
            self.assertEqual(self.go(op, "GET", "/lab/")[0], 200)
        finally:
            os.environ.pop("AGELENS_LAB_URL", None)
            os.environ.pop("AGELENS_LAB_ONLY", None)

    def test_embedded_agelens_on_an_ai_trial(self):
        """An AI trial on the site shows AgeLens's own check (rules only here: no model is connected in tests)."""
        saved = {k: os.environ.pop(k) for k in ("AGELENS_LLM_PROVIDER", "OPENAI_API_KEY", "ANTHROPIC_API_KEY") if k in os.environ}
        try:
            p, _ = self.client()
            s, page, r = self.go(p, "POST", "/lab/join", {"name": "化名乙"})
            token = re.search(r"/lab/p/([\w-]+)/intro", r.url).group(1)
            self.go(p, "POST", f"/lab/p/{token}/begin", {"confirm": "1"})
            for order in range(1, 9):
                s, page, _ = self.go(p, "GET", f"/lab/p/{token}/trial")
                data = json.loads(re.search(r'<script id="trial-data" type="application/json">(.*?)</script>', page, re.S).group(1))
                self.assertEqual(data["trial_order"], order)
                self.go(p, "POST", data["api_base"] + "/start", json_body={"trial_order": order, "client_epoch_ms": 1000 + order, "client_iso": "x"})
                if data["ai_embedded"]:
                    self.assertIn('id="ai-panel"', page)
                    self.assertIsNone(data["ai_url"])
                    s, out, _ = self.go(p, "POST", data["api_base"] + "/ai", json_body={"trial_order": order})
                    self.assertEqual(s, 200, out)
                    j = json.loads(out)
                    self.assertTrue(j["ok"])
                    self.assertTrue(j["output"]["summary"])
                    self.assertIn("AgeLens 从 CV 中读到：年龄", j["output"]["note"])
                    self.assertNotIn("gold", out)
                    break
                self.go(p, "POST", data["api_base"] + "/answer", json_body={"trial_order": order, "qualify": 1, "submit_id": f"e{order}", "duration_seconds": 3.0})
            else:
                self.fail("no AI trial among the 8")
        finally:
            os.environ.update(saved)

    def test_admin_password_from_env_and_flow(self):
        op, jar = self.client()
        s, page, _ = self.go(op, "GET", "/lab/admin")
        self.assertIn("管理员登录", page)
        self.assertNotIn("demo1234", page)
        s, page, _ = self.go(op, "POST", "/lab/admin/login", {"password": "demo1234"})
        self.assertIn("密码错误", page)
        s, page, r = self.go(op, "POST", "/lab/admin/login?next=/admin/experiments/1", {"password": PW})
        self.assertEqual(s, 200)
        self.assertTrue(r.url.endswith("/lab/admin/experiments/1"), r.url)
        self.assertTrue(all(c.path == "/lab" for c in jar if c.name.startswith("agelens_lab")))
        self.assertIn('/#/seeker', page)                                   # AI link points at this site
        self.assertIn("进行中", page)                                       # the site version starts the demo at once
        self.assertIn("立即导出", page)                                     # the admin is told to export after each session
        # participant
        p, _ = self.client()
        s, page, r = self.go(p, "POST", "/lab/join", {"name": "化名甲"})
        token = re.search(r"/lab/p/([\w-]+)/intro", r.url).group(1)
        s, page, r = self.go(p, "POST", f"/lab/p/{token}/begin", {"confirm": "1"})
        self.assertIn("开始第 1 题", page)
        s, page, _ = self.go(p, "GET", f"/lab/p/{token}/trial")
        data = json.loads(re.search(r'<script id="trial-data" type="application/json">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(data["api_base"], f"/lab/api/p/{token}")
        self.assertNotIn("gold", page)
        s, out, _ = self.go(p, "POST", data["api_base"] + "/start", json_body={"trial_order": 1, "client_epoch_ms": 1000, "client_iso": "x"})
        self.assertEqual(s, 200)
        s, out, _ = self.go(p, "POST", data["api_base"] + "/answer", json_body={"trial_order": 1, "qualify": 1, "submit_id": "m1", "duration_seconds": 4.2})
        self.assertEqual(json.loads(out)["next"], f"/lab/p/{token}/next")
        s, csv_text, r = self.go(op, "GET", "/lab/admin/experiments/1/export/trials_long.csv")
        self.assertEqual(s, 200)
        self.assertTrue(csv_text.startswith("﻿participant_id,qualify,treatment"))
        self.assertIn("化名甲", csv_text)
        # a participant cannot open the admin desk
        s, page, _ = self.go(p, "GET", "/lab/admin/experiments/1/export/trials_long.csv")
        self.assertIn("管理员登录", page)
        # the open join form is capped on the site
        import lab_app
        old, lab_app.WEB_MAX_PARTICIPANTS = lab_app.WEB_MAX_PARTICIPANTS, 1
        try:
            s, page, r = self.go(p, "POST", "/lab/join", {"name": "化名丙"})
            self.assertIn("人数已达上限", page)
        finally:
            lab_app.WEB_MAX_PARTICIPANTS = old
        # the web version refuses the first-run setup and password change
        self.assertEqual(self.go(p, "GET", "/lab/admin/setup")[0], 403)


class LabMountClosed(unittest.TestCase):
    def test_admin_closed_without_password(self):
        os.environ.pop("AGELENS_LAB_ADMIN_PASSWORD", None)
        lab_mount._app = None
        app = lab_mount.get_app()
        c = app.test_client()
        r = c.get("/admin", follow_redirects=True)
        self.assertEqual(r.status_code, 403)
        self.assertIn("管理员入口未开放", r.get_data(as_text=True))
        lab_mount._app = None


if __name__ == "__main__":
    unittest.main()
