# TradeDocket

> **English** | [中文说明 (Chinese README)](README_ZH.md)

**An Open-Source Multi-Agent Workbench for Institutional Trade Policy Simulation**

> Official implementation accompanying our COLING 2027 System Demonstrations submission (*TradeDocket: An Open-Source Multi-Agent Workbench for Institutional Trade Policy Simulation*).

![TradeDocket English Workbench](docs/ui_stage_en.jpg)

---

## 1. Purpose, Scope, and Honest Limitations

**TradeDocket** is an open-source, bilingual (EN/ZH) multi-agent simulation workbench for computational social science (CSS) researchers, NLP agent-auditing practitioners, and trade-policy educators studying institutional trade-policy proceedings and controlled scenario interventions.

**What TradeDocket is (and is not):**
- **Process-focused research workbench:** Enforces statutory stage/authority gates, six-drawer role-based access control (RBAC), deterministic output checks (R1–R7), and SHA-256 prefix-verified checkpoint branching so multi-agent policy trajectories are inspectable and reproducible.
- **Not a real-world policy predictor:** In our COLING 2027 evaluation across 117 unique live runs on 9 historical cases (3 strict-cutoff [1/track] + 6 leakage-cleaned instructional cases, executed on December 13, 2026 via `https://api.deepseek.com` using the provider-managed `deepseek-flash` alias), full TradeDocket eliminates executed procedural violations relative to unconstrained baselines (27.7% → 0.0%) and closes honor-system confidentiality leaks (6.7% → 0.0%) and role-stance drift (6.5% → 0.0%) left open by a prompt-only MAS control (at lower token cost: 88.4k vs. 92.4k tok/run), yet does **not** beat a much cheaper Single-LLM baseline on strict-cutoff historical alignment (78.8% vs. 81.8% directional; ~24× token overhead across all 9 cases).
- **Known limitations:**
  1. Historical Drawer 6 label matching serves only as a reference consistency check, not a measure of real-world forecasting validity; counterfactual branches have no real-world ground truth.
  2. Runtime isolation and entity/date anonymization reduce definable runtime leakage, but **do not erase LLM pretraining memorization** or geopolitical/linguistic biases (our recognition probes re-identified 6/6 anonymized historical runs with high confidence).
  3. Three configurable statutory tracks simplify diverse legal regimes (`eval_artifacts/INSTITUTIONAL_RULE_MAPPING.md`), and fixed role stances (R2) are a **controllable simulation assumption** rather than a universal law of real-world politics (yielding 3/10 false positives on mixed-interest compromises).
  4. SHA-256 hashing verifies **prefix state integrity** across branches; it does **not** eliminate post-branch stochastic LLM sampling variance (0%–15% natural drift observed across 15 strict-cutoff paired replicates).
  5. Primary evaluation uses the provider-managed `deepseek-flash` alias recorded on December 13, 2026 (without an immutable snapshot ID in raw API responses; complete logs and offline replay bundles are archived), and the 45-claim blinded evidence audit uses a single reviewer (no Cohen's kappa; a blank second-annotator packet is bundled).

---

## 2. Three-Layer Architecture

1. **Case & Institution Layer (`sanctions_demo/tools_config.py`, `cases/`):**
   - 4 stakeholder camps (*Interest Groups* [6 subtypes], *Legislature* [3 caucuses], *Government* [initiator, advisory review committee, sole final authority], and *Target Government*) acting across 4 canonical stages (`01_initiate` → `02_evaluate` → `03_decide` → `04_adjust`) via **15 typed, permission-gated skill cards**.
   - Only `final_decision` and `post_adjustment` carry `policy_update_authority=True`.
   - 3 switchable statutory profiles:
     - `tariff_301` (Administrative Tariffs: public pre-announcement, Stage-02 hearings, review, determination, exclusions)
     - `entity_list` (Export Controls: confidential D5 initiation, **all four Stage-02 public-record skills blocked** [`submit_comment`, `hearing_response`, `review_question`, `congressional_inquiry`], closed review, immediate listing, post-enactment licensing/waivers)
     - `congress_bill` (Legislative Trade Bills: statutory introduction, markup, enactment/signature, executive waivers)
   - **Deduplicated Case Catalog:** **32 distinct historical events** (**85 unique Drawer 6 official item outcomes**) spanning **9 initiating jurisdictions** (U.S., EU, China, Japan, Canada, India, Indonesia, UK, Mexico; 2009–2024), packaged as **51 catalog entries** including 15 full English translations (42 mirrored D6 items), 2 entity/date-shifted anonymized twins (9 mirrored D6 items), and 2 superseded legacy teaching entries (5 mirrored D6 items).
2. **Simulation & Audit Layer (`sanctions_demo/cabinet.py`, `guardrails.py`, `engine.py`):**
   - **6-Drawer RBAC Cabinet:** D1 dated pre-cutoff official facts; D2 public comments/hearings; D3 private domestic lobbying & legislative letters (denied to Target Gov); D4 foreign public signals & closed bilateral talks; D5 internal government deliberations & published decisions; D6 held-out historical outcomes (excluded from all runtime prompts and agent state). Strips 11 sensitive metadata fields (`FORBIDDEN_MODEL_FIELDS`).
   - **7 Deterministic Checks (R1–R7):** Subject attribution, stance consistency, input-grounded numeric whitelisting, post-cutoff date/spoiler scanning, negation-aware *ultra vires* checks, visible-ID provenance & fact–claim separation, and rationale–verdict coherence. First failure triggers one diagnostic-guided repair retry; second failure halts cleanly without mutating state and logs full traces.
3. **Intervention & Workbench Layer (`sanctions_demo/storage.py`, `web.py`, `static/`):**
   - LangGraph state engine persisted in SQLite (`checkpoint.sqlite`) with per-step `request.json`, `response.json`, `validation.json`, and `readable.md`.
   - SHA-256 canonical prefix hashing at `branch_after_index` for single-variable forks, paired branch comparison, and human-only post-lock Drawer 6 unlocking inside a strict-CSP FastAPI EN/ZH web workbench.

---

## 3. Dependencies & Environment

- **Python:** 3.10+ (tested on Python 3.11 / macOS)
- **Core packages (`requirements.txt`):** `fastapi`, `uvicorn`, `langgraph`, `pydantic`, `httpx`, `python-dotenv`

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 4. Launch & Zero-API-Key English Replay

Pre-run locked trajectories are bundled in `runs/` so reviewers and instructors can explore every visualization, step audit, paired branch diff, and unlocked Drawer 6 record **with zero external API keys**.

```bash
# Start the local web workbench (default port 8765)
.venv/bin/python -m sanctions_demo web --host 127.0.0.1 --port 8765
```

Open the English interface directly:
- **English Case Library & Replays:** `http://127.0.0.1:8765/?lang=en`
- **Section 301 (2018) EN Locked Replay (19/19 steps, paired at Step 9):**
  `http://127.0.0.1:8765/stage?run=v2run_20261208_183227_386952&lang=en`
- **Huawei Entity List (2019) EN Locked Replay (14/14 steps, paired at Step 1):**
  `http://127.0.0.1:8765/stage?run=v2run_20261208_183326_551960&lang=en`

*Clean-environment verification:* Tested via FastAPI `TestClient` with `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, and `LLM_API_KEY` unset (`public_demo=True, public_allow_live=False`): `/api/v2/catalog` returns 51 entries (15 EN), `/api/v2/runs` returns 8 bundled replays, and `GET /api/v2/compare` returns HTTP 200 with SHA-256 verification and unlocked Drawer 6 for both English pairs.

---

## 5. Model API Configuration (For Live Runs)

To run new live simulations or re-run the COLING 2027 evaluation scripts, configure any DeepSeek or OpenAI-compatible HTTPS endpoint via the web UI (**Model Config**, saved locally with `0600` permissions, never logged or returned to the UI) or via `.env`:

```bash
cp .env.example .env
# Edit .env with your own credentials (never commit .env):
# DEEPSEEK_API_KEY=your_key_here
# DEEPSEEK_BASE_URL=https://api.deepseek.com
# DEEPSEEK_MODEL=deepseek-flash
# (or OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL)
```

---

## 6. Custom Case Builder & Paired Counterfactual Comparison

1. **4-Step No-Code Case Builder:** Open **Create Case** in the web UI (or click **Load Sample**) to configure: (i) statutory track, cutoff date, mode (`strict_cutoff_eval` vs. `teaching_simulation`), and target items; (ii) dated pre-cutoff official fact cards; (iii) stakeholder roles, camps, and stances (at least one final authority); and (iv) paired perturbation parameters. Saving synthesizes a rule-valid execution plan automatically.
2. **Paired Branching & Drawer 6 Unlock:** From any run paused or completed past `branch_after_index`, click **+ Fork** to clone the frozen SQLite prefix with a single-variable perturbation. Once both paired branches complete and lock, click **Compare & Drawer 6 (2/2)** to inspect matching SHA-256 prefix hashes, item-level verdict diffs, and unlocked official Drawer 6 historical references.

---

## 7. Verification & Reproducing COLING 2027 Evaluation

### Offline Unit Tests & Rule Benchmarks (No API Key Required)

```bash
# 1. Run all 127 offline unit & regression tests (~5.9s)
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests

# 2. Rebuild the 51-entry deduplicated CASE_MANIFEST.csv
.venv/bin/python scripts/coling2027_eval/build_case_manifest.py

# 3. Run the 140-item bilingual guardrail precision/recall benchmark (R1–R7)
.venv/bin/python scripts/coling2027_eval/run_guardrail_eval.py
```

### Live Empirical Suite (Requires Valid API Key in `.env`)

All evaluation scripts are located under `scripts/coling2027_eval/` and follow the documented evaluation protocol in [`eval_artifacts/EVAL_PROTOCOL.md`](eval_artifacts/EVAL_PROTOCOL.md) (v2.0):

```bash
# Full v2 suite: Prompt-only MAS (A1p), remediated 7-case Exp A/B/C, 3-level & 5-dim accounting
.venv/bin/python scripts/coling2027_eval/run_final_v2_suite.py --skip-cross-model --workers 6

# Base scripts for Exp A/B, Exp C (15 paired replicates), Exp D (canary/recognition/twins), and 72-trial retry ablation
.venv/bin/python scripts/coling2027_eval/run_exp_ab.py
.venv/bin/python scripts/coling2027_eval/run_exp_c.py
.venv/bin/python scripts/coling2027_eval/run_exp_d.py
.venv/bin/python scripts/coling2027_eval/run_retry_ablation.py
```

### Archived Evaluation Artifacts

Protocol, leakage audit, institutional rule mapping, manifest, blinded single-reviewer annotations, and summary tables for all numbers reported in the COLING 2027 paper are bundled inside [`eval_artifacts/`](eval_artifacts/):
- [`eval_artifacts/EVAL_PROTOCOL.md`](eval_artifacts/EVAL_PROTOCOL.md) — Documented evaluation protocol (v2.0) & non-overlapping run ledger
- [`eval_artifacts/TEACHING_LEAKAGE_AUDIT.md`](eval_artifacts/TEACHING_LEAKAGE_AUDIT.md) — Line-by-line leakage audit & remediation of 7 teaching cases
- [`eval_artifacts/INSTITUTIONAL_RULE_MAPPING.md`](eval_artifacts/INSTITUTIONAL_RULE_MAPPING.md) — Official statutory/regulatory rule mapping & modeling boundaries
- [`eval_artifacts/CASE_MANIFEST.csv`](eval_artifacts/CASE_MANIFEST.csv) — Deduplicated 51-entry / 32-event inventory with official D6 locators
- [`eval_artifacts/CLAIM_EVIDENCE_MAP.md`](eval_artifacts/CLAIM_EVIDENCE_MAP.md) — Full claim-to-evidence traceability table
- [`eval_artifacts/coling2027_final_v2/`](eval_artifacts/coling2027_final_v2/) — Final v2 summary JSON & blank second human annotator packet (archived v1 pre-remediation summaries retained under `eval_artifacts/coling2027_revised/`)

---

## 8. License & Ethical Use Notice

- **License:** Released under the [MIT License](LICENSE).
- **Ethical Use:** TradeDocket is designed strictly for academic research in computational social science, NLP multi-agent auditing, and university instruction. Built-in inputs explicitly separate (i) dated pre-cutoff official public notices in Drawer 1 (plus clearly labeled instructional summaries in `teaching_simulation` cases), (ii) synthetic agent outputs tagged `simulated=true`, and (iii) post-cutoff public historical determinations stored exclusively in Drawer 6 for post-hoc human review (never exposed to runtime agents). Outputs must not be interpreted as legal advice, real-world policy forecasts, or regulatory-compliance guidance.
