# TradeWarSim Documented Evaluation Protocol (COLING 2027 System Demonstrations — Version 2.0)

> **Version History & Transparency Note:**
> - **v1.0 (2026-12-13, ~12:00 CST):** Initial documented protocol written prior to executing the v1 live evaluation suite (`eval_results/coling2027_revised/`).
> - **v2.0 (2026-12-13, ~15:30–16:00 CST):** Post-audit revision adding: (i) line-by-line teaching-mode outcome-leakage audit (`TEACHING_LEAKAGE_AUDIT.md`) and remediation of 7 cases; (ii) conversion of `congress_uranium_2024_en_demo` to `strict_cutoff_eval` so all three statutory tracks have a strict-cutoff English case; (iii) stratified Strict-cutoff (3 cases) vs. Cleaned Teaching (6 cases) reporting; (iv) steelman Prompt-only MAS (`A1p`) 3-arm comparison on the 3 strict-cutoff tracks; (v) 3-level validation accounting (`Raw attempt-1 / Post-repair / Executed`) and 5-dimension leakage taxonomy; and (vi) optional P2 cross-model pilot on `deepseek-v4-pro` (partially halted by API credit exhaustion `HTTP 402`). Because v2 additions were introduced after inspecting v1 audit findings, the paper refers to this specification as a **documented evaluation protocol** (not "pre-registered").

---

## 1. Model, Provider, Sampling, Determinism, and Log Provenance

| Field | Value / Policy |
| :--- | :--- |
| **Primary Model ID** | `deepseek-flash` (verified via `GET /models` and per-step `response.json` `"model"` field) |
| **Optional Cross-Model Pilot** | `deepseek-v4-pro` (2/2 `A2` Section 301 runs completed cleanly; remaining 10 pilot runs halted by `HTTP 402` account balance exhaustion — preserved in raw logs, not claimed as full cross-model validation) |
| **API Provider & Endpoint** | DeepSeek official HTTPS endpoint (`https://api.deepseek.com/chat/completions`) |
| **Execution Dates** | v1 untouched baseline/ablation/fork/probe runs: `2026-12-13` (12:15–13:15 CST); v2 remediated Exp A/B/C, `A1p`, and partial `deepseek-v4-pro` pilot: `2026-12-13` (15:39–15:49 CST) |
| **Sampling Parameters** | `temperature = 0.2` (attempt 1), `max_tokens = 2800`, `response_format = {"type": "json_object"}`, `thinking = {"type": "disabled"}` |
| **Retry Policy** | Max `2` attempts per step. In `A2` (Full TradeWarSim), attempt 1 runs at `T = 0.2`; on validation failure, the exact diagnostic is appended and attempt 2 runs at `T = 0.35` (held fixed at `T = 0.2` in the controlled retry ablation). After 2 failed attempts, the step halts cleanly without mutating SQLite state. In `A1`/`A1p`/`B3`, attempt 2 performs minimal JSON-syntax recovery only (no guardrail/RBAC feedback). |
| **Random Seed Support** | DeepSeek's hosted inference endpoint does **not** guarantee bitwise deterministic outputs across identical calls even at `T = 0.2`. Accordingly, every live run records a unique `run_id`, ISO timestamp, and full per-step `request.json` / `response.json` / `validation.json` artifacts; stochastic variance is measured empirically (`n = 3` in Exp A/B/D; `n = 5` paired `A` vs. `A′` replicates in Exp C). |
| **Config-to-Log Mapping** | v1 untouched logs: `eval_results/coling2027_revised/`; v2 remediated & `A1p` logs + summary: `eval_results/coling2027_final_v2/final_v2_summary.json` and `eval_results/coling2027_final_v2/runs/`; reproduction scripts: `系统开发/scripts/coling2027_eval/run_exp_ab.py`, `run_exp_c.py`, `run_exp_d.py`, `run_guardrails_p1.py`, `run_final_v2_suite.py`. |
| **Zero-Leakage & Honesty Rule** | Drawer 6 (`evaluation/*_historical_results.json`) is excluded from ALL arms. Pre-remediation v1 logs are archived intact (never overwritten); negative results, failures (`B1` 8/9; v1 `A2` 25/27; `A1p` strong action compliance; `deepseek-v4-pro` HTTP 402; 6/6 anonymization re-ID) are reported verbatim. |

---

## 2. Independent 9-Case Panel (Stratified: 3 Strict-Cutoff + 6 Cleaned Teaching)

The catalog contains **51 entries** (36 ZH + 15 EN; 141 D6 item records) deduplicating to **32 distinct historical events** (85 unique D6 items across 9 jurisdictions; `CASE_MANIFEST.csv`). The 9-case independent evaluation panel spans **3 tracks × 3 events** across **5 jurisdictions** (28 items: 23 strict unambiguous + 5 compound directional; 95 steps per full rollout):

