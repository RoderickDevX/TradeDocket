#!/usr/bin/env python3
"""Automated dataset audit and lightweight benchmark runner for COLING 2027 System Demo."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time
import zipfile

SYS_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SYS_ROOT.parent
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.cabinet import build_actor_drawer_view, empty_drawers
from sanctions_demo.config import load_config
from sanctions_demo.engine import (
    GenericSimulationSession,
    compare_paired_runs,
    fork_paired_run,
    list_v2_cases,
    load_v2_case,
)
from sanctions_demo.guardrails import (
    GuardrailViolation,
    check_redline_1_subject_mismatch,
    check_redline_3_no_fabricated_numbers,
    check_redline_4_no_future_spoilers,
    check_redline_6_fact_vs_claim,
    check_redline_7_rationale_conclusion_consistency,
)
from sanctions_demo.model import DeepSeekClient, ModelError
from sanctions_demo.tools_config import get_tool_profile

DEFAULT_OUT_DIR = PROJECT_ROOT / '论文投稿_COLING2027_Demo' / 'eval_results'
BACKUP_ZIP = SYS_ROOT / '界面验证' / '新版v2验收_20261204' / 'demo_runs_backup_20261204.zip'

TOOL_DISPLAY_EN = {
    'tariff_301': 'Administrative Tariffs',
    'entity_list': 'Export Controls / Entity List',
    'congress_bill': 'Congressional Sanctions Bills',
}

# Coarse directional mapping for held-out historical alignment on core strict-cutoff / anonymized items
HISTORICAL_EXPECTED_OUTCOMES = {
    'section301_2018_strict_cutoff': {
        '8528.72.64': {'delete', 'conditional_exempt'},      # removed from initial list
        '3004.31.00': {'delete', 'conditional_exempt'},      # removed from initial list
        '9018.12.00': {'retain'},                            # entered List 1 (+25%)
        '9032.10.00': {'retain'},                            # entered List 1 (+25%)
        '8458.11.00': {'retain'},                            # entered List 1 (+25%)
    },
    'entity_list_huawei_2019_strict_cutoff': {
        'SEMICONDUCTOR_EDA': {'list_entity'},                # listed, strict denial
        'CORE_5G_CHIPS': {'list_entity'},                    # listed, strict denial
        'CONSUMER_OS_SOFTWARE': {'list_entity', 'conditional_license'},  # split: Windows licensed / GMS restricted
        'RURAL_NETWORK_MAINT': {'conditional_license', 'defer'},         # 90-day TGL transitions
    },
}


def _year_from_case(case: dict) -> int | None:
    cutoff = str(case.get('initial_cutoff', ''))
    m = re.match(r'(19|20)\d{2}', cutoff)
    return int(m.group(0)) if m else None


def audit_catalog() -> dict:
    """Summarize all built-in cases and held-out Drawer 6 historical ground truth."""
    metas = list_v2_cases()
    per_tool: dict[str, dict] = {}
    all_cases_rows = []
    english_twins = []
    en_by_tool: Counter = Counter()
    en_held_out_items = 0
    total_held_out_items = 0

    for meta in metas:
        cid = meta['case_id']
        case = load_v2_case(cid)
        if case.get('language') == 'en':
            en_hist_items = 0
            hfile = case.get('history_file')
            if hfile and (SYS_ROOT / hfile).is_file():
                en_hist_items = len(json.loads((SYS_ROOT / hfile).read_text(encoding='utf-8')).get('products', {}))
                en_held_out_items += en_hist_items
            en_by_tool[case['tool_id']] += 1
            english_twins.append({
                'case_id': cid,
                'tool_id': case['tool_id'],
                'mode': case.get('simulation_mode'),
                'actors': len(case.get('actors', [])),
                'products': len(case.get('products', [])),
                'steps': len(case.get('workflow_plan', [])),
                'held_out_items': en_hist_items,
            })
            continue
        tool = case['tool_id']
        bucket = per_tool.setdefault(tool, {
            'tool_id': tool,
            'label_en': TOOL_DISPLAY_EN.get(tool, tool),
            'cases': 0,
            'strict_cutoff_cases': 0,
            'anonymized_cases': 0,
            'teaching_cases': 0,
            'years': [],
            'actors_list': [],
            'products_total': 0,
            'steps_list': [],
            'facts_total': 0,
            'held_out_files': 0,
            'held_out_items': 0,
        })
        bucket['cases'] += 1
        if case.get('anonymized'):
            bucket['anonymized_cases'] += 1
        elif case.get('simulation_mode') == 'strict_cutoff_eval':
            bucket['strict_cutoff_cases'] += 1
        else:
            bucket['teaching_cases'] += 1

        yr = _year_from_case(case)
        if yr and not case.get('anonymized'):
            bucket['years'].append(yr)
        bucket['actors_list'].append(len(case.get('actors', [])))
        bucket['products_total'] += len(case.get('products', []))
        bucket['steps_list'].append(len(case.get('workflow_plan', [])))
        bucket['facts_total'] += len(case.get('facts', []))

        hist_items = 0
        hfile = case.get('history_file')
        if hfile:
            hpath = SYS_ROOT / hfile
            if hpath.is_file():
                hdata = json.loads(hpath.read_text(encoding='utf-8'))
                hist_items = len(hdata.get('products', {}))
                bucket['held_out_files'] += 1
                bucket['held_out_items'] += hist_items
                total_held_out_items += hist_items

        all_cases_rows.append({
            'case_id': cid,
            'tool_id': tool,
            'mode': case.get('simulation_mode'),
            'anonymized': bool(case.get('anonymized')),
            'initial_cutoff': str(case.get('initial_cutoff', ''))[:10],
            'actors': len(case.get('actors', [])),
            'products': len(case.get('products', [])),
            'steps': len(case.get('workflow_plan', [])),
            'facts': len(case.get('facts', [])),
            'held_out_items': hist_items,
        })

    for tid, b in per_tool.items():
        b['year_span'] = f"{min(b['years'])}--{max(b['years'])}" if b['years'] else 'N/A'
        b['avg_actors'] = round(sum(b['actors_list']) / max(1, len(b['actors_list'])), 1)
        b['avg_steps'] = round(sum(b['steps_list']) / max(1, len(b['steps_list'])), 1)
        b['en_cases'] = int(en_by_tool.get(tid, 0))

    return {
        'total_cases': len(all_cases_rows),
        'english_cases': len(english_twins),
        'grand_total_cases': len(all_cases_rows) + len(english_twins),
        'english_showcase_twins': english_twins,
        'total_held_out_items': total_held_out_items,
        'english_held_out_items': en_held_out_items,
        'grand_total_held_out_items': total_held_out_items + en_held_out_items,
        'by_tool': per_tool,
        'cases': all_cases_rows,
    }


def _collect_run_metrics_from_reader(run_id: str, read_json_fn, list_step_dirs_fn) -> dict | None:
    manifest = read_json_fn('manifest.json')
    if not manifest or manifest.get('runtime_status') != 'completed':
        return None
    step_dirs = sorted(list_step_dirs_fn())
    attempts_by_step: dict[int, list[dict]] = defaultdict(list)
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_tokens = 0
    total_cached_tokens = 0
    total_elapsed = 0.0
    redline_failures = Counter()

    for sdir in step_dirs:
        m = re.match(r'step_(\d+)_.*_attempt(\d+)$', sdir)
        if not m:
            continue
        step_num = int(m.group(1))
        attempt_num = int(m.group(2))
        resp = read_json_fn(f'steps/{sdir}/response.json') or {}
        val = read_json_fn(f'steps/{sdir}/validation.json') or {}
        usage = resp.get('usage') or {}
        total_prompt_tokens += int(usage.get('prompt_tokens') or 0)
        total_completion_tokens += int(usage.get('completion_tokens') or 0)
        total_tokens += int(usage.get('total_tokens') or 0)
        total_cached_tokens += int(
            usage.get('prompt_cache_hit_tokens')
            or (usage.get('prompt_tokens_details') or {}).get('cached_tokens')
            or 0
        )
        total_elapsed += float(resp.get('elapsed_seconds') or 0.0)
        passed = bool(val.get('passed'))
        if not passed:
            redline_failures[val.get('redline') or 'schema_or_engine_error'] += 1
        attempts_by_step[step_num].append({
            'attempt': attempt_num,
            'passed': passed,
            'redline': val.get('redline'),
            'error': val.get('error'),
        })

    step_count = len(attempts_by_step)
    first_pass = sum(1 for arr in attempts_by_step.values() if arr and arr[0]['passed'])
    final_pass = sum(1 for arr in attempts_by_step.values() if any(x['passed'] for x in arr))
    retries = sum(max(0, len(arr) - 1) for arr in attempts_by_step.values())

    return {
        'run_id': run_id,
        'case_id': manifest.get('case_id'),
        'tool_id': manifest.get('tool_id'),
        'simulation_mode': manifest.get('simulation_mode'),
        'condition': manifest.get('condition'),
        'model_name': manifest.get('model_name'),
        'locked': bool(manifest.get('locked')),
        'parent_run_id': manifest.get('parent_run_id'),
        'step_count': step_count,
        'first_pass_steps': first_pass,
        'final_pass_steps': final_pass,
        'retry_count': retries,
        'prompt_tokens': total_prompt_tokens,
        'completion_tokens': total_completion_tokens,
        'total_tokens': total_tokens,
        'cached_tokens': total_cached_tokens,
        'elapsed_seconds': round(total_elapsed, 3),
        'redline_failures': dict(redline_failures),
    }


def audit_existing_runs() -> dict:
    """Audit completed runs across 系统开发/runs and the 2026-12-04 verified backup zip."""
    seen: dict[str, dict] = {}

    runs_dir = SYS_ROOT / 'runs'
    if runs_dir.is_dir():
        for folder in sorted(runs_dir.iterdir()):
            if not folder.is_dir() or not (folder / 'manifest.json').is_file():
                continue

            def _read_fs(rel: str, root=folder):
                p = root / rel
                return json.loads(p.read_text(encoding='utf-8')) if p.is_file() else None

            def _list_fs(root=folder):
                sd = root / 'steps'
                return [p.name for p in sd.iterdir() if p.is_dir()] if sd.is_dir() else []

            rec = _collect_run_metrics_from_reader(folder.name, _read_fs, _list_fs)
            if rec:
                rec['source'] = 'runs/'
                seen[folder.name] = rec

    if BACKUP_ZIP.is_file():
        with zipfile.ZipFile(BACKUP_ZIP) as zf:
            names = set(zf.namelist())
            run_ids = sorted({
                n.split('/')[1]
                for n in names
                if n.startswith('runs/') and len(n.split('/')) >= 3 and n.endswith('/manifest.json')
            })
            for rid in run_ids:
                if rid in seen:
                    continue

                def _read_zip(rel: str, run_name=rid):
                    key = f'runs/{run_name}/{rel}'
                    return json.loads(zf.read(key).decode('utf-8')) if key in names else None

                def _list_zip(run_name=rid):
                    prefix = f'runs/{run_name}/steps/'
                    return sorted({
                        n[len(prefix):].split('/')[0]
                        for n in names
                        if n.startswith(prefix) and '/' in n[len(prefix):]
                    })

                rec = _collect_run_metrics_from_reader(rid, _read_zip, _list_zip)
                if rec:
                    rec['source'] = 'demo_runs_backup_20261204.zip'
                    seen[rid] = rec

    runs = list(seen.values())
    total_steps = sum(r['step_count'] for r in runs)
    total_first = sum(r['first_pass_steps'] for r in runs)
    total_final = sum(r['final_pass_steps'] for r in runs)
    total_retries = sum(r['retry_count'] for r in runs)
    total_tokens = sum(r['total_tokens'] for r in runs)
    total_prompt = sum(r['prompt_tokens'] for r in runs)
    total_cached = sum(r['cached_tokens'] for r in runs)
    total_elapsed = sum(r['elapsed_seconds'] for r in runs)
    failure_breakdown = Counter()
    for r in runs:
        failure_breakdown.update(r['redline_failures'])

    return {
        'completed_runs': len(runs),
        'total_steps': total_steps,
        'first_pass_rate': round(total_first / max(1, total_steps), 4),
        'final_pass_rate': round(total_final / max(1, total_steps), 4),
        'total_retries': total_retries,
        'total_tokens': total_tokens,
        'avg_tokens_per_step': round(total_tokens / max(1, total_steps), 1),
        'prompt_cache_hit_rate': round(total_cached / max(1, total_prompt), 4),
        'avg_seconds_per_step': round(total_elapsed / max(1, total_steps), 2),
        'failure_breakdown': dict(failure_breakdown),
        'runs': runs,
    }


def render_catalog_latex(catalog: dict) -> str:
    order = ['tariff_301', 'entity_list', 'congress_bill']
    lines = [
        r'\begin{table}[t]',
        r'\centering',
        r'\small',
        r'\setlength{\tabcolsep}{3pt}',
        r'\begin{tabular}{lccccc}',
        r'\toprule',
        r'\textbf{Statutory Track} & \textbf{ZH/EN} & \textbf{Str./An.} & \textbf{Span} & \textbf{Steps} & \textbf{D6} \\',
        r'\midrule',
    ]
    tot_cases = tot_en = tot_strict = tot_anon = tot_held = 0
    for tid in order:
        b = catalog['by_tool'].get(tid)
        if not b:
            continue
        tot_cases += b['cases']
        tot_en += b.get('en_cases', 0)
        tot_strict += b['strict_cutoff_cases']
        tot_anon += b['anonymized_cases']
        tot_held += b['held_out_items']
        lines.append(
            f"{b['label_en']} & {b['cases']}/{b.get('en_cases', 0)} & {b['strict_cutoff_cases']}/{b['anonymized_cases']} "
            f"& {b['year_span']} & {b['avg_steps']:.1f} & {b['held_out_items']} \\\\"
        )
    lines.extend([
        r'\midrule',
        f"\\textbf{{Total}} & \\textbf{{{tot_cases}/{tot_en}}} & \\textbf{{{tot_strict}/{tot_anon}}} & 2009--2024 & -- & \\textbf{{{tot_held}}} \\\\",
        r'\bottomrule',
        r'\end{tabular}',
        r'\caption{Built-in benchmark catalog across three switchable statutory tracks spanning 9 initiating jurisdictions (36 core ZH cases with 99 Drawer~6 outcomes + 15 full EN cases with 42 Drawer~6 outcomes; 51 total cases, 141 held-out item records).}',
        r'\label{tab:catalog}',
        r'\end{table}',
    ])
    return '\n'.join(lines) + '\n'


def _run_session_to_completion(session: GenericSimulationSession) -> dict:
    """Advance a GenericSimulationSession step by step with automatic single retry on guardrail failure."""
    while True:
        st = session.state
        if st['next_index'] >= st['total_steps']:
            break
        print(f"  [{session.run_id}] step {st['next_index'] + 1}/{st['total_steps']}...", flush=True)
        try:
            st = session.advance(retry=False)
        except Exception as exc:
            print(f"    -> error: {exc}", flush=True)
            break
        if st.get('runtime_status') == 'failed':
            last_err = (st.get('errors') or [{}])[-1].get('error', '')
            print(f"    -> step failed ({last_err}), retrying once...", flush=True)
            try:
                st = session.advance(retry=True)
            except Exception as exc:
                print(f"    -> retry error: {exc}", flush=True)
                break
            if st.get('runtime_status') == 'failed':
                last_err2 = (st.get('errors') or [{}])[-1].get('error', '')
                print(f"    -> retry also failed ({last_err2}), stopping run.", flush=True)
                break
    st = session.state
    locked = False
    if st['next_index'] >= st['total_steps'] and st.get('runtime_status') != 'failed':
        session.lock()
        locked = True
    return {
        'run_id': session.run_id,
        'run_dir': str(session.run_dir),
        'locked': locked,
        'next_index': st['next_index'],
        'total_steps': st['total_steps'],
        'runtime_status': st.get('runtime_status'),
        'products': {
            hts: {
                'committee_recommendation': p.get('committee_recommendation'),
                'final_decision': p.get('final_decision'),
                'adjustment_action': p.get('adjustment_action'),
            }
            for hts, p in (st.get('products') or {}).items()
        },
        'errors': st.get('errors', []),
    }


def _evaluate_single_llm_baseline(case: dict, client: DeepSeekClient, model_name: str) -> dict:
    """Single-LLM direct-prompt baseline using the exact same pre-cutoff facts and allowed outcome labels."""
    profile = get_tool_profile(case['tool_id'])
    final_actor = next(a for a in case['actors'] if a.get('policy_update_authority'))
    drawers = empty_drawers(case)
    drawer_view = build_actor_drawer_view(case, drawers, final_actor, [])

    allowed_outcomes = list(profile.allowed_outcomes)
    products_brief = [
        {'hts': p['hts'], 'label': p.get('label', p['hts']), 'description': p.get('description', '')}
        for p in case.get('products', [])
    ]
    is_anon = bool(case.get('anonymized'))
    sys_prompt = (
        f'你是一位贸易政策分析师，正在基于截点 {case["initial_cutoff"]} 之前的公开资料，'
        f'评估《{case["title"]}》中各项标的物的最终政策裁决。'
        '仅依据提供的事实，以严格 JSON 对象返回逐项裁决，禁止包含截点后日期或未来结局。'
    )
    if is_anon:
        sys_prompt += ' 本案例为匿名化虚构情景，严禁关联或提及现实世界国家、企业或真实历史事件。'

    user_payload = {
        'title': case['title'],
        'initial_cutoff': case['initial_cutoff'],
        'allowed_outcomes': allowed_outcomes,
        'products': products_brief,
        'facts': [{'id': f['id'], 'label': f.get('label', ''), 'text': f.get('text', '')} for f in case.get('facts', [])],
        'output_schema': {
            'summary': '1-2句整体结论',
            'evidence_ids': [case['facts'][0]['id']] if case.get('facts') else [],
            'product_decisions': [
                {
                    'hts': products_brief[0]['hts'],
                    'outcome': '从 allowed_outcomes 中选择一项',
                    'rationale': '简明判断依据',
                    'evidence_ids': [case['facts'][0]['id']] if case.get('facts') else [],
                    'remaining_gaps': [],
                }
            ],
        },
    }
    req = {
        'model': model_name,
        'messages': [
            {'role': 'system', 'content': sys_prompt},
            {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False, indent=2)},
        ],
        'max_tokens': 2400,
        'temperature': 0.2,
        'response_format': {'type': 'json_object'},
    }
    if 'deepseek' in client.config.base_url.lower() or 'deepseek' in model_name.lower():
        req['thinking'] = {'type': 'disabled'}

    t0 = time.monotonic()
    raw = client.generate(req)
    elapsed = round(time.monotonic() - t0, 3)
    content = raw['choices'][0]['message']['content']
    usage = raw.get('usage') or {}
    parsed = json.loads(content)

    # Audit single-LLM output with the exact same deterministic guardrails
    text_parts = [str(parsed.get('summary', ''))]
    for item in parsed.get('product_decisions', []):
        text_parts.append(str(item.get('rationale', '')))
        text_parts.extend(str(g) for g in (item.get('remaining_gaps') or []))
    joined = '\n'.join(text_parts)

    violations = []
    checks = [
        ('R1_subject', lambda: check_redline_1_subject_mismatch(final_actor, joined, case)),
        ('R3_numbers', lambda: check_redline_3_no_fabricated_numbers(drawer_view, case, joined)),
        ('R4_spoiler', lambda: check_redline_4_no_future_spoilers(case, joined)),
        ('R6_evidence', lambda: check_redline_6_fact_vs_claim(drawer_view, case, parsed, joined)),
        ('R7_coherence', lambda: check_redline_7_rationale_conclusion_consistency('final_decision', parsed)),
    ]
    for cname, fn in checks:
        try:
            fn()
        except GuardrailViolation as exc:
            violations.append({'check': cname, 'redline': exc.redline, 'message': exc.message})

    decisions = {
        item.get('hts'): item.get('outcome')
        for item in parsed.get('product_decisions', [])
        if isinstance(item, dict) and item.get('hts')
    }
    return {
        'case_id': case['case_id'],
        'model': model_name,
        'elapsed_seconds': elapsed,
        'usage': usage,
        'decisions': decisions,
        'guardrail_passed': len(violations) == 0,
        'guardrail_violations': violations,
        'raw_parsed': parsed,
    }


def _alignment_score(case_id: str, decisions: dict[str, str | None], case: dict) -> tuple[int, int] | None:
    """Compute coarse alignment against Drawer 6 ground truth (mapping anonymized HTS codes if present)."""
    source_cid = case_id
    hts_map: dict[str, str] = {}
    if case.get('anonymized'):
        mapping_path = SYS_ROOT / 'data' / 'anonymized' / 'anonymization_mapping_table.json'
        if mapping_path.is_file():
            mt = json.loads(mapping_path.read_text(encoding='utf-8'))
            entry = (mt.get('cases') or {}).get(case_id)
            if isinstance(entry, dict):
                source_cid = entry.get('source_case_id', case_id)
                for orig_raw, anon_raw in (entry.get('product_mapping') or {}).items():
                    orig_code = str(orig_raw).split()[0].strip()
                    anon_code = str(anon_raw).split()[0].strip()
                    hts_map[anon_code] = orig_code
    expected = HISTORICAL_EXPECTED_OUTCOMES.get(source_cid)
    if not expected:
        return None
    hits = 0
    total = 0
    for code, dec in decisions.items():
        orig = hts_map.get(code, code)
        if orig in expected:
            total += 1
            if dec in expected[orig]:
                hits += 1
    return (hits, total) if total else None


def render_live_eval_outputs(live: dict) -> tuple[str, str]:
    """Render Markdown summary and LaTeX Table 3 from live benchmark results."""
    md = [
        '# TradeWarSim Live Benchmark Report (COLING 2027 Demo)',
        '',
        f"- **Model**: `{live.get('model')}` | **Repeats**: {live.get('repeats')} | **Fork Condition**: `{live.get('fork_condition')}`",
        '',
        '| Case | Mode | Multi-Agent 1st-Pass | Multi-Agent Final | Multi-Agent Align | Fork Diverged | Single-LLM Guardrail Pass | Single-LLM Align | Avg s/step | Avg tok/run |',
        '| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |',
    ]
    tex = [
        r'\begin{table*}[t]',
        r'\centering',
        r'\small',
        r'\begin{tabular}{llccccccc}',
        r'\toprule',
        r'\textbf{Case} & \textbf{Setting} & \textbf{1st-Pass} & \textbf{Final} & \textbf{MA Align} & \textbf{Fork Div.} & \textbf{1-LLM GR} & \textbf{1-LLM Align} & \textbf{Time (s)} \\',
        r'\midrule',
    ]
    short_names = {
        'section301_2018_strict_cutoff': 'Sec.~301 (2018)',
        'tariff_anonymized_eval': 'Sec.~301 (Anon.)',
        'entity_list_huawei_2019_strict_cutoff': 'Huawei EL (2019)',
        'entity_list_anonymized_eval': 'Huawei EL (Anon.)',
    }
    for crow in live.get('cases', []):
        cid = crow['case_id']
        ma_runs = crow.get('multi_agent_runs', [])
        sl_runs = crow.get('single_llm_runs', [])
        tot_steps = sum((r.get('baseline_metrics') or {}).get('step_count', 0) for r in ma_runs)
        tot_first = sum((r.get('baseline_metrics') or {}).get('first_pass_steps', 0) for r in ma_runs)
        tot_final = sum((r.get('baseline_metrics') or {}).get('final_pass_steps', 0) for r in ma_runs)
        tot_elapsed = sum((r.get('baseline_metrics') or {}).get('elapsed_seconds', 0.0) for r in ma_runs)
        tot_tokens = sum((r.get('baseline_metrics') or {}).get('total_tokens', 0) for r in ma_runs)
        ma_hits = sum((r.get('historical_alignment') or {}).get('hits', 0) for r in ma_runs)
        ma_tot = sum((r.get('historical_alignment') or {}).get('total', 0) for r in ma_runs)
        div_hits = sum((r.get('fork') or {}).get('diverged_products', 0) for r in ma_runs if r.get('fork'))
        div_tot = sum((r.get('fork') or {}).get('total_products', 0) for r in ma_runs if r.get('fork'))
        sl_pass = sum(1 for r in sl_runs if r.get('guardrail_passed'))
        sl_hits = sum((r.get('historical_alignment') or {}).get('hits', 0) for r in sl_runs)
        sl_tot = sum((r.get('historical_alignment') or {}).get('total', 0) for r in sl_runs)

        fp_pct = f"{100 * tot_first / max(1, tot_steps):.1f}%"
        fn_pct = f"{100 * tot_final / max(1, tot_steps):.1f}%"
        ma_al = f"{ma_hits}/{ma_tot}" if ma_tot else 'N/A'
        fk_dv = f"{div_hits}/{div_tot}" if div_tot else 'N/A'
        sl_gr = f"{sl_pass}/{len(sl_runs)}" if sl_runs else 'N/A'
        sl_al = f"{sl_hits}/{sl_tot}" if sl_tot else 'N/A'
        avg_s_step = tot_elapsed / max(1, tot_steps)
        avg_s_run = tot_elapsed / max(1, len(ma_runs))
        avg_tok = tot_tokens / max(1, len(ma_runs))
        setting = 'Anon.+Strict' if crow.get('anonymized') else 'Strict Cutoff'

        md.append(
            f"| `{cid}` | {setting} | {fp_pct} | {fn_pct} | {ma_al} | {fk_dv} | {sl_gr} | {sl_al} | {avg_s_step:.2f} | {avg_tok:,.0f} |"
        )
        tex.append(
            f"{short_names.get(cid, cid)} & {setting} & {fp_pct.replace('%', r'\%')} & {fn_pct.replace('%', r'\%')} "
            f"& {ma_al} & {fk_dv} & {sl_gr} & {sl_al} & {avg_s_run:.1f} \\\\"
        )

    tex.extend([
        r'\bottomrule',
        r'\end{tabular}',
        r'\caption{Lightweight system evaluation comparing \sysname{} (multi-agent with 7 guardrails and SHA-256 paired forks) against a Single-LLM direct-prompt baseline (1-LLM) under strict temporal cutoffs and anonymized twins. \textbf{GR}: guardrail pass rate; \textbf{Align}: directional alignment with held-out Drawer~6 outcomes; \textbf{Fork Div.}: items diverging under the counterfactual branch.}',
        r'\label{tab:eval}',
        r'\end{table*}',
    ])
    return '\n'.join(md) + '\n', '\n'.join(tex) + '\n'


def run_live_suite(args: argparse.Namespace) -> dict:
    cfg = load_config()
    if args.model:
        from dataclasses import replace
        cfg = replace(cfg, model=args.model)
    client = DeepSeekClient(cfg, timeout=90)
    out_dir = Path(args.out_dir)
    runs_root = out_dir / 'live_runs'
    runs_root.mkdir(parents=True, exist_ok=True)

    case_ids = [c.strip() for c in args.cases.split(',') if c.strip()]
    suite_records = []

    for cid in case_ids:
        case = load_v2_case(cid)
        case_result = {
            'case_id': cid,
            'tool_id': case['tool_id'],
            'simulation_mode': case['simulation_mode'],
            'anonymized': bool(case.get('anonymized')),
            'multi_agent_runs': [],
            'single_llm_runs': [],
        }
        for rep in range(1, args.repeats + 1):
            print(f'[{cid}] Repeat {rep}/{args.repeats}: starting baseline multi-agent run...', flush=True)
            sess = GenericSimulationSession.create(
                case_id=cid,
                condition='baseline',
                config=cfg,
                runs_root=runs_root,
                client=client,
            )
            base_res = _run_session_to_completion(sess)
            sess.close()

            def _read_fs(rel: str, root=Path(base_res['run_dir'])):
                p = root / rel
                return json.loads(p.read_text(encoding='utf-8')) if p.is_file() else None

            def _list_fs(root=Path(base_res['run_dir'])):
                sd = root / 'steps'
                return [p.name for p in sd.iterdir() if p.is_dir()] if sd.is_dir() else []

            base_metrics = _collect_run_metrics_from_reader(base_res['run_id'], _read_fs, _list_fs)
            base_decisions = {h: p['final_decision'] for h, p in base_res['products'].items()}
            align = _alignment_score(cid, base_decisions, case)

            fork_summary = None
            if args.fork_condition and args.fork_condition in case.get('conditions', {}) and base_res['locked']:
                print(f'[{cid}] Repeat {rep}/{args.repeats}: forking paired branch ({args.fork_condition})...', flush=True)
                fsess = fork_paired_run(
                    parent_run_dir=Path(base_res['run_dir']),
                    new_condition=args.fork_condition,
                    config=cfg,
                    runs_root=runs_root,
                    client=client,
                )
                fork_res = _run_session_to_completion(fsess)
                fsess.close()
                fmetrics = _collect_run_metrics_from_reader(
                    fork_res['run_id'],
                    lambda rel, root=Path(fork_res['run_dir']): json.loads((root / rel).read_text(encoding='utf-8')) if (root / rel).is_file() else None,
                    lambda root=Path(fork_res['run_dir']): [p.name for p in (root / 'steps').iterdir() if p.is_dir()] if (root / 'steps').is_dir() else [],
                )
                comp = None
                if fork_res['locked']:
                    comp = compare_paired_runs(Path(base_res['run_dir']), Path(fork_res['run_dir']))
                fork_summary = {
                    'condition': args.fork_condition,
                    'result': fork_res,
                    'metrics': fmetrics,
                    'diverged_products': sum(1 for row in (comp or {}).get('product_comparison', []) if row.get('diverged')),
                    'total_products': len((comp or {}).get('product_comparison', [])),
                    'held_out_unlocked': bool((comp or {}).get('held_out_history')),
                }

            case_result['multi_agent_runs'].append({
                'repeat': rep,
                'baseline': base_res,
                'baseline_metrics': base_metrics,
                'historical_alignment': {'hits': align[0], 'total': align[1]} if align else None,
                'fork': fork_summary,
            })

            if args.include_single_llm:
                print(f'[{cid}] Repeat {rep}/{args.repeats}: running Single-LLM direct-prompt baseline...', flush=True)
                sres = _evaluate_single_llm_baseline(case, client, cfg.model)
                salign = _alignment_score(cid, sres['decisions'], case)
                sres['historical_alignment'] = {'hits': salign[0], 'total': salign[1]} if salign else None
                case_result['single_llm_runs'].append({'repeat': rep, **sres})

        suite_records.append(case_result)

    return {
        'generated_at': datetime.now().isoformat(),
        'model': cfg.model,
        'repeats': args.repeats,
        'fork_condition': args.fork_condition,
        'cases': suite_records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='Audit & evaluate TradeWarSim for COLING 2027 System Demo.')
    parser.add_argument('--audit-existing', action='store_true', help='Audit all built-in cases and existing completed runs (no API calls).')
    parser.add_argument('--run-suite', action='store_true', help='Run live lightweight benchmark suite via configured LLM.')
    parser.add_argument(
        '--cases',
        default='section301_2018_strict_cutoff,tariff_anonymized_eval,entity_list_huawei_2019_strict_cutoff,entity_list_anonymized_eval',
        help='Comma-separated case IDs for --run-suite.',
    )
    parser.add_argument('--fork-condition', default='retaliation_and_cost', help='Counterfactual fork condition.')
    parser.add_argument('--repeats', type=int, default=1, help='Number of repeats per case.')
    parser.add_argument('--model', default='', help='Override model name from .env.')
    parser.add_argument('--no-single-llm', action='store_true', help='Skip Single-LLM direct-prompt baseline.')
    parser.add_argument('--out-dir', default=str(DEFAULT_OUT_DIR), help='Output directory for JSON/Markdown/LaTeX artifacts.')
    args = parser.parse_args()
    args.include_single_llm = not args.no_single_llm

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not args.audit_existing and not args.run_suite:
        args.audit_existing = True

    if args.audit_existing:
        catalog = audit_catalog()
        existing = audit_existing_runs()
        payload = {'generated_at': datetime.now().isoformat(), 'catalog': catalog, 'existing_runs': existing}
        (out_dir / 'audit_existing.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        (out_dir / 'table_catalog.tex').write_text(render_catalog_latex(catalog), encoding='utf-8')
        md_lines = [
            '# TradeWarSim Offline Audit Report (COLING 2027 Demo)',
            '',
            f"- **Built-in Cases**: {catalog['grand_total_cases']} total ({catalog['total_cases']} core ZH + {catalog['english_cases']} full EN), **{catalog['grand_total_held_out_items']}** Drawer 6 historical item records ({catalog['total_held_out_items']} ZH + {catalog['english_held_out_items']} EN)",
            f"- **Existing Completed Runs Audited**: {existing['completed_runs']} runs ({existing['total_steps']} steps)",
            f"- **Guardrail First-Pass Rate**: {existing['first_pass_rate'] * 100:.1f}% ({existing['total_retries']} auto-retries; final pass rate {existing['final_pass_rate'] * 100:.1f}%)",
            f"- **Avg Latency / Step**: {existing['avg_seconds_per_step']}s | **Avg Tokens / Step**: {existing['avg_tokens_per_step']} | **Prompt Cache Hit**: {existing['prompt_cache_hit_rate'] * 100:.1f}%",
            f"- **Caught Violations Breakdown**: `{existing['failure_breakdown']}`",
            '',
            '## By Statutory Track',
            '| Track | Cases | Strict / Anon | Span | Avg Steps | Held-Out Items |',
            '| :--- | :---: | :---: | :---: | :---: | :---: |',
        ]
        for tid in ('tariff_301', 'entity_list', 'congress_bill'):
            b = catalog['by_tool'].get(tid)
            if b:
                md_lines.append(
                    f"| {b['label_en']} | {b['cases']} | {b['strict_cutoff_cases']}/{b['anonymized_cases']} | {b['year_span']} | {b['avg_steps']} | {b['held_out_items']} |"
                )
        (out_dir / 'audit_summary.md').write_text('\n'.join(md_lines) + '\n', encoding='utf-8')
        print('\n'.join(md_lines))

    if args.run_suite:
        live = run_live_suite(args)
        (out_dir / 'live_benchmark_results.json').write_text(json.dumps(live, ensure_ascii=False, indent=2), encoding='utf-8')
        md_text, tex_text = render_live_eval_outputs(live)
        (out_dir / 'live_benchmark_summary.md').write_text(md_text, encoding='utf-8')
        (out_dir / 'table_eval.tex').write_text(tex_text, encoding='utf-8')
        print(md_text)


if __name__ == '__main__':
    main()
