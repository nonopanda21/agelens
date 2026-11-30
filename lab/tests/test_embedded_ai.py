"""Embedded AgeLens on AI trials (website version): the page asks the server, the server runs the site's check once
per trial, the answer stays locked until then, and the export carries the AI timing. Fake runner; no network."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import lab_app  # noqa: E402
import lab_db  # noqa: E402
from test_app import Base, PW, read_csv  # noqa: E402

OUT = {"summary": ["The ad states a maximum age of 35."], "sections": [{"key": "explicit", "title": "x", "items": ["35周岁以下"]}],
       "note": "AgeLens 从 CV 中读到：年龄 36", "ai_status": "used", "generation_mode": "rules+model"}


class Runner:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, cv_text, ad_text):
        self.calls.append((cv_text, ad_text))
        if self.fail:
            raise RuntimeError("model timed out")
        return OUT


class EmbeddedBase(Base):
    fail = False

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = os.path.join(self.dir, "t.db")
        self.runner = Runner(self.fail)
        self.app = lab_app.create_app(self.db, ai_runner=self.runner)
        self.admin = self.app.test_client()
        self.assertEqual(self.admin.post("/admin/setup", data={"password": PW, "password2": PW}).status_code, 302)
        self.load_bank()
        self.eid = self.make_experiment()
        self.start(self.eid)

    def start_trial(self, c, tok, order, epoch=1_700_000_000_000):
        r = c.post(f"/api/p/{tok}/start", json={"trial_order": order, "client_epoch_ms": epoch, "client_iso": "x"})
        self.assertEqual(r.status_code, 200)


class EmbeddedAITests(EmbeddedBase):
    def test_flow_cache_lock_and_export(self):
        c, tok = self.join("测试甲")
        ts = self.trials(tok)
        ai = [t for t in ts if t["treatment"] == 1]
        no = [t for t in ts if t["treatment"] == 0]
        self.assertEqual((len(ai), len(no)), (4, 4))
        for t in ts:
            # answer the trials in their order; check the AI ones on the way
            page = c.get(f"/p/{tok}/trial").get_data(as_text=True)
            o = t["trial_order"]
            if t["treatment"]:
                self.assertIn('id="ai-panel"', page)
                self.assertNotIn('id="open-ai"', page)
                self.assertNotIn("按照 AI 结果提交", page)
                self.assertEqual(c.post(f"/api/p/{tok}/ai", json={"trial_order": o}).status_code, 409, "not before the start")
                self.start_trial(c, tok, o)
                n0 = len(self.runner.calls)
                r = c.post(f"/api/p/{tok}/ai", json={"trial_order": o})
                self.assertEqual(r.status_code, 200)
                self.assertTrue(r.get_json()["ok"])
                self.assertEqual(r.get_json()["output"]["summary"], OUT["summary"])
                r2 = c.post(f"/api/p/{tok}/ai", json={"trial_order": o}).get_json()
                self.assertTrue(r2["cached"])
                self.assertEqual(len(self.runner.calls), n0 + 1, "a reload does not call the model again")
                cv, ad = self.runner.calls[-1]
                self.assertTrue(cv and ad)
                c.post(f"/api/p/{tok}/event", json={"trial_order": o, "event": "ai_shown", "detail": "14.2"})
                self.answer(c, tok, o, 1, dur=20.0)
            else:
                self.assertNotIn('id="ai-panel"', page)
                self.assertEqual(c.post(f"/api/p/{tok}/ai", json={"trial_order": o}).status_code, 400, "no AI on control trials")
                self.answer(c, tok, o, 0, dur=9.0)
        self.assertEqual(len(self.runner.calls), 4)
        rows = read_csv(self.admin.get(f"/admin/experiments/{self.eid}/export/trials_long.csv"))
        for r in rows:
            if r["treatment"] == "1":
                self.assertEqual(r["ai_status"], "ok")
                self.assertNotEqual(r["ai_latency_seconds"], "")
                self.assertEqual(r["ai_shown_after_seconds"], "14.2")
                self.assertEqual(r["time_after_ai_seconds"], "5.8")
            else:
                self.assertEqual(r["ai_status"], "")
                self.assertEqual(r["time_after_ai_seconds"], "")
        summ = read_csv(self.admin.get(f"/admin/experiments/{self.eid}/export/summary.csv"))
        last = summ[-1]
        self.assertEqual(last["level"], "within_person_diff")
        self.assertEqual(last["n_pairs"], "1")
        self.assertEqual(last["diff_mean_time_seconds"], "11.0")   # 20.0 with AI − 9.0 without

    def test_running_claim_returns_pending(self):
        c, tok = self.join("测试乙")
        t = next(t for t in self.trials(tok) if t["treatment"] == 1)
        # go to that trial: answer the earlier ones
        for x in self.trials(tok):
            if x["trial_order"] < t["trial_order"]:
                self.answer(c, tok, x["trial_order"], 1)
        self.start_trial(c, tok, t["trial_order"])
        conn = lab_db.connect(self.db)
        import time
        conn.execute("INSERT INTO ai_outputs (trial_id, status, requested_epoch_ms) VALUES (?, 'running', ?)",
                     (t["trial_id"], int(time.time() * 1000)))
        conn.close()
        r = c.post(f"/api/p/{tok}/ai", json={"trial_order": t["trial_order"]}).get_json()
        self.assertTrue(r["pending"])
        self.assertEqual(self.runner.calls, [])

    def test_gold_not_in_ai_output_or_page(self):
        c, tok = self.join("测试丙")
        for x in self.trials(tok):
            page = c.get(f"/p/{tok}/trial").get_data(as_text=True)
            self.assertNotIn("gold", page)
            self.answer(c, tok, x["trial_order"], 1)


class EmbeddedAIFailureTests(EmbeddedBase):
    fail = True

    def test_failure_is_recorded_and_retry_allowed(self):
        c, tok = self.join("测试丁")
        t = next(t for t in self.trials(tok) if t["treatment"] == 1)
        for x in self.trials(tok):
            if x["trial_order"] < t["trial_order"]:
                self.answer(c, tok, x["trial_order"], 1)
        self.start_trial(c, tok, t["trial_order"])
        r = c.post(f"/api/p/{tok}/ai", json={"trial_order": t["trial_order"]})
        self.assertEqual(r.status_code, 502)
        self.assertIn("timed out", r.get_json()["error"])
        c.post(f"/api/p/{tok}/ai", json={"trial_order": t["trial_order"]})
        self.assertEqual(len(self.runner.calls), 2, "after an error the participant may ask again")
        r = c.post(f"/api/p/{tok}/issue", json={"trial_order": t["trial_order"], "submit_id": "x1", "issue_type": "ai_no_output",
                                                  "duration_seconds": 30.0, "answered_iso": "y"})
        self.assertEqual(r.status_code, 200)
        rows = read_csv(self.admin.get(f"/admin/experiments/{self.eid}/export/trials_long.csv"))
        row = next(r for r in rows if r["trial_order"] == str(t["trial_order"]))
        self.assertEqual((row["status"], row["ai_status"]), ("ai_no_output", "error"))


class WithoutRunnerTests(Base):
    def test_local_app_keeps_external_window(self):
        self.load_bank()
        eid = self.make_experiment()
        self.start(eid)
        c, tok = self.join("测试戊")
        for x in self.trials(tok):
            page = c.get(f"/p/{tok}/trial").get_data(as_text=True)
            if x["treatment"]:
                self.assertIn('id="open-ai"', page)
                self.assertNotIn('id="ai-panel"', page)
                self.assertEqual(c.post(f"/api/p/{tok}/ai", json={"trial_order": x["trial_order"]}).status_code, 404)
                break
            self.answer(c, tok, x["trial_order"], 1)


if __name__ == "__main__":
    unittest.main()