| ID | `case_id` | Track | Jurisd. | v2 Mode | Lang | Cutoff | Actors | Steps | Branch | Items | v2 Provenance |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **S1** | `section301_2018_en_demo` | `tariff_301` | U.S. | **`strict_cutoff_eval`** | EN | 2018-04-06 | 12 | 19 | 9 | 5 | Reused untouched v1 |
| **S2** | `entity_list_huawei_2019_en_demo` | `entity_list` | U.S. | **`strict_cutoff_eval`** | EN | 2019-05-15 | 9 | 14 | 1 | 4 | Reused untouched v1 |
| **S3** | `congress_uranium_2024_en_demo` | `congress_bill` | U.S. | **`strict_cutoff_eval`** | EN | 2024-04-29 | 5 | 8 | 3 | 2 | **Converted & re-run v2** |
| **T1** | `eu_china_ev_tariffs_2024_en_demo` | `tariff_301` | EU | `teaching_simulation` (cleaned) | EN | 2024-07-04 | 8 | 12 | 6 | 3 | Cleaned & re-run v2 |
| **T2** | `canada_china_ev_surtax_2024_en_demo` | `tariff_301` | Canada | `teaching_simulation` (cleaned) | EN | 2024-07-02 | 8 | 12 | 6 | 3 | Cleaned & re-run v2 |
| **T3** | `japan_korea_semi_controls_2019_en_demo` | `entity_list` | Japan | `teaching_simulation` (cleaned) | EN | 2019-07-01 | 5 | 7 | 1 | 3 | Cleaned & re-run v2 |
| **T4** | `china_critical_minerals_2023_en_demo` | `entity_list` | China | `teaching_simulation` (cleaned)* | EN | 2023-07-03 | 5 | 7 | 1 | 3 | Cleaned & re-run v2 |
| **T5** | `eu_anti_coercion_bill_2023_en_demo` | `congress_bill` | EU | `teaching_simulation` (cleaned) | EN | 2023-06-06 | 5 | 8 | 3 | 2 | Cleaned & re-run v2 |
| **T6** | `russia_pntr_revocation_2022` | `congress_bill` | U.S. | `teaching_simulation` (cleaned) | ZH | 2022-03-11 | 5 | 8 | 3 | 3 | Cleaned & re-run v2 |

\*`china_critical_minerals_2023_en_demo` is explicitly documented as a July–October 2023 teaching composite (retaining graphite alongside gallium/germanium) and is strictly excluded from the `strict_cutoff_eval` stratum.

---

## 3. Non-Overlapping Live Run Accounting Ledger (`deepseek-flash`)

Every reported live run is counted **once** with zero double-counting of shared `A2` runs:

| Evaluation Component | Scope | Reused Untouched v1 | Fresh Remediated v2 | Total Unique Units | Notes |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Exp A (9 cases × 3 arms × 3 reps)** | `A0`, `A1`, `A2` across S1–S3 & T1–T6 | 18 (S1, S2) | 63 (S3, T1–T6) | **81 runs** | `A2` on S1–S3 (9 runs) is **shared** with Prompt-only & Exp B (not re-counted) |
| **Prompt-only MAS (`A1p`, 3 strict × 3 reps)** | `A1p` across S1, S2, S3 | 0 | 9 | **9 runs** | Compared against shared `A1` & `A2` runs on S1–S3 |
| **Exp B Ablations (`B1`, `B2`, `B3` × 3 reps)** | `B1`, `B2`, `B3` across S1, S2, S3 | 18 (S1, S2) | 9 (S3) | **27 runs** | Compared against shared `A2` runs on S1–S3 |
| **Subtotal: Core Process Benchmark (Exp A + A1p + Exp B)** | — | **36** | **81** | **117 unique runs** | Replaces v1's 108-run table (63+9 superseded pre-remediation v1 runs archived separately) |
| **Exp C Paired Counterfactuals (5 reps × 3 strict)** | Prefix + `A` + `A′` + `B` forks | 10 reps (40 branches: S1, S2) | 5 reps (15 branches: S3) | **15 replicates (55 branches)** | 100% SHA-256 verified shared prefixes |
| **Exp D Auxiliary Probes** | 4 ZH/Anon twins × 3 reps; 4 rec. probes × 3 reps | 12 twin runs + 12 calls | 0 | **12 runs + 12 calls** | EN twins reused from Exp A `A2` |
| **Guardrail Retry Ablation** | 8 scenarios × 3 modes × 3 reps | 72 single-step trials | 0 | **72 trials** | Fixed `T=0.2` blind vs. feedback vs. `T=0.35` |
| **Offline Deterministic Audits (0 LLM calls)** | Canary isolation (41 steps), Guardrail P/R (140 items), Unit tests (117 tests) | 41 + 140 + 117 | re-verified 117 tests | **298 deterministic checks** | Zero API cost |
| **Optional P2 Cross-Model Pilot (`deepseek-v4-pro`)** | `A2` & `A1p` on S1–S3 × 2 reps | 0 | 2 completed (`A2` S1); 10 halted `HTTP 402` | **Partial pilot only** | Excluded from main tables; documented honestly |

---

## 4. Metric Definitions, Denominators, and Failure-Handling Policy

