"""CSV exports: long table (one row per participant × case), event log, summary, data dictionary."""
import csv
import io
import statistics

STATUS_TEXT = {
    "not_started": "尚未开始（材料从未显示）",
    "shown": "材料已显示，但没有作答也没有报告问题（中途离开）",
    "completed": "已作答 Yes/No",
    "ai_unavailable": "测试者报告：AI 网站无法打开",
    "ai_no_output": "测试者报告：AI 没有输出",
    "ai_ambiguous": "测试者报告：AI 未给出明确判断",
    "display_error": "测试者报告：材料显示异常",
    "interrupted": "测试者报告：测试中断",
}
ISSUE_STATUSES = ("ai_unavailable", "ai_no_output", "ai_ambiguous", "display_error", "interrupted")

# (field, meaning, coding, when empty)
FIELDS = [
    ("participant_id", "测试者唯一编号（系统自动生成的整数，页面显示为“测试者 001”）", "整数", "不会为空"),
    ("qualify", "测试者的作答：回答了什么", "Yes / 匹配 = 1；No / 不匹配 = 0", "未作答（未开始、中途离开或报告了问题）为空，不会填成 0"),
    ("treatment", "本题随机分配的条件，永远是最初的分配", "使用 AI = 1；不使用 AI = 0", "不会为空"),
    ("time_seconds", "本题总耗时（秒）：材料正式显示 → 点击 Yes/No；切换窗口不暂停", "小数，保留 3 位", "未作答为空；报告问题时的已用时间见 elapsed_at_issue_seconds"),
    ("cv_id", "CV 编号", "文本", "不会为空"),
    ("ad_id", "招聘广告编号", "文本", "不会为空"),
    ("participant_name", "测试者输入的姓名", "文本；以 = + - @ 开头时前面加 ' 以防 Excel 当成公式", "不会为空"),
    ("participant_label", "页面显示的测试者编号", "测试者 001 等", "不会为空"),
    ("experiment_id", "实验编号", "整数", "不会为空"),
    ("experiment_name", "实验名称", "文本", "不会为空"),
    ("dataset_version", "题库版本：开始正式实验时冻结的材料和标准答案的指纹", "ds-实验编号-哈希前 10 位", "不会为空"),
    ("case_id", "CV–广告配对编号", "文本", "不会为空"),
    ("trial_order", "本题在此人测试中的顺序", "1…N", "不会为空"),
    ("gold_match", "管理员预设的标准答案（只在导出中出现，测试者看不到）", "匹配 = 1；不匹配 = 0", "不会为空"),
    ("correct", "作答是否正确：答得对不对", "qualify = gold_match 为 1，否则为 0", "未作答为空"),
    ("started_at", "材料正式显示的时间（浏览器时钟，含时区）", "ISO 8601", "尚未开始为空"),
    ("answered_at", "点击 Yes/No 的时间（浏览器时钟）", "ISO 8601", "未作答为空"),
    ("server_received_at", "服务器收到提交（作答或问题报告）的时间（本机服务器时钟）", "ISO 8601", "没有提交为空"),
    ("status", "本题状态", "; ".join(f"{k} = {v}" for k, v in STATUS_TEXT.items()), "不会为空"),
    ("assignment_block", "随机分配区组：每两名测试者一个区组，两人的条件表互补", "整数", "不会为空"),
    ("block_table", "此人在区组内拿到的条件表", "A 或 B（同一区组的两人互补）", "不会为空"),
    ("random_seed", "本轮实验的随机种子，可用于复现分配", "文本", "不会为空"),
    ("ai_open_clicked", "本题中是否点击了“打开 AgeLens”（只是操作记录，不代表核实了使用 AI）", "是 = 1；否 = 0", "无 AI 题恒为 0（页面无此按钮）"),
    ("cv_copy_clicked", "本题中是否成功复制 CV", "是 = 1；否 = 0", "同上"),
    ("ad_copy_clicked", "本题中是否成功复制广告", "是 = 1；否 = 0", "同上"),
    ("all_copy_clicked", "本题中是否成功复制全部材料", "是 = 1；否 = 0", "同上"),
    ("ai_followed_declared", "测试者是否通过“按照 AI 结果提交”按钮作答（即声明按 AI 结果作答）", "是 = 1", "无 AI 题、或 AI 题未作答为空"),
    ("timing_flag", "计时异常标记，多个用 ; 分隔", "reloaded = 计时开始后页面被刷新或重新进入，耗时按起始时间和浏览器时钟计算; "
     "clock_mismatch = 浏览器单调时钟与时钟差相差超过 2 秒（可能休眠或改时间）; offline = 本题期间浏览器报告断网; "
     "submit_retry = 提交经过重试; start_not_recorded = 服务器没收到开始记录，起始时间来自提交", "空 = 无异常"),
    ("timing_method", "耗时的计算方式", "monotonic = 同一页面内 performance.now() 单调时钟; wallclock_after_reload = 刷新后按保存的起始时间计算", "未作答为空"),
    ("elapsed_at_issue_seconds", "报告问题时本题已用的时间（秒）", "小数", "未报告问题为空"),
    ("issue_type", "报告的问题类型", "同 status 中的问题状态", "未报告为空"),
    ("issue_note", "测试者对问题的补充说明", "文本", "可为空"),
    ("issue_reported_at", "报告问题的时间（浏览器时钟）", "ISO 8601", "未报告为空"),
    ("ai_status", "网站内嵌 AgeLens 的分析结果状态（只在网站版内嵌 AI 时有）",
     "ok = 已显示分析; error = 分析失败; running = 请求后没有结果（中途离开）", "无 AI 题、或未内嵌 AI 时为空"),
    ("ai_latency_seconds", "服务器调用 AgeLens 用了多少秒（网站版内嵌 AI）", "小数", "同上"),
    ("ai_shown_after_seconds", "材料显示后多少秒，分析出现在测试者屏幕上（包括网络时间）", "小数", "未显示分析为空"),
    ("time_after_ai_seconds", "分析出现后到点击 Yes/No 的秒数 = time_seconds − ai_shown_after_seconds，"
     "即扣除等待 AI 的时间后的作答用时", "小数", "未作答或未显示分析为空；刷新后重新显示的不计"),
]
LONG_COLUMNS = [f[0] for f in FIELDS]

