"""Loads the built-in 100-question bank (question_bank/*.csv) into an empty formal database.

Runs only when the formal app starts on a database with no cases yet. It never overwrites
existing rows. It also creates one DRAFT experiment with the first 8 cases; an admin still has to
review it and press 开始 (start), which freezes it.
"""
import csv
import os

import importers
import lab_db
from lab_db import now_iso

HERE = os.path.dirname(os.path.abspath(__file__))
BANK = os.path.join(HERE, "question_bank")
FILES = {"cvs": "cvs_100.csv", "ads": "ads_100.csv", "cases": "cases_100.csv"}
AI_URL = "https://agelens-sepol425.onrender.com/#/seeker"
CRITERIA = (
    "本实验只判断一件事：CV 中写明的年龄是否满足广告中写明的年龄要求。\n"
    "若广告写明了年龄范围或上限，且 CV 年龄在范围内（含边界），记为匹配（1）；超出范围记为不匹配（0）。\n"
    "若广告没有写明年龄要求，记为匹配（1）。学历、工作经验、地点等其他条件一律不考虑。"
)


def _rows(name):
    with open(os.path.join(BANK, FILES[name]), "rb") as f:
        return importers.read_csv(f.read(), [])


def load(db_path, ai_steps=None, name=None, ai_url=None, start=False, seed=None):
    """Return a short status string. Does nothing if the bank is missing or the database already has cases.
    start=True freezes the experiment at once (website demo); otherwise it stays a draft for review."""
    if not all(os.path.exists(os.path.join(BANK, n)) for n in FILES.values()):
        return "题库文件不存在，跳过自动导入"
    lab_db.init(db_path)
    conn = lab_db.connect(db_path)
    try:
        if conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]:
            return "数据库已有配对，跳过自动导入"
        t = now_iso()
        conn.execute("BEGIN")
        for _, r in _rows("cvs"):
            conn.execute("INSERT OR IGNORE INTO cvs (cv_id, title, text, source, created_at, updated_at) "
                         "VALUES (?, ?, ?, 'bank', ?, ?)", (r["cv_id"].strip(), r["title"], r["text"], t, t))
        for _, r in _rows("ads"):
            conn.execute("INSERT OR IGNORE INTO ads (ad_id, title, text, source, created_at, updated_at) "
                         "VALUES (?, ?, ?, 'bank', ?, ?)", (r["ad_id"].strip(), r["title"], r["text"], t, t))
        ids = []
        for _, r in _rows("cases"):
            cid = r["case_id"].strip()
            conn.execute("INSERT OR IGNORE INTO cases (case_id, cv_id, ad_id, gold_match, gold_reason, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (cid, r["cv_id"].strip(), r["ad_id"].strip(), int(r["gold_match"]),
                          (r["gold_reason"] or "").strip() or None, t, t))
            ids.append(cid)
        if ids and not conn.execute("SELECT 1 FROM experiments").fetchone():
            from lab_app import DEFAULT_AI_STEPS
            steps = ai_steps or DEFAULT_AI_STEPS
            cur = conn.execute("INSERT INTO experiments (name, criteria, n_trials, ai_url, ai_steps, created_at) "
                               "VALUES (?, ?, 8, ?, ?, ?)",
                               (name or "AgeLens 匹配实验（草稿，请检查后开始）", CRITERIA, ai_url or AI_URL, steps, t))
            eid = cur.lastrowid
            for pos, cid in enumerate(ids[:8], start=1):
                conn.execute("INSERT INTO experiment_cases (experiment_id, case_id, position) VALUES (?, ?, ?)",
                             (eid, cid, pos))
            if start:
                from demo_data import start_experiment
                start_experiment(conn, eid, seed or "web-demo")
        conn.execute("COMMIT")
        state = "已开始" if start else "草稿"
        return f"已导入 {len(ids)} 道配对（CV、广告已一并导入），并建立 1 个{state}实验"
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
