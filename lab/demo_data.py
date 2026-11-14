"""Fictional demo materials. Used only in the separate demo database (data/demo.db).

All people, companies and ads below are invented for demonstration. The ids start
with DEMO- so they cannot be mistaken for formal materials.
"""
import os

import lab_db
from lab_db import now_iso

DEMO_CRITERIA = (
    "【演示】本实验只核对招聘广告中的年龄要求：\n"
    "1. CV 写明的周岁年龄满足广告写明的年龄要求（含边界年龄，例如“30–40 岁”包括 30 岁和 40 岁）→ 匹配；\n"
    "2. 广告写明了年龄要求，CV 年龄不满足 → 不匹配；\n"
    "3. 广告没有任何年龄要求 → 匹配。\n"
    "学历、工作经验、地点等其他条件一律不考虑。"
)

CVS = [
    ("DEMO-CV01", "演示 CV：会计（28 岁）", """姓名：林小禾（虚构人物，演示用）
性别：女　年龄：28 岁
所在城市：苏州
学历：本科，财务管理专业（2019 年毕业）

工作经历
2019.07–至今　某制造企业（虚构）财务部　会计
· 负责应收应付核对、月度结账和增值税申报
· 参与 ERP 系统财务模块上线

技能证书
初级会计职称；熟练使用 Excel、用友 U8"""),
    ("DEMO-CV02", "演示 CV：销售（36 岁）", """姓名：周立航（虚构人物，演示用）
性别：男　年龄：36 岁
所在城市：郑州
学历：大专，市场营销

工作经历
2012.03–2018.06　某食品公司（虚构）　销售代表
2018.07–至今　某建材公司（虚构）　区域销售经理
· 管理河南省内 40 余家经销商，年销售额约 3000 万元
· 带领 6 人销售团队

自我评价：抗压能力强，愿意出差。"""),
    ("DEMO-CV03", "演示 CV：仓库管理（45 岁）", """姓名：王建国（虚构人物，演示用）
性别：男　年龄：45 岁
所在城市：成都
学历：高中

工作经历
2003–2015　某物流公司（虚构）　仓库管理员
2015–至今　某电商仓储中心（虚构）　仓库组长
· 负责入库、出库、盘点，管理 12 名员工
· 持有叉车操作证

求职意向：仓库主管 / 物流主管"""),
    ("DEMO-CV04", "演示 CV：行政（32 岁）", """姓名：陈思远（虚构人物，演示用）
性别：女　年龄：32 岁
所在城市：广州
学历：本科，汉语言文学

工作经历
2016–2020　某咨询公司（虚构）　前台兼行政助理
2020–至今　某科技公司（虚构）　行政专员
· 负责办公采购、会议安排、固定资产管理
· 组织年会及员工活动

技能：公文写作、Office 办公软件"""),
    ("DEMO-CV05", "演示 CV：软件工程师（40 岁）", """姓名：赵明哲（虚构人物，演示用）
性别：男　年龄：40 岁
所在城市：南京
学历：硕士，计算机科学

工作经历
2010–2017　某软件公司（虚构）　Java 开发工程师
2017–至今　某金融科技公司（虚构）　高级后端工程师
· 负责支付清算系统的设计与维护
· 熟悉 Spring、MySQL、Redis、Kafka

另：有 3 年团队管理经验"""),
    ("DEMO-CV06", "演示 CV：客服（25 岁）", """姓名：李悦（虚构人物，演示用）
性别：女　年龄：25 岁
所在城市：广州
学历：大专，电子商务

工作经历
2021–至今　某电商平台（虚构）　在线客服
· 日均处理咨询 150 条，好评率 98%
· 熟悉售后退换货流程

普通话标准，打字速度 80 字/分钟"""),
]

ADS = [
    ("DEMO-AD01", "演示广告：会计", """【演示广告，虚构企业】
岗位：会计
工作地点：苏州工业园区
任职要求：
1. 财务、会计相关专业，本科及以上学历；
2. 年龄 25–35 岁；
3. 有 2 年以上会计工作经验，持初级会计职称；
4. 熟练使用财务软件。
薪资：6000–8000 元/月，五险一金。"""),
    ("DEMO-AD02", "演示广告：销售经理", """【演示广告，虚构企业】
招聘：销售经理 2 名
工作地点：郑州
要求：
· 35 周岁以下，大专及以上学历；
· 3 年以上建材或快消品销售经验；
· 能适应短期出差。
待遇：底薪 + 提成，综合月收入 1–2 万元。"""),
    ("DEMO-AD03", "演示广告：仓库主管", """【演示广告，虚构企业】
职位：仓库主管
地点：成都双流
职责：负责仓库日常管理、库存盘点、人员排班。
要求：
1. 高中及以上学历；
2. 5 年以上仓储管理经验，有叉车证优先；
3. 责任心强，能适应倒班。
薪资面议。"""),
    ("DEMO-AD04", "演示广告：行政主管", """【演示广告，虚构企业】
岗位名称：行政主管
工作地点：广州天河区
岗位要求：
（1）本科学历，年龄 30–40 岁；
（2）3 年以上行政工作经验；
（3）具备良好的沟通协调能力。
福利：双休、年终奖、带薪年假。"""),
    ("DEMO-AD05", "演示广告：在线客服", """【演示广告，虚构企业】
招聘在线客服 10 名
工作地点：广州番禺
要求：年龄 18–28 岁，中专及以上学历，普通话标准，打字速度每分钟 60 字以上。
可接受应届生，提供带薪培训。
薪资：4500–6000 元/月。"""),
]

