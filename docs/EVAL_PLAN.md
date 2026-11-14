# AgeLens evaluation plan (within-person matching experiment, 2026-11-13)

Replaces the parallel randomized test of 2026-11-05 (`docs/EVAL_PLAN_v3_parallel_rct.md`). **Draft for teacher approval: nothing here is approved, no participant has taken part, and there are no results.**

| | |
|---|---|
| Question | Does using AgeLens change how accurately and how fast a person judges whether a CV meets a job ad's requirements? |
| Design | Within-person randomized experiment. Every tester does the same N CV–ad pairs, half with AgeLens (treatment = 1) and half on their own (treatment = 0). Not two fixed groups, not DID, not before/after. |
| Assignment | Complementary blocks of two testers, in the order they press start. A random table puts exactly N/2 pairs in the AI condition for the first table, the second table is its complement, and a coin decides who gets which. Each tester's order is shuffled separately. A lone last tester still takes part. Seed, block, table, full order and every trial's treatment are stored when the tester starts (`lab/assignment.py`). |
| Task | For each pair, Yes (matches) or No (does not match), against one written matching standard shown to everyone. The gold answer (1/0) is set by hand before the run and is never changed by answers or AI output. |
| AI condition | The tester copies the CV and the ad, pastes them into AgeLens in a separate window, reads the result, and answers "following the AI". If AgeLens gives no clear verdict, the tester reports that instead of answering. The app records copy and open clicks but cannot see the AgeLens page, so actual use is not verified. |
| Outcomes | Accuracy: correct = (qualify == gold_match), per trial. Time: seconds from both texts on screen to the Yes/No click, including copying, AI waiting and switching windows; the pause between trials is not counted. |
| Data | One row per tester per pair (long table), every assigned trial included; unanswered trials keep qualify empty, never 0. Event log kept separately. Field list: `lab/docs/字段说明.md`. |
| Analysis | Repeated-measures comparison of AI and no-AI trials within testers (for example a mixed model or tester fixed effects, with standard errors clustered by tester). The app reports counts and denominators only and draws no conclusion. |

## Where it runs

- **Formal runs: the local app** in `lab/` on the experiment computer (Windows; `lab/README.md`). Data stays in a local SQLite file; backups with `lab/backup.bat`.
- **On the public site at `/lab/`: demonstration and rehearsal only.** Fictional materials, pseudonyms, and the free host has no persistent disk, so a restart erases everything. The admin desk opens only when `AGELENS_LAB_ADMIN_PASSWORD` is set.

## Open decisions

1. **What "following the AI" means.** A check on the live site (2026-11-13, `lab/docs/验收结果.md`) found that AgeLens does not say "match" or "no match". It compares, for example "You entered 36; the stated maximum is 35", and says it does not decide anything. Strictly applied, most AI trials would end as "AI gave no clear verdict". The team must decide the rule before the run and write it into the matching standard and the AgeLens steps.
2. **Threshold.** Not yet set for this design. The previous plan used an accuracy gain of at least 10 points with a 95% CI above 0, then time. Whether that carries over is for the team and the teacher.
3. **Sample size and power.** Not computed for the within-person design yet. The earlier power tables (`data/study/power_rct.md`, `power_crossover.md`) were for other designs and do not apply as they are.
4. **Materials.** The 384-ad sample drawn earlier for the parallel test (`data/raw/rct_sample/`, not in git) still needs CVs, binary gold answers and a privacy check before use. CVs pasted into AgeLens are cut at 1,000 characters.
5. **Approval.** Instructor approval of the design, the assignment and the consent wording.