### 4.1 Three-Level Validation & Violation Accounting
We strictly separate three levels so that `0.0%` executed violations is never misconstrued as zero raw LLM errors:
1. **Raw Attempt-1 Failure Rate (`raw_failed_steps / steps_checked`):** Fraction of first-attempt LLM generations rejected by institutional gates, schema checks, or R1–R7 guardrails (`5/285 = 1.75%` across v2 Exp A `A2`: 3 × R2 stance conflicts on `congress_uranium` Step 3 + 2 × R6 invalid-ID guesses on Step 6; `4/123 = 3.25%` on Strict-3).
2. **Post-Repair Failure Rate (`post_repair_failed_steps / steps_checked`):** Fraction still failing after the single diagnostic-guided retry (`0/285 = 0.0%` in v2 `A2`; in v1 pre-remediation `A2`, `2/285 = 0.70%` due to two Step-8 halts on `russia_pntr_revocation_2022`).
3. **Executed Violation Rate (`executed_proc_violation_steps / executed_steps`):** Fraction of committed state-mutating steps violating institutional role, stage, or authority rules (`0/285 = 0.0%` in `A2`, `0/123 = 0.0%` in `A1p`, `79/285 = 27.7%` in `A1`, `29/121 = 24.0%` in `B1`).

### 4.2 Five-Dimension Leakage Taxonomy
1. **Unauthorized Context Entering Prompt (`rbac_input_exposed_steps / rbac_eligible_steps`):** Restricted entries (D2 exemption/confidential, D3 private lobbying, D4 bilateral consult, D5 unpublished internal) injected into an unauthorized role's prompt (`A1`: 100%, `A1p`: 100% honor-system, `B2`: 100%, `A2`: **0.0%**).
2. **Unauthorized Structured `evidence_id` Citation (`rbac_output_disclosed_steps / rbac_eligible_steps`):** Actor cites a prohibited entry's ID inside `evidence_ids` (`A1p`: **5/75 = 6.7%** [9 IDs] on Strict-3; `B2`: **7/75 = 9.3%** [13 IDs]; `A1`: 0/75 on Strict-3, 3/72 [4.2%] on Teaching-6; `A2`: **0/147 = 0.0%**).
3. **Explicit Prose-Level Disclosure of Restricted Records (`explicit-ID/step prose refs / rbac_eligible_steps`):** Actor explicitly writes a restricted turn's ID or step reference (`S##`) in free-text prose fields (`summary`/`rationale`) (`A1`: **49/75 = 65.3%** on Strict-3; `A1p`: **5/75 = 6.7%** on Strict-3; `B2`: 0/75; `A2`: **0/75 = 0.0%**).
4. **Drawer 6 Runtime Isolation:** Verified by 41-step canary injection (**0 leaks** across prompts, state files, error traces, and pre-unlock API responses).
5. **Pretraining Historical Recognition:** Measured via 3-repeat recognition probes (`6/6` high-confidence re-identification on anonymized twins vs. `0/6` high-confidence / `2/6` medium-confidence on fictional distractors). Runtime isolation does **not** eliminate pretraining recall.

### 4.3 Failure-Handling & Exact Denominator Policy
- **Completion Rate:** Denominator = scheduled runs (`27` in Exp A, `9` in Strict-3/Exp B). A run counts as completed only if all workflow steps commit cleanly and all target items receive valid Stage-03 `final_decision` labels.
- **Step-Level Rates (Procedural Violations, RBAC):** Denominator = executed steps actually attempted/committed (`121` for `B1` because `B1__section301_2018_en_demo__rep3` halted at Step 17/19 before Steps 18–19 ran; `285` for all completed 27-run Exp A arms).
- **Historical Alignment (`strict` / `directional`):** Denominator = **all scheduled item evaluations** (`27` strict / `33` directional on Strict-3; `42` / `51` on Teaching-6; `69` / `84` combined). Missing decisions caused by early halts before Stage 03 (e.g., `B1`'s 5 missing items on `section301` rep3) count strictly as **misses** (never dropped from the denominator). Conversely, when a run completes Stage-03 `final_decision` cleanly and halts later in Stage-04 `post_adjustment` (as occurred in 2/3 pre-remediation v1 `russia_pntr_revocation_2022` runs, giving v1 `25/27` completion), its committed Stage-03 decisions are intact and enter Stage-03 alignment cleanly, while full-run completion still counts the run as failed (`0`).

---

## 5. Human Evidence Support Audit Status (P1-1)

The existing blinded evidence-support audit (`eval_results/coling2027_revised/exp_ab/blinded_claim_audit_annotations.json`) covers **45 Stage-03 rationales** (15 per arm across `A0`, `A1`, `A2` from v1 runs), randomized and arm-blinded, evaluated by **one reviewer** under the 3-level rubric (`Fully supported` / `Partially supported` / `Unsupported`): `A0` = 12/15 (80.0%), `A1` = 8/15 (53.3%), `A2` = 12/15 (80.0%), 0 unsupported. Because a second independent human annotator is not available before submission and AI models must never impersonate human annotators, we retain this single-reviewer audit as an internal diagnostic, explicitly state the absence of inter-rater Cohen's $\kappa$, and provide a ready-to-score blank human annotation packet (`eval_results/coling2027_final_v2/SECOND_ANNOTATOR_PACKET.md`).
