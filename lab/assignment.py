"""Complementary within-person assignment.

Every two participants (in the order they press "开始") form one assignment block.
For each block one condition table is drawn at random with exactly half of the
experiment's cases set to AI (treatment=1); the other table is its complement.
A coin decides which table the first person of the block gets. Each person's
presentation order is shuffled separately. Everything is derived from the
experiment's random seed, so the same seed reproduces the same assignment.
"""
import json
import random

from lab_db import now_iso


def block_tables(seed, block, case_ids):
    """Return (set of case_ids that are AI in table A, which table the first person gets)."""
    rng = random.Random(f"{seed}|block|{block}")
    ids = list(case_ids)                 # experiment position order: fixed and reproducible
    ai_a = set(rng.sample(ids, len(ids) // 2))
    first_gets = rng.choice("AB")
    return ai_a, first_gets


def treatment(case_id, ai_a, table):
    in_a = case_id in ai_a
    return int(in_a) if table == "A" else int(not in_a)


def presentation_order(seed, participant_id, case_ids):
    order = list(case_ids)
    random.Random(f"{seed}|order|{participant_id}").shuffle(order)
    return order


def assign(conn, experiment, participant_id):
    """Create the full assignment for one participant. Caller holds a write transaction.

    Returns the list of (trial_order, case_id, treatment). If the participant was
    already assigned, nothing changes and the stored assignment is returned.
    """
    exp_id = experiment["experiment_id"]
    seed = experiment["random_seed"]
    p = conn.execute("SELECT * FROM participants WHERE participant_id = ?", (participant_id,)).fetchone()
    if p["assignment_block"] is not None:
        return [(r["trial_order"], r["case_id"], r["treatment"]) for r in conn.execute(
            "SELECT * FROM trials WHERE participant_id = ? ORDER BY trial_order", (participant_id,))]

    case_ids = [r["case_id"] for r in conn.execute(
        "SELECT case_id FROM experiment_cases WHERE experiment_id = ? ORDER BY position", (exp_id,))]
    taken = conn.execute("SELECT COUNT(*) FROM participants WHERE experiment_id = ? "
                         "AND assignment_block IS NOT NULL", (exp_id,)).fetchone()[0]
    block, slot = taken // 2 + 1, taken % 2

    row = conn.execute("SELECT * FROM blocks WHERE experiment_id = ? AND assignment_block = ?",
                       (exp_id, block)).fetchone()
    if row is None:
        ai_a, first_gets = block_tables(seed, block, case_ids)
        conn.execute("INSERT INTO blocks (experiment_id, assignment_block, table_a_ai, first_gets, created_at) "
                     "VALUES (?, ?, ?, ?, ?)",
                     (exp_id, block, json.dumps(sorted(ai_a), ensure_ascii=False), first_gets, now_iso()))
    else:
        ai_a, first_gets = set(json.loads(row["table_a_ai"])), row["first_gets"]
    table = first_gets if slot == 0 else ("B" if first_gets == "A" else "A")

    order = presentation_order(seed, participant_id, case_ids)
    out = []
    for i, cid in enumerate(order, start=1):
        t = treatment(cid, ai_a, table)
        conn.execute("INSERT INTO trials (participant_id, experiment_id, case_id, trial_order, treatment) "
                     "VALUES (?, ?, ?, ?, ?)", (participant_id, exp_id, cid, i, t))
        out.append((i, cid, t))
    conn.execute("UPDATE participants SET assignment_block = ?, block_slot = ?, block_table = ?, "
                 "order_seed = ?, assigned_at = ? WHERE participant_id = ?",
                 (block, slot, table, f"{seed}|order|{participant_id}", now_iso(), participant_id))
    return out