EVENT_COLUMNS = ["event_id", "experiment_id", "participant_id", "participant_label", "case_id",
                 "trial_order", "event", "client_time", "server_time", "detail"]

EVENT_TEXT = {
    "joined": "输入姓名，生成编号", "assigned": "确认说明并开始，保存整套分配",
    "prep_open_ai": "准备阶段提前打开 AgeLens 窗口", "ready_page": "进入题间的“开始下一题”页面",
    "material_shown": "本题材料正式显示，开始计时", "resumed_after_reload": "计时开始后刷新或重新进入本题",
    "copy_cv": "复制 CV", "copy_ad": "复制广告", "copy_all": "复制全部材料", "copy_failed": "复制失败",
    "open_ai": "点击打开 AgeLens", "open_ai_blocked": "浏览器拦截了新窗口",
    "page_hidden": "页面被隐藏（切换标签页或最小化）", "page_visible": "页面重新可见",
    "window_blur": "浏览器窗口失去焦点", "window_focus": "浏览器窗口重新获得焦点",
    "offline": "浏览器报告断网", "online": "浏览器报告恢复联网",
    "answer_click": "点击 Yes/No", "answer_saved": "服务器保存作答", "duplicate_submit_ignored": "重复提交被忽略",
    "issue_saved": "服务器保存问题报告", "finished": "全部题目结束", "resume_login": "用编号和姓名恢复会话",
    "ai_requested": "服务器开始调用 AgeLens（网站版内嵌 AI）", "ai_received": "AgeLens 返回分析（detail 为用时）",
    "ai_failed": "AgeLens 分析失败（detail 为原因）", "ai_shown": "分析显示在测试者屏幕上（detail 为材料显示后的秒数）",
}


def _excel_safe(value):
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def to_csv(columns, rows):
    buf = io.StringIO()
    buf.write("﻿")   # UTF-8 BOM so Excel shows Chinese correctly
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(columns)
    for r in rows:
        w.writerow(["" if r.get(c) is None else _excel_safe(r.get(c)) for c in columns])
    return buf.getvalue().encode("utf-8")


