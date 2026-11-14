"""Acceptance tests run with Flask's test client (local simulation; no browser, no network)."""
import csv
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import lab_app  # noqa: E402
import demo_data  # noqa: E402
import lab_db  # noqa: E402

PW = "secret-123"


def make_pdf(text_lines):
    """A minimal one-page PDF with real (ASCII) text, so pypdf can extract it."""
    content = "BT /F1 12 Tf 50 750 Td " + " ".join(f"({t}) Tj 0 -16 Td" for t in text_lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def blank_pdf():
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(612, 792)
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def make_docx(paragraphs):
    import docx
    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def read_csv(resp):
    raw = resp.get_data()
    assert raw.startswith(b"\xef\xbb\xbf"), "CSV must start with a UTF-8 BOM"
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = os.path.join(self.dir, "t.db")
        self.app = lab_app.create_app(self.db)
        self.admin = self.app.test_client()
        r = self.admin.post("/admin/setup", data={"password": PW, "password2": PW})
        self.assertEqual(r.status_code, 302)

    def load_bank(self):
        conn = lab_db.connect(self.db)
        demo_data.load_materials(conn)
        conn.close()

    def make_experiment(self, n=8, cases=None, seed="seed-1"):
        r = self.admin.post("/admin/experiments/new")
        eid = int(r.location.rstrip("/").split("/")[-1])
        cases = cases or demo_data.DEMO_EXPERIMENT_CASES[:n]
        r = self.admin.post(f"/admin/experiments/{eid}", data={
            "action": "save", "name": "测试实验", "criteria": "只核对年龄要求。", "n_trials": str(n),
            "ai_url": "https://agelens-sepol425.onrender.com/#/seeker", "case_ids": cases})
        self.assertEqual(r.status_code, 302)
        return eid

    def start(self, eid, seed="seed-1"):
        return self.admin.post(f"/admin/experiments/{eid}", data={"action": "start", "confirm": "1", "seed": seed})

    def join(self, name):
        c = self.app.test_client()
        r = c.post("/join", data={"name": name})
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True))
        token = r.location.split("/p/")[1].split("/")[0]
        r = c.post(f"/p/{token}/begin", data={"confirm": "1"})
        self.assertEqual(r.status_code, 302)
        return c, token

    def trials(self, token):
        conn = lab_db.connect(self.db)
        rows = conn.execute("SELECT t.* FROM trials t JOIN participants p USING (participant_id) "
                            "WHERE p.token = ? ORDER BY trial_order", (token,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def answer(self, c, token, order, q, submit_id=None, epoch=1_700_000_000_000, dur=12.5):
        r = c.post(f"/api/p/{token}/start", json={"trial_order": order, "client_epoch_ms": epoch,
                                                  "client_iso": "2026-11-13T10:00:00.000+08:00"})
        self.assertIn(r.status_code, (200,))
        return c.post(f"/api/p/{token}/answer", json={
            "trial_order": order, "qualify": q, "submit_id": submit_id or f"s-{token}-{order}",
            "answered_iso": "2026-11-13T10:00:12.500+08:00", "end_epoch_ms": epoch + int(dur * 1000),
            "duration_seconds": dur, "timing_method": "monotonic", "ai_declared": True})


class ImportTests(Base):
    def test_files_paste_csv_and_validation(self):
        txt = "姓名：测试\n年龄：30 岁\n这是一份用于测试导入的纯文本 CV 内容。".encode("utf-8")
        gbk = "姓名：测试二\n年龄：41 岁\n这是一份 GBK 编码的 CV 文本，用于测试编码识别。".encode("gbk")
        pdf = make_pdf(["Name: Test Person", "Age: 33", "Accountant with five years of experience"])
        files = [(io.BytesIO(txt), "CV_T1.txt"), (io.BytesIO(gbk), "CV_T2.txt"),
                 (io.BytesIO(make_docx(["姓名：测试三", "年龄：29 岁", "DOCX 文件中的 CV 内容，用于测试。"])), "CV_T3.docx"),
                 (io.BytesIO(pdf), "CV_T4.pdf"), (io.BytesIO(blank_pdf()), "CV_SCAN.pdf")]
        r = self.admin.post("/admin/materials/cv/import", data={"mode": "files", "files": files},
                            content_type="multipart/form-data", follow_redirects=True)
        page = r.get_data(as_text=True)
        self.assertIn("已导入 4 条", page)
        self.assertIn("CV_SCAN.pdf", page)
        self.assertIn("扫描件", page)
        conn = lab_db.connect(self.db)
        ids = {r["cv_id"] for r in conn.execute("SELECT cv_id FROM cvs")}
        self.assertEqual(ids, {"CV_T1", "CV_T2", "CV_T3", "CV_T4"})
        self.assertIn("41 岁", conn.execute("SELECT text FROM cvs WHERE cv_id='CV_T2'").fetchone()[0])
        self.assertIn("Accountant", conn.execute("SELECT text FROM cvs WHERE cv_id='CV_T4'").fetchone()[0])
        # same id again is refused, not overwritten
        r = self.admin.post("/admin/materials/cv/import", data={"mode": "files", "files": [(io.BytesIO(b"x" * 40), "CV_T1.txt")]},
                            content_type="multipart/form-data", follow_redirects=True)
        self.assertIn("已存在", r.get_data(as_text=True))
        self.assertNotEqual(conn.execute("SELECT text FROM cvs WHERE cv_id='CV_T1'").fetchone()[0], "x" * 40)
        # paste and CSV for ads
        r = self.admin.post("/admin/materials/ad/import", data={"mode": "paste", "id": "AD_P1", "title": "粘贴广告",
                                                                "text": "招聘会计，年龄 25–35 岁，本科及以上学历。"},
                            follow_redirects=True)
        self.assertIn("已导入 1 条", r.get_data(as_text=True))
        csv_bytes = ("﻿ad_id,title,text\nAD_C1,广告一,\"招聘销售经理，35 周岁以下，\n大专及以上学历。\"\n"
                     "AD_C2,太短,短\n").encode("utf-8")
        r = self.admin.post("/admin/materials/ad/import", data={"mode": "csv", "csv": (io.BytesIO(csv_bytes), "ads.csv")},
                            content_type="multipart/form-data", follow_redirects=True)
        page = r.get_data(as_text=True)
        self.assertIn("已导入 1 条", page)
        self.assertIn("第 3 行", page)
        # edit extracted text
        self.admin.post("/admin/materials/cv/CV_T4", data={"action": "save", "title": "PDF CV",
                                                           "text": "Name: Test Person\nAge: 33 (corrected text)"})
        self.assertIn("corrected", conn.execute("SELECT text FROM cvs WHERE cv_id='CV_T4'").fetchone()[0])
        conn.close()

    def test_case_csv_checks(self):
        self.load_bank()
        csv_bytes = ("case_id,cv_id,ad_id,gold_match,gold_reason\n"
                     "K1,DEMO-CV01,DEMO-AD03,1,ok\n"
                     "K2,NOPE,DEMO-AD03,1,missing cv\n"
                     "K3,DEMO-CV02,DEMO-AD03,2,bad gold\n"
                     "K4,DEMO-CV01,DEMO-AD03,0,duplicate pair\n"
                     "K5,DEMO-CV02,NOPE,0,missing ad\n").encode("utf-8")
        r = self.admin.post("/admin/cases", data={"mode": "csv", "csv": (io.BytesIO(csv_bytes), "cases.csv")},
                            content_type="multipart/form-data", follow_redirects=True)
        page = r.get_data(as_text=True)
        self.assertIn("已建立 1 道配对", page)
        for frag in ("CV NOPE 不存在", "只能是 0 或 1", "配对已存在", "广告 NOPE 不存在"):
            self.assertIn(frag, page)
        # manual case without gold is refused
        r = self.admin.post("/admin/cases", data={"mode": "single", "cv_id": "DEMO-CV02", "ad_id": "DEMO-AD03"},
                            follow_redirects=True)
        self.assertIn("必须人工选择标准答案", r.get_data(as_text=True))


class ExperimentTests(Base):
    def test_start_blocked_and_freeze(self):
        self.load_bank()
        eid = self.make_experiment(n=8, cases=demo_data.DEMO_EXPERIMENT_CASES[:6])
        r = self.start(eid)
        self.assertIn("需要恰好 N = 8", self.admin.get(f"/admin/experiments/{eid}").get_data(as_text=True))
        self.admin.post(f"/admin/experiments/{eid}", data={"action": "save", "name": "x", "criteria": "y",
                                                           "n_trials": "7", "ai_url": "https://a.example/",
                                                           "case_ids": demo_data.DEMO_EXPERIMENT_CASES[:7]})
        self.start(eid)
        self.assertIn("偶数", self.admin.get(f"/admin/experiments/{eid}").get_data(as_text=True))
        self.admin.post(f"/admin/experiments/{eid}", data={"action": "save", "name": "x", "criteria": "y",
                                                           "n_trials": "12", "ai_url": "https://a.example/",
                                                           "case_ids": [c[0] for c in demo_data.CASES]})
        self.start(eid)
        self.assertIn("题库只有 10 道配对，不足 N = 12", self.admin.get(f"/admin/experiments/{eid}").get_data(as_text=True))
        conn = lab_db.connect(self.db)
        self.assertEqual(conn.execute("SELECT status FROM experiments WHERE experiment_id=?", (eid,)).fetchone()[0], "draft")
        # valid start, then frozen
        eid2 = self.make_experiment(n=8)
        self.start(eid2)
        self.assertEqual(conn.execute("SELECT status FROM experiments WHERE experiment_id=?", (eid2,)).fetchone()[0], "active")
        r = self.admin.post(f"/admin/experiments/{eid2}", data={"action": "save", "name": "changed", "criteria": "z",
                                                                "n_trials": "8", "ai_url": "https://a.example/"},
                            follow_redirects=True)
        self.assertIn("已冻结", r.get_data(as_text=True))
        self.assertEqual(conn.execute("SELECT name FROM experiments WHERE experiment_id=?", (eid2,)).fetchone()[0], "测试实验")
        r = self.admin.post("/admin/cases/DEMO-C01", data={"action": "save", "gold_match": "0"}, follow_redirects=True)
        self.assertIn("已冻结", r.get_data(as_text=True))
        self.assertEqual(conn.execute("SELECT gold_match FROM cases WHERE case_id='DEMO-C01'").fetchone()[0], 1)
        r = self.admin.post("/admin/materials/cv/DEMO-CV01", data={"action": "save", "title": "t", "text": "x" * 50},
                            follow_redirects=True)
        self.assertIn("已冻结", r.get_data(as_text=True))
        # new version is a separate draft; the active one is untouched
        r = self.admin.post(f"/admin/experiments/{eid2}", data={"action": "new_version"})
        eid3 = int(r.location.rstrip("/").split("/")[-1])
        self.assertEqual(conn.execute("SELECT status, parent_id FROM experiments WHERE experiment_id=?", (eid3,)).fetchone()[:],
                         ("draft", eid2))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM experiment_cases WHERE experiment_id=?", (eid3,)).fetchone()[0], 8)
        conn.close()

    def test_random_draw(self):
        self.load_bank()
        eid = self.make_experiment(n=8, cases=["DEMO-C01"])
        self.admin.post(f"/admin/experiments/{eid}", data={"action": "draw"})
        conn = lab_db.connect(self.db)
        ids = [r[0] for r in conn.execute("SELECT case_id FROM experiment_cases WHERE experiment_id=?", (eid,))]
        self.assertEqual(len(set(ids)), 8)
        self.assertEqual(conn.execute("SELECT status FROM experiments WHERE experiment_id=?", (eid,)).fetchone()[0], "draft")
        conn.close()


class AssignmentTests(Base):
    def setUp(self):
        super().setUp()
        self.load_bank()
        self.eid = self.make_experiment(n=8)
        self.start(self.eid)

    def test_two_people_complementary(self):
        _, t1 = self.join("张三")
        _, t2 = self.join("李四")
        a, b = self.trials(t1), self.trials(t2)
        for rows in (a, b):
            self.assertEqual(len(rows), 8)
            self.assertEqual(sum(r["treatment"] for r in rows), 4)                 # 4 AI, 4 no AI
            self.assertEqual(len({r["case_id"] for r in rows}), 8)                  # no repeated pair
            self.assertEqual(sorted(r["trial_order"] for r in rows), list(range(1, 9)))
        ta = {r["case_id"]: r["treatment"] for r in a}
        tb = {r["case_id"]: r["treatment"] for r in b}
        self.assertEqual(set(ta), set(tb))
        for cid in ta:
            self.assertEqual(ta[cid] + tb[cid], 1, "the two people of a block must be complementary")
        self.assertNotEqual([r["case_id"] for r in a], [r["case_id"] for r in b], "orders are shuffled separately")
        conn = lab_db.connect(self.db)
        ps = conn.execute("SELECT assignment_block, block_slot, block_table FROM participants ORDER BY participant_id").fetchall()
        self.assertEqual([p[0] for p in ps], [1, 1])
        self.assertEqual({p[2] for p in ps}, {"A", "B"})
        conn.close()

    def test_many_people_odd_count_and_balance(self):
        tokens = [self.join(f"测试{i}")[1] for i in range(21)]
        seen = {}
        for tok in tokens:
            rows = self.trials(tok)
            self.assertEqual(sum(r["treatment"] for r in rows), 4)
            for r in rows:
                seen.setdefault(r["case_id"], set()).add(r["treatment"])
        self.assertTrue(all(v == {0, 1} for v in seen.values()), "every case appears in both conditions")
        conn = lab_db.connect(self.db)
        last = conn.execute("SELECT assignment_block, block_slot FROM participants ORDER BY participant_id DESC").fetchone()
        self.assertEqual(tuple(last), (11, 0))      # the 21st person still takes part, alone in block 11
        conn.close()

    def test_reproducible_from_seed(self):
        import assignment
        _, t1 = self.join("甲")
        _, t2 = self.join("乙")
        conn = lab_db.connect(self.db)
        case_ids = [r[0] for r in conn.execute("SELECT case_id FROM experiment_cases WHERE experiment_id=? ORDER BY position", (self.eid,))]
        ai_a, first = assignment.block_tables("seed-1", 1, case_ids)
        for tok, table in ((t1, first), (t2, "B" if first == "A" else "A")):
            pid = conn.execute("SELECT participant_id FROM participants WHERE token=?", (tok,)).fetchone()[0]
            rows = self.trials(tok)
            self.assertEqual([r["case_id"] for r in rows], assignment.presentation_order("seed-1", pid, case_ids))
            for r in rows:
                self.assertEqual(r["treatment"], assignment.treatment(r["case_id"], ai_a, table))
        conn.close()

    def test_refresh_does_not_reassign_or_reset(self):
        c, tok = self.join("王五")
        before = self.trials(tok)
        c.post(f"/p/{tok}/begin", data={"confirm": "1"})                # pressing start again
        c.get(f"/p/{tok}/intro")
        self.assertEqual(before, self.trials(tok))
        r1 = c.post(f"/api/p/{tok}/start", json={"trial_order": 1, "client_epoch_ms": 1000, "client_iso": "a"}).get_json()
        r2 = c.post(f"/api/p/{tok}/start", json={"trial_order": 1, "client_epoch_ms": 9999, "client_iso": "b"}).get_json()
        self.assertFalse(r1["resumed"])
        self.assertTrue(r2["resumed"])
        self.assertEqual(r2["started_epoch_ms"], 1000, "a reload keeps the first start time")
        t = self.trials(tok)[0]
        self.assertEqual(t["started_epoch_ms"], 1000)
        self.assertIn("reloaded", t["timing_flag"])
        page = c.get(f"/p/{tok}/trial").get_data(as_text=True)
        self.assertIn('"started_epoch_ms": 1000', page)

    def test_duplicate_submits_one_record(self):
        c, tok = self.join("赵六")
        r1 = self.answer(c, tok, 1, 1, submit_id="same")
        r2 = c.post(f"/api/p/{tok}/answer", json={"trial_order": 1, "qualify": 1, "submit_id": "same", "duration_seconds": 13})
        r3 = c.post(f"/api/p/{tok}/answer", json={"trial_order": 1, "qualify": 0, "submit_id": "other", "duration_seconds": 99})
        self.assertTrue(r1.get_json()["ok"])
        self.assertTrue(r2.get_json()["duplicate"])
        self.assertTrue(r3.get_json()["duplicate"])
        t = self.trials(tok)[0]
        self.assertEqual((t["qualify"], t["duration_seconds"], t["submit_id"]), (1, 12.5, "same"))
        conn = lab_db.connect(self.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM trials WHERE participant_id=(SELECT participant_id FROM participants WHERE token=?)", (tok,)).fetchone()[0], 8)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM events WHERE event='duplicate_submit_ignored'").fetchone()[0], 2)
        conn.close()

    def test_bad_answers_refused(self):
        c, tok = self.join("孙七")
        c.post(f"/api/p/{tok}/start", json={"trial_order": 1, "client_epoch_ms": 1, "client_iso": "x"})
        self.assertEqual(c.post(f"/api/p/{tok}/answer", json={"trial_order": 1, "qualify": 2, "submit_id": "a"}).status_code, 400)
        self.assertEqual(c.post(f"/api/p/{tok}/answer", json={"trial_order": 1, "qualify": 1}).status_code, 400)
        no_ai = next(t for t in self.trials(tok) if t["treatment"] == 0)
        r = c.post(f"/api/p/{tok}/issue", json={"trial_order": no_ai["trial_order"], "issue_type": "ai_ambiguous", "submit_id": "z"})
        self.assertEqual(r.status_code, 400, "AI-only issues cannot be reported on a no-AI trial")
        self.assertIsNone(self.trials(tok)[0]["qualify"])

    def test_gold_never_reaches_participant(self):
        c, tok = self.join("周八")
        golds = [r[4] for r in demo_data.CASES]
        bodies = [c.get("/").get_data(as_text=True), c.get(f"/p/{tok}/next").get_data(as_text=True)]
        for i in range(1, 9):
            bodies.append(c.get(f"/p/{tok}/trial").get_data(as_text=True))
            bodies.append(json.dumps(c.post(f"/api/p/{tok}/start", json={"trial_order": i, "client_epoch_ms": 5, "client_iso": "x"}).get_json()))
            bodies.append(json.dumps(self.answer(c, tok, i, 1).get_json()))
        bodies.append(c.get(f"/p/{tok}/done").get_data(as_text=True))
        for b in bodies:
            self.assertNotIn("gold", b)
            for reason in golds:
                self.assertNotIn(reason, b)
            self.assertNotIn("DEMO-C0", b, "case ids are not shown either")
        # admin pages and exports refuse participants
        for url in ("/admin", "/admin/cases", f"/admin/experiments/{self.eid}",
                    f"/admin/experiments/{self.eid}/export/trials_long.csv"):
            r = c.get(url)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/admin/login", r.location)
        for name in ("templates/trial.html", "static/trial.js"):
            with open(os.path.join(os.path.dirname(HERE), name), encoding="utf-8") as f:
                self.assertNotIn("gold", f.read())


class ExportTests(Base):
    def test_long_table_events_summary(self):
        self.load_bank()
        eid = self.make_experiment(n=8)
        self.start(eid)
        c1, t1 = self.join("=张三")      # formula-looking name is made safe for Excel
        c2, t2 = self.join("李四")
        self.join("王五")                 # assigned, never answered
        gold = {r[0]: r[3] for r in demo_data.CASES}
        rows1 = self.trials(t1)
        for r in rows1:                   # person 1 answers everything with the gold answer except trial 1
            q = gold[r["case_id"]] if r["trial_order"] != 1 else 1 - gold[r["case_id"]]
            self.assertTrue(self.answer(c1, t1, r["trial_order"], q, dur=10 + r["trial_order"]).get_json()["ok"])
        rows2 = self.trials(t2)
        self.answer(c2, t2, 1, 1, dur=20)
        ai_trial = next(r for r in rows2 if r["treatment"] == 1 and r["trial_order"] > 1)
        noai_trial = next(r for r in rows2 if r["treatment"] == 0 and r["trial_order"] > 1)
        for r in (ai_trial, noai_trial):
            c2.post(f"/api/p/{t2}/start", json={"trial_order": r["trial_order"], "client_epoch_ms": 1, "client_iso": "x"})
        c2.post(f"/api/p/{t2}/event", json={"trial_order": ai_trial["trial_order"], "event": "copy_all"})
        c2.post(f"/api/p/{t2}/event", json={"trial_order": ai_trial["trial_order"], "event": "open_ai"})
        c2.post(f"/api/p/{t2}/event", json={"trial_order": noai_trial["trial_order"], "event": "open_ai"})  # ignored for flags
        c2.post(f"/api/p/{t2}/issue", json={"trial_order": ai_trial["trial_order"], "issue_type": "ai_unavailable",
                                            "submit_id": "i1", "duration_seconds": 31.2, "note": "页面打不开"})

        r = self.admin.get(f"/admin/experiments/{eid}/export/trials_long.csv")
        rows = read_csv(r)
        self.assertEqual(len(rows), 24, "every assigned trial of every person, including unanswered ones")
        self.assertEqual(list(rows[0].keys())[:6], ["participant_id", "qualify", "treatment", "time_seconds", "cv_id", "ad_id"])
        by = {(int(x["participant_id"]), int(x["trial_order"])): x for x in rows}
        pid1 = rows1[0]["participant_id"]
        for t in rows1:
            x = by[(pid1, t["trial_order"])]
            self.assertEqual(x["gold_match"], str(gold[t["case_id"]]))
            self.assertEqual(x["treatment"], str(t["treatment"]))
            self.assertEqual(x["correct"], "0" if t["trial_order"] == 1 else "1")
            self.assertEqual(x["qualify"], str(gold[t["case_id"]] if t["trial_order"] != 1 else 1 - gold[t["case_id"]]))
            self.assertEqual(float(x["time_seconds"]), 10 + t["trial_order"])
            self.assertEqual(x["status"], "completed")
            self.assertEqual(x["ai_followed_declared"], "1" if t["treatment"] else "")
            self.assertEqual(x["participant_name"], "'=张三")
            self.assertEqual(x["random_seed"], "seed-1")
            self.assertTrue(x["dataset_version"].startswith(f"ds-{eid}-"))
        pid2 = rows2[0]["participant_id"]
        iss = by[(pid2, ai_trial["trial_order"])]
        self.assertEqual((iss["status"], iss["qualify"], iss["correct"], iss["time_seconds"]), ("ai_unavailable", "", "", ""))
        self.assertEqual(float(iss["elapsed_at_issue_seconds"]), 31.2)
        self.assertEqual((iss["all_copy_clicked"], iss["ai_open_clicked"], iss["cv_copy_clicked"]), ("1", "1", "0"))
        self.assertEqual(iss["issue_note"], "页面打不开")
        shown = by[(pid2, noai_trial["trial_order"])]
        self.assertEqual((shown["status"], shown["qualify"], shown["ai_open_clicked"]), ("shown", "", "0"))
        untouched = [x for x in rows if x["participant_name"] == "王五"]
        self.assertTrue(all(x["status"] == "not_started" and x["started_at"] == "" and x["time_seconds"] == "" for x in untouched))

        ev = read_csv(self.admin.get(f"/admin/experiments/{eid}/export/events.csv"))
        names = {e["event"] for e in ev}
        for n in ("joined", "assigned", "material_shown", "answer_saved", "copy_all", "open_ai", "issue_saved"):
            self.assertIn(n, names)
        self.assertTrue(all(e["server_time"] for e in ev))

        sm = read_csv(self.admin.get(f"/admin/experiments/{eid}/export/summary.csv"))
        cond = {x["treatment"]: x for x in sm if x["level"] == "by_condition"}
        self.assertEqual(int(cond["0"]["n_assigned"]) + int(cond["1"]["n_assigned"]), 24)
        for x in cond.values():
            self.assertEqual(int(x["n_answered"]) + int(x["n_unanswered"]), int(x["n_assigned"]))
            self.assertEqual(x["accuracy_denominator"], x["n_answered"])
        self.assertEqual(int(cond["1"]["n_issue_reported"]), 1)
        d = read_csv(self.admin.get(f"/admin/experiments/{eid}/export/dictionary.csv"))
        self.assertIn("qualify", {x["field"] for x in d})


class PersistenceTests(Base):
    def test_restart_keeps_data(self):
        self.load_bank()
        eid = self.make_experiment(n=8)
        self.start(eid)
        c, tok = self.join("重启测试")
        self.answer(c, tok, 1, 0)
        before = self.trials(tok)
        app2 = lab_app.create_app(self.db)          # a fresh process on the same file
        c2 = app2.test_client()
        self.assertEqual(before, self.trials(tok))
        r = c2.get(f"/p/{tok}/next")
        self.assertIn("第 2 / 8 题", r.get_data(as_text=True))
        r = c2.post("/resume", data={"number": "001", "name": "重启测试"})
        self.assertIn(f"/p/{tok}/next", r.location)
        a2 = app2.test_client()
        self.assertEqual(a2.post("/admin/login", data={"password": PW}).status_code, 302)
        self.assertEqual(a2.get("/admin").status_code, 200)


if __name__ == "__main__":
    unittest.main()
