# TradeWarSim

> **English** | [中文说明 (Chinese README)](README_ZH.md)

**An Auditable, Anti-Leakage Multi-Agent Sandbox for Institutional Trade-Conflict Simulation and Counterfactual Analysis**

> Official implementation accompanying our COLING 2027 System Demonstrations submission.

![TradeWarSim English Workbench](docs/ui_stage_en.jpg)

## Highlights

- **Switchable Statutory Procedure Engine**: One LangGraph--SQLite engine decouples an underlying 4-camp × 15-skill-card political-economy network from three switchable statutory tracks across **9 initiating jurisdictions** (U.S., EU, China, Japan, Canada, India, Indonesia, UK, and Mexico):
  1. **Administrative Tariffs (`tariff_301`)** — U.S. Section 301/232/201/421/GSP, EU anti-subsidy & rebalancing tariffs, China MOFCOM AD/CVD, Canada Section 53 surtaxes, India DGTR safeguards, UK TRA steel safeguards, and Mexico non-FTA decrees.
  2. **Export Controls / Entity List (`entity_list`)** — Confidential interagency reviews (U.S. BIS/ERC, Japan METI, China MOFCOM/GAC critical minerals, Indonesia ESDM nickel controls) without pre-enactment public hearings, followed by post-enactment TGL/license lobbying.
  3. **Legislative Sanctions Bills (`congress_bill`)** — U.S. Congress acts (H.R. 1042, CAATSA, PNTR), EU Anti-Coercion Instrument (ACI), and EU Carbon Border Adjustment Mechanism (CBAM).
- **6-Drawer RBAC Information Cabinet & Anti-Leakage Seals**: Enforces role-based information asymmetry (e.g., private domestic lobbying invisible to target governments; confidential reviews isolated in Drawer 5), strict temporal cutoff seals (`strict_cutoff_eval`), physically isolated Drawer 6 held-out historical outcomes, and entity/date-shifted anonymized control cases.
- **7 Deterministic Generation Guardrails**: Per-step validation of jurisdiction-parameterized subject-country attribution, stance consistency, input-grounded numeric whitelisting, post-cutoff date/spoiler blocking, ultra vires prevention (with clause-level negation awareness), evidence provenance, and rationale–decision coherence, paired with guardrail-guided self-repair.
- **SHA-256 Paired Counterfactual Branching**: Immutable pre-branch snapshots allow single-variable counterfactual forks; Drawer 6 real-world outcomes unlock for human researchers only after two paired branches complete and lock.
- **Interactive Bilingual Workbench (EN / 中文)**: Interactive SVG policy-interaction graph (with focus-first edge labels and immersive fullscreen mode), real-time item tug-of-war balance, step-by-step replay, 4-step no-code case wizard, and **51 curated cases (36 ZH + 15 full EN) linked to 141 held-out Drawer 6 official outcomes**.

## Quickstart (Zero-API-Key Replay Included)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Launch local web workbench (pre-run locked replays work without an API key)
python -m sanctions_demo web
# Open English UI directly: http://127.0.0.1:8765/?lang=en
```

To run new live simulations, configure any DeepSeek or OpenAI-compatible HTTPS endpoint either via the web UI (**Model Config**) or `.env`:

```bash
cp .env.example .env
# Set DEEPSEEK_API_KEY / DEEPSEEK_MODEL / DEEPSEEK_BASE_URL
# (or OPENAI_API_KEY / OPENAI_MODEL / OPENAI_BASE_URL)
```

## Verification & Reproducible Evaluation

```bash
# Run all 115 unit & regression tests (offline mock client, ~6s)
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests

# Audit the 51-case global catalog and completed runs (offline)
python scripts/eval_demo_benchmark.py --audit-existing

# Run strict-cutoff, anonymized, counterfactual fork, and Single-LLM baseline suite
python scripts/eval_demo_benchmark.py --run-suite --repeats 1
```

## Ethical Use Notice

TradeWarSim is designed strictly for computational social science research, NLP agent evaluation, and policy education. All historical cases use publicly available pre-cutoff official records. Outputs are explicitly marked `simulated=true` and must not be construed as legal advice, sanctions-evasion guidance, or real-time policy recommendations.