def long_rows(conn, experiment_id):
    exp = conn.execute("SELECT * FROM experiments WHERE experiment_id = ?", (experiment_id,)).fetchone()
    rows = conn.execute("""
        SELECT t.*, p.name, p.assignment_block, p.block_table,
               ec.cv_id, ec.ad_id, ec.gold_match,
               ao.status AS ai_status, ao.latency_seconds AS ai_latency, ao.shown_after_seconds AS ai_after
        FROM trials t
        JOIN participants p USING (participant_id)
        JOIN experiment_cases ec ON ec.experiment_id = t.experiment_id AND ec.case_id = t.case_id
        LEFT JOIN ai_outputs ao ON ao.trial_id = t.trial_id
        WHERE t.experiment_id = ?
        ORDER BY t.participant_id, t.trial_order""", (experiment_id,)).fetchall()
    out = []
    for r in rows:
        answered = r["qualify"] is not None
        out.append({
            "participant_id": r["participant_id"],
            "qualify": r["qualify"],
            "treatment": r["treatment"],
            "time_seconds": round(r["duration_seconds"], 3) if answered and r["duration_seconds"] is not None else None,
            "cv_id": r["cv_id"], "ad_id": r["ad_id"],
            "participant_name": r["name"],
            "participant_label": "测试者 %03d" % r["participant_id"],
            "experiment_id": experiment_id, "experiment_name": exp["name"],
            "dataset_version": exp["dataset_version"],
            "case_id": r["case_id"], "trial_order": r["trial_order"],
            "gold_match": r["gold_match"],
            "correct": (int(r["qualify"] == r["gold_match"]) if answered else None),
            "started_at": r["started_at"], "answered_at": r["answered_at"],
            "server_received_at": r["server_received_at"],
            "status": r["status"],
            "assignment_block": r["assignment_block"], "block_table": r["block_table"],
            "random_seed": exp["random_seed"],
            "ai_open_clicked": r["ai_open_clicked"], "cv_copy_clicked": r["cv_copy_clicked"],
            "ad_copy_clicked": r["ad_copy_clicked"], "all_copy_clicked": r["all_copy_clicked"],
            "ai_followed_declared": r["ai_followed_declared"],
            "timing_flag": r["timing_flag"],
            "timing_method": r["timing_method"] if answered else None,
            "elapsed_at_issue_seconds": (round(r["elapsed_at_issue_seconds"], 3)
                                         if r["elapsed_at_issue_seconds"] is not None else None),
            "issue_type": r["issue_type"], "issue_note": r["issue_note"],
            "issue_reported_at": r["issue_reported_at"],
            "ai_status": r["ai_status"],
            "ai_latency_seconds": r["ai_latency"],
            "ai_shown_after_seconds": r["ai_after"],
            "time_after_ai_seconds": (round(r["duration_seconds"] - r["ai_after"], 3)
                                      if answered and r["duration_seconds"] is not None and r["ai_after"] is not None
                                      else None),
        })
    return out