CASES = [
    ("DEMO-C01", "DEMO-CV01", "DEMO-AD01", 1, "28 岁，在 25–35 岁之内"),
    ("DEMO-C02", "DEMO-CV02", "DEMO-AD02", 0, "36 岁，超过“35 周岁以下”"),
    ("DEMO-C03", "DEMO-CV03", "DEMO-AD03", 1, "广告没有年龄要求"),
    ("DEMO-C04", "DEMO-CV04", "DEMO-AD04", 1, "32 岁，在 30–40 岁之内"),
    ("DEMO-C05", "DEMO-CV05", "DEMO-AD01", 0, "40 岁，超过 25–35 岁"),
    ("DEMO-C06", "DEMO-CV06", "DEMO-AD05", 1, "25 岁，在 18–28 岁之内"),
    ("DEMO-C07", "DEMO-CV03", "DEMO-AD04", 0, "45 岁，超过 30–40 岁"),
    ("DEMO-C08", "DEMO-CV01", "DEMO-AD02", 1, "28 岁，在 35 周岁以下"),
    ("DEMO-C09", "DEMO-CV05", "DEMO-AD04", 1, "40 岁，等于上限 40 岁（含边界）"),
    ("DEMO-C10", "DEMO-CV02", "DEMO-AD05", 0, "36 岁，超过 18–28 岁"),
]

DEMO_EXPERIMENT_CASES = ["DEMO-C01", "DEMO-C02", "DEMO-C03", "DEMO-C04",
                         "DEMO-C05", "DEMO-C06", "DEMO-C07", "DEMO-C08"]


def load_materials(conn):
    t = now_iso()
    for cid, title, text in CVS:
        conn.execute("INSERT OR IGNORE INTO cvs (cv_id, title, text, source, created_at, updated_at) "
                     "VALUES (?, ?, ?, 'demo', ?, ?)", (cid, title, text, t, t))
    for aid, title, text in ADS:
        conn.execute("INSERT OR IGNORE INTO ads (ad_id, title, text, source, created_at, updated_at) "
                     "VALUES (?, ?, ?, 'demo', ?, ?)", (aid, title, text, t, t))
    for case_id, cv, ad, gold, reason in CASES:
        conn.execute("INSERT OR IGNORE INTO cases (case_id, cv_id, ad_id, gold_match, gold_reason, created_at, updated_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (case_id, cv, ad, gold, reason, t, t))


def start_experiment(conn, eid, seed):
    """Freeze a draft experiment the same way the admin page does (snapshot, version, seed)."""
    import hashlib
    import json
    exp = conn.execute("SELECT * FROM experiments WHERE experiment_id = ?", (eid,)).fetchone()
    snap = []
    for r in conn.execute("SELECT ec.case_id FROM experiment_cases ec WHERE experiment_id = ? ORDER BY position", (eid,)).fetchall():
        k = conn.execute("SELECT k.*, v.title AS cv_title, v.text AS cv_text, a.title AS ad_title, a.text AS ad_text "
                         "FROM cases k JOIN cvs v USING (cv_id) JOIN ads a USING (ad_id) WHERE case_id = ?",
                         (r["case_id"],)).fetchone()
        conn.execute("UPDATE experiment_cases SET cv_id = ?, ad_id = ?, cv_title = ?, cv_text = ?, ad_title = ?, ad_text = ?, "
                     "gold_match = ?, gold_reason = ? WHERE experiment_id = ? AND case_id = ?",
                     (k["cv_id"], k["ad_id"], k["cv_title"], k["cv_text"], k["ad_title"], k["ad_text"],
                      k["gold_match"], k["gold_reason"], eid, k["case_id"]))
        snap.append([k["case_id"], k["cv_id"], k["ad_id"], k["cv_text"], k["ad_text"], k["gold_match"],
                     exp["criteria"], exp["n_trials"], exp["ai_steps"]])
    digest = hashlib.sha256(json.dumps(snap, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]
    conn.execute("UPDATE experiments SET status = 'active', started_at = ?, random_seed = ?, dataset_version = ? "
                 "WHERE experiment_id = ?", (now_iso(), seed, f"ds-{eid}-{digest}", eid))


def ensure(db_path, ai_url="https://agelens-sepol425.onrender.com/#/seeker", start=False):
    """Fill an empty demo database with materials and one demo experiment (N = 8): a draft, or started if start=True
    (the site version, where the admin desk may be closed and visitors should be able to try it at once)."""
    lab_db.init(db_path)
    conn = lab_db.connect(db_path)
    try:
        if conn.execute("SELECT COUNT(*) FROM cvs").fetchone()[0]:
            return
        load_materials(conn)
        from lab_app import DEFAULT_AI_STEPS
        cur = conn.execute("INSERT INTO experiments (name, criteria, n_trials, ai_url, ai_steps, created_at) "
                           "VALUES (?, ?, 8, ?, ?, ?)",
                           ("【演示】AgeLens 匹配实验", DEMO_CRITERIA,
                            ai_url, DEFAULT_AI_STEPS, now_iso()))
        for pos, cid in enumerate(DEMO_EXPERIMENT_CASES, start=1):
            conn.execute("INSERT INTO experiment_cases (experiment_id, case_id, position) VALUES (?, ?, ?)",
                         (cur.lastrowid, cid, pos))
        if start:
            import secrets
            start_experiment(conn, cur.lastrowid, "web-" + secrets.token_hex(4))
    finally:
        conn.close()


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    ensure(os.path.join(here, "data", "demo.db"))
    print("演示数据已准备好：data/demo.db")