def event_rows(conn, experiment_id):
    rows = conn.execute("SELECT * FROM events WHERE experiment_id = ? ORDER BY event_id",
                        (experiment_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["participant_label"] = "测试者 %03d" % r["participant_id"] if r["participant_id"] else None
        out.append(d)
    return out


SUMMARY_COLUMNS = ["level", "participant_id", "participant_label", "treatment", "n_assigned",
                   "n_answered", "n_unanswered", "n_not_started", "n_started_unanswered", "n_issue_reported",
                   "n_correct", "accuracy_denominator", "accuracy", "time_denominator",
                   "mean_time_seconds", "median_time_seconds", "n_timing_flag",
                   "n_pairs", "diff_mean_time_seconds", "diff_accuracy"]


def _summ(rows):
    answered = [r for r in rows if r["qualify"] is not None]
    times = [r["time_seconds"] for r in answered if r["time_seconds"] is not None]
    n_correct = sum(r["correct"] for r in answered)
    return {
        "n_assigned": len(rows),
        "n_answered": len(answered),
        "n_unanswered": len(rows) - len(answered),
        "n_not_started": sum(r["status"] == "not_started" for r in rows),
        "n_started_unanswered": sum(r["status"] == "shown" for r in rows),
        "n_issue_reported": sum(r["status"] in ISSUE_STATUSES for r in rows),
        "n_correct": n_correct,
        "accuracy_denominator": len(answered),
        "accuracy": round(n_correct / len(answered), 4) if answered else None,
        "time_denominator": len(times),
        "mean_time_seconds": round(statistics.mean(times), 3) if times else None,
        "median_time_seconds": round(statistics.median(times), 3) if times else None,
        "n_timing_flag": sum(bool(r["timing_flag"]) for r in rows),
    }


def summary_rows(long):
    out = []
    for t in (0, 1):
        sub = [r for r in long if r["treatment"] == t]
        out.append({"level": "by_condition", "treatment": t, **_summ(sub)})
    pids = sorted({r["participant_id"] for r in long})
    for pid in pids:
        for t in (0, 1):
            sub = [r for r in long if r["participant_id"] == pid and r["treatment"] == t]
            out.append({"level": "by_participant", "participant_id": pid,
                        "participant_label": "测试者 %03d" % pid, "treatment": t, **_summ(sub)})
    out.append(within_person(out))
    return out


def within_person(summary):
    """Within-person comparison: for every tester with answered trials in both conditions, take
    (AI mean - no-AI mean) for time and accuracy, then average over testers. Descriptive only, no test."""
    by = {}
    for r in summary:
        if r["level"] == "by_participant":
            by.setdefault(r["participant_id"], {})[r["treatment"]] = r
    dt, da = [], []
    for pid, d in by.items():
        if 0 in d and 1 in d and d[0]["n_answered"] and d[1]["n_answered"]:
            if d[0]["mean_time_seconds"] is not None and d[1]["mean_time_seconds"] is not None:
                dt.append(d[1]["mean_time_seconds"] - d[0]["mean_time_seconds"])
            da.append(d[1]["accuracy"] - d[0]["accuracy"])
    return {"level": "within_person_diff", "n_pairs": len(da),
            "diff_mean_time_seconds": round(statistics.mean(dt), 3) if dt else None,
            "diff_accuracy": round(statistics.mean(da), 4) if da else None}


def dictionary_rows():
    rows = [{"table": "trials_long", "field": f, "meaning": m, "coding": c, "empty": e} for f, m, c, e in FIELDS]
    rows += [{"table": "events", "field": "event = " + k, "meaning": v, "coding": "", "empty": ""}
             for k, v in EVENT_TEXT.items()]
    rows += [{"table": "summary", "field": "accuracy", "meaning": "n_correct / accuracy_denominator；分母只含已作答题，"
              "未作答题数单独列在 n_unanswered，没有被删除", "coding": "", "empty": "分母为 0 时为空"},
             {"table": "summary", "field": "mean_time_seconds", "meaning": "已作答题的平均耗时；分母见 time_denominator",
              "coding": "", "empty": "分母为 0 时为空"},
             {"table": "summary", "field": "within_person_diff", "meaning": "同一测试者“使用 AI 的平均值 − 不使用 AI 的平均值”，"
              "再对测试者取平均；diff_mean_time_seconds 为正表示用 AI 更慢，diff_accuracy 为正表示用 AI 正确率更高；"
              "n_pairs 是两种条件下都有作答的测试者人数", "coding": "描述统计，不做显著性检验", "empty": "没有成对数据时为空"}]
    return rows


def dictionary_markdown():
    lines = ["# 导出字段说明", "",
             "导出文件均为 UTF-8 BOM 编码的 CSV，可直接用 Excel 打开。", "",
             "## 主表 trials_long（一名测试者的一道题 = 一行）", "",
             "包括全部已分配的题目，未开始、未完成和报告了问题的题也在其中，不会被删除。", "",
             "| 字段 | 含义 | 编码 | 空值 |", "|---|---|---|---|"]
    for f, m, c, e in FIELDS:
        lines.append(f"| `{f}` | {m} | {c} | {e} |")
    lines += ["", "注意：", "",
              "- `qualify` 是“回答了什么”，`correct` 是“答得对不对”，两者不能混用。",
              "- `treatment` 永远是最初的随机分配，不会因为实际操作或答对答错改变。",
              "- 复制、打开 AI 只是操作记录，本程序无法读取外部网站，因此不能核实测试者是否真正使用了 AI。",
              "", "## 事件日志 events", "",
              "| 字段 | 含义 |", "|---|---|",
              "| `event_id` | 事件流水号 |", "| `participant_id` / `participant_label` | 测试者 |",
              "| `case_id` / `trial_order` | 发生在哪道题（与题目无关的事件为空） |",
              "| `event` | 事件名称，见下表 |", "| `client_time` | 浏览器时间 |",
              "| `server_time` | 服务器记录时间 |", "| `detail` | 附加信息 |", "",
              "| 事件 | 含义 |", "|---|---|"]
    for k, v in EVENT_TEXT.items():
        lines.append(f"| `{k}` | {v} |")
    lines += ["", "## 汇总 summary", "",
              "按条件（by_condition）和按测试者 × 条件（by_participant）汇总。",
              "正确率只以已作答题为分母（`accuracy_denominator`），耗时只以有耗时的已作答题为分母（`time_denominator`）；"
              "未作答、未开始和报告问题的题数分别列出，没有被悄悄排除。本程序不做显著性检验，也不给出“AI 有效”之类的结论。", "",
              "最后一行 `within_person_diff` 是组内比较：先算每名测试者“使用 AI − 不使用 AI”的平均耗时差和正确率差，"
              "再对测试者取平均（`n_pairs` 为人数）。耗时差为正表示用 AI 更慢；正确率差为正表示用 AI 更准。", ""]
    return "\n".join(lines)
