#!/usr/bin/env python3
"""Experiment C: Shared-Prefix Paired Counterfactual vs. Natural Stochastic Variance (A, A', B).

Pre-registered design (EVAL_PROTOCOL.md):
- 3 representative English cases (1 per statutory track):
    1. section301_2018_en_demo (tariff_301, branch=9): B_cost=domestic_cost_focus, B_retal=foreign_retaliation
    2. entity_list_huawei_2019_en_demo (entity_list, branch=1): B_cost=domestic_cost_focus, B_retal=foreign_retaliation
    3. congress_uranium_2024_en_demo (congress_bill, branch=3): B_grid=grid_reliability_focus
- Each intervention B changes STRICTLY ONE variable (verified character-for-character on non-perturbed fields).
- 5 independent replicates per case:
    Each replicate runs a fresh shared prefix up to branch_after_index, hashes it with SHA-256,
    and forks identical-prefix continuations A (baseline), A' (baseline independent repeat), and B (single-variable fork).
- Computes D_final(A, A') vs D_final(A, B) AND secondary D_any(A, A') vs D_any(A, B).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from typing import Any

SYS_ROOT = Path(__file__).resolve().parents[2]
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.config import load_config
from sanctions_demo.engine import (
    GenericSimulationSession,
    fork_paired_run,
    load_v2_case,
    scenario_signature,
)
from sanctions_demo.model import DeepSeekClient
from sanctions_demo.persistence import read_json

from common import OUT_ROOT, score_historical_alignment

EXP_C_DIR = OUT_ROOT / 'exp_c'
SESSIONS_DIR = EXP_C_DIR / 'sessions'
REPLICATES_DIR = EXP_C_DIR / 'replicates'

EXP_C_SPECS: list[tuple[str, list[str]]] = [
    ('section301_2018_en_demo', ['domestic_cost_focus', 'foreign_retaliation']),
    ('entity_list_huawei_2019_en_demo', ['domestic_cost_focus', 'foreign_retaliation']),
    ('congress_uranium_2024_en_demo', ['grid_reliability_focus']),
]


def _advance_until(sess: GenericSimulationSession, target_index: int | None = None) -> tuple[bool, int, int, float]:
    calls = 0
    retries = 0
    t0 = time.monotonic()
    while True:
        st = sess.state
        limit = target_index if target_index is not None else st['total_steps']
        if st['next_index'] >= limit:
            break
        calls += 1
        st = sess.advance(retry=False)
        if st.get('runtime_status') == 'failed':
            retries += 1
            calls += 1
            st = sess.advance(retry=True)
            if st.get('runtime_status') == 'failed':
                return False, calls, retries, round(time.monotonic() - t0, 3)
    ok = True
    if target_index is None:
        st = sess.state
        if st['next_index'] >= st['total_steps'] and st.get('runtime_status') != 'failed':
            sess.lock()
        else:
            ok = False
    return ok, calls, retries, round(time.monotonic() - t0, 3)


def _extract_branch_products(run_dir: Path) -> dict[str, dict[str, Any]]:
    st = read_json(run_dir / 'state_latest.json')
    out = {}
    for hts, p in (st.get('products') or {}).items():
        out[hts] = {
            'committee_recommendation': p.get('committee_recommendation'),
            'final_decision': p.get('final_decision'),
            'additional_rate_pct': p.get('additional_rate_pct'),
            'adjustment_action': p.get('adjustment_action'),
        }
    return out


def _branch_tokens(run_dir: Path, start_step_1based: int) -> dict[str, int]:
    acc = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0, 'cached_tokens': 0}
    sdir = run_dir / 'steps'
    if not sdir.is_dir():
        return acc
    for d in sorted(sdir.iterdir()):
        if not d.is_dir():
            continue
        parts = d.name.split('_')
        if len(parts) < 2 or not parts[1].isdigit():
            continue
        if int(parts[1]) < start_step_1based:
            continue
        rp = d / 'response.json'
        if rp.is_file():
            u = (read_json(rp) or {}).get('usage') or {}
            acc['prompt_tokens'] += int(u.get('prompt_tokens') or 0)
            acc['completion_tokens'] += int(u.get('completion_tokens') or 0)
            acc['total_tokens'] += int(u.get('total_tokens') or 0)
            acc['cached_tokens'] += int(
                u.get('prompt_cache_hit_tokens')
                or (u.get('prompt_tokens_details') or {}).get('cached_tokens')
                or 0
            )
    return acc


def _compare_products(prod_a: dict[str, dict], prod_b: dict[str, dict]) -> dict[str, Any]:
    fields = ('committee_recommendation', 'final_decision', 'additional_rate_pct', 'adjustment_action')
    comparable = 0
    diff_final = 0
    diff_any = 0
    per_item = {}
    for hts, pa in prod_a.items():
        pb = prod_b.get(hts, {})
        if pa.get('final_decision') is None or pb.get('final_decision') is None:
            per_item[hts] = {'comparable': False, 'a_final': pa.get('final_decision'), 'b_final': pb.get('final_decision')}
            continue
        comparable += 1
        fd = pa.get('final_decision') != pb.get('final_decision')
        any_d = [f for f in fields if pa.get(f) != pb.get(f)]
        if fd:
            diff_final += 1
        if any_d:
            diff_any += 1
        per_item[hts] = {
            'comparable': True,
            'a_final': pa.get('final_decision'),
            'b_final': pb.get('final_decision'),
            'final_differs': fd,
            'any_fields_differ': any_d,
        }
    return {
        'comparable_items': comparable,
        'diff_final_items': diff_final,
        'D_final': round(diff_final / max(1, comparable), 4) if comparable else None,
        'diff_any_items': diff_any,
        'D_any': round(diff_any / max(1, comparable), 4) if comparable else None,
        'per_item': per_item,
    }


def _config_diff(case: dict, cond_a: str, cond_b: str) -> dict[str, Any]:
    ca = case['conditions'][cond_a]
    cb = case['conditions'][cond_b]
    skill_diffs = []
    for i, st in enumerate(case['workflow_plan'], 1):
        cmap = st.get('condition_skill_map') or {}
        sa = cmap.get(cond_a, st['skill_code'])
        sb = cmap.get(cond_b, st['skill_code'])
        if sa != sb:
            skill_diffs.append({'step': i, 'actor_id': st['actor_id'], 'from': sa, 'to': sb})
    return {
        'committee_instruction_changed': ca.get('committee_instruction', '') != cb.get('committee_instruction', ''),
        'foreign_instruction_changed': ca.get('foreign_instruction', '') != cb.get('foreign_instruction', ''),
        'skill_diffs': skill_diffs,
        'ci_a': ca.get('committee_instruction', ''),
        'ci_b': cb.get('committee_instruction', ''),
        'fi_a': ca.get('foreign_instruction', ''),
        'fi_b': cb.get('foreign_instruction', ''),
    }


def run_replicate(case_id: str, b_conditions: list[str], rep: int, cfg, resume: bool) -> dict[str, Any]:
    REPLICATES_DIR.mkdir(parents=True, exist_ok=True)
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = REPLICATES_DIR / f'{case_id}__rep{rep}.json'
    if resume and out_file.is_file():
        print(f'[SKIP Exp C] {case_id} rep {rep}', flush=True)
        return json.loads(out_file.read_text(encoding='utf-8'))

    print(f'[START Exp C] {case_id} rep {rep}', flush=True)
    case = load_v2_case(case_id)
    branch_idx = int(case['branch_after_index'])
    client = DeepSeekClient(cfg, timeout=90)

    # 1. Create baseline session, advance to branch_idx (seals branch_point_snapshot.json with SHA-256), then finish A
    sess_a = GenericSimulationSession.create(
        case_id=case_id, condition='baseline', config=cfg, runs_root=SESSIONS_DIR, client=client
    )
    ok_pre, calls_pre, ret_pre, sec_pre = _advance_until(sess_a, target_index=branch_idx)
    snap_path = sess_a.run_dir / 'branch_point_snapshot.json'
    if not ok_pre or not snap_path.is_file():
        sess_a.close()
        res = {'case_id': case_id, 'repeat': rep, 'prefix_ok': False, 'error': 'Prefix failed before branch point'}
        out_file.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
        return res

    branch_sha = read_json(snap_path)['branch_point_sha256']
    ok_a, calls_a, ret_a, sec_a = _advance_until(sess_a, target_index=None)
    run_a_dir = sess_a.run_dir
    run_a_id = sess_a.run_id
    sig_a = scenario_signature(case, sess_a.state, branch_idx)
    sess_a.close()
    prod_a = _extract_branch_products(run_a_dir)

    # 2. Fork A' (identical baseline condition from the exact same SHA-256 snapshot!)
    sess_ap = fork_paired_run(
        parent_run_dir=run_a_dir, new_condition='baseline', config=cfg, runs_root=SESSIONS_DIR, client=client
    )
    ok_ap, calls_ap, ret_ap, sec_ap = _advance_until(sess_ap, target_index=None)
    run_ap_dir = sess_ap.run_dir
    run_ap_id = sess_ap.run_id
    sha_ap = read_json(run_ap_dir / 'manifest.json').get('branch_point_sha256')
    sig_ap = scenario_signature(case, sess_ap.state, branch_idx)
    sess_ap.close()
    prod_ap = _extract_branch_products(run_ap_dir)

    # 3. Fork each single-variable intervention B
    b_results = {}
    for cond in b_conditions:
        sess_b = fork_paired_run(
            parent_run_dir=run_a_dir, new_condition=cond, config=cfg, runs_root=SESSIONS_DIR, client=client
        )
        ok_b, calls_b, ret_b, sec_b = _advance_until(sess_b, target_index=None)
        run_b_dir = sess_b.run_dir
        run_b_id = sess_b.run_id
        sha_b = read_json(run_b_dir / 'manifest.json').get('branch_point_sha256')
        sig_b = scenario_signature(case, sess_b.state, branch_idx)
        sess_b.close()
        prod_b = _extract_branch_products(run_b_dir)

        b_results[cond] = {
            'condition': cond,
            'run_id': run_b_id,
            'completed': ok_b,
            'sha256_matches_prefix': (sha_b == branch_sha),
            'scenario_signature': sig_b,
            'scenario_differs_from_A': (sig_b != sig_a),
            'config_diff': _config_diff(case, 'baseline', cond),
            'calls_post_branch': calls_b,
            'retries_post_branch': ret_b,
            'seconds_post_branch': sec_b,
            'tokens_post_branch': _branch_tokens(run_b_dir, branch_idx + 1),
            'products': prod_b,
            'compare_A_vs_B': _compare_products(prod_a, prod_b),
            'compare_Ap_vs_B': _compare_products(prod_ap, prod_b),
        }

    res = {
        'case_id': case_id,
        'tool_id': case['tool_id'],
        'repeat': rep,
        'model': cfg.model,
        'temperature': 0.2,
        'branch_after_index': branch_idx,
        'branch_point_sha256': branch_sha,
        'prefix_ok': True,
        'prefix_calls': calls_pre,
        'prefix_retries': ret_pre,
        'prefix_seconds': sec_pre,
        'prefix_tokens': _branch_tokens(run_a_dir, 1),
        'branch_A': {
            'run_id': run_a_id,
            'completed': ok_a,
            'scenario_signature': sig_a,
            'calls_post_branch': calls_a,
            'retries_post_branch': ret_a,
            'seconds_post_branch': sec_a,
            'tokens_post_branch': _branch_tokens(run_a_dir, branch_idx + 1),
            'products': prod_a,
            'alignment': score_historical_alignment(case_id, {h: p['final_decision'] for h, p in prod_a.items()}),
        },
        'branch_Ap': {
            'run_id': run_ap_id,
            'completed': ok_ap,
            'sha256_matches_prefix': (sha_ap == branch_sha),
            'scenario_signature': sig_ap,
            'scenario_identical_to_A': (sig_ap == sig_a),
            'calls_post_branch': calls_ap,
            'retries_post_branch': ret_ap,
            'seconds_post_branch': sec_ap,
            'tokens_post_branch': _branch_tokens(run_ap_dir, branch_idx + 1),
            'products': prod_ap,
        },
        'natural_variance_A_vs_Ap': _compare_products(prod_a, prod_ap),
        'interventions': b_results,
    }
    out_file.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
    nv = res['natural_variance_A_vs_Ap']
    b_str = ' '.join(f"{k}:Df={v['compare_A_vs_B']['D_final']}/Da={v['compare_A_vs_B']['D_any']}" for k, v in b_results.items())
    print(f'[DONE Exp C]  {case_id} rep {rep} | A vs A\' Df={nv["D_final"]} Da={nv["D_any"]} | {b_str}', flush=True)
    return res


def summarize_exp_c(replicates: list[dict[str, Any]]) -> dict[str, Any]:
    by_case: dict[str, list[dict[str, Any]]] = {}
    for r in replicates:
        by_case.setdefault(r['case_id'], []).append(r)

    summary = {}
    for cid, rows in by_case.items():
        valid = [r for r in rows if r.get('prefix_ok') and r['branch_A']['completed'] and r['branch_Ap']['completed']]
        aa_df = [r['natural_variance_A_vs_Ap']['D_final'] for r in valid if r['natural_variance_A_vs_Ap']['D_final'] is not None]
        aa_da = [r['natural_variance_A_vs_Ap']['D_any'] for r in valid if r['natural_variance_A_vs_Ap']['D_any'] is not None]
        aa_df_num = sum(r['natural_variance_A_vs_Ap']['diff_final_items'] for r in valid)
        aa_da_num = sum(r['natural_variance_A_vs_Ap']['diff_any_items'] for r in valid)
        aa_den = sum(r['natural_variance_A_vs_Ap']['comparable_items'] for r in valid)

        inter_summary = {}
        all_conds = sorted({k for r in valid for k in r.get('interventions', {}).keys()})
        for cond in all_conds:
            c_rows = [r['interventions'][cond] for r in valid if cond in r.get('interventions', {}) and r['interventions'][cond]['completed']]
            ab_df = [x['compare_A_vs_B']['D_final'] for x in c_rows if x['compare_A_vs_B']['D_final'] is not None]
            ab_da = [x['compare_A_vs_B']['D_any'] for x in c_rows if x['compare_A_vs_B']['D_any'] is not None]
            ab_df_num = sum(x['compare_A_vs_B']['diff_final_items'] for x in c_rows)
            ab_da_num = sum(x['compare_A_vs_B']['diff_any_items'] for x in c_rows)
            ab_den = sum(x['compare_A_vs_B']['comparable_items'] for x in c_rows)
            inter_summary[cond] = {
                'completed_replicates': len(c_rows),
                'all_sha256_verified': all(x['sha256_matches_prefix'] for x in c_rows),
                'D_final_counts': f'{ab_df_num}/{ab_den}',
                'D_final_mean': round(sum(ab_df) / max(1, len(ab_df)), 4) if ab_df else None,
                'D_final_range': [min(ab_df), max(ab_df)] if ab_df else None,
                'D_any_counts': f'{ab_da_num}/{ab_den}',
                'D_any_mean': round(sum(ab_da) / max(1, len(ab_da)), 4) if ab_da else None,
                'D_any_range': [min(ab_da), max(ab_da)] if ab_da else None,
            }

        summary[cid] = {
            'total_replicates': len(rows),
            'completed_AA_replicates': len(valid),
            'all_sha256_verified': all(r['branch_Ap']['sha256_matches_prefix'] for r in valid),
            'natural_D_final_counts': f'{aa_df_num}/{aa_den}',
            'natural_D_final_mean': round(sum(aa_df) / max(1, len(aa_df)), 4) if aa_df else None,
            'natural_D_final_range': [min(aa_df), max(aa_df)] if aa_df else None,
            'natural_D_any_counts': f'{aa_da_num}/{aa_da_num if False else aa_den}',
            'natural_D_any_mean': round(sum(aa_da) / max(1, len(aa_da)), 4) if aa_da else None,
            'natural_D_any_range': [min(aa_da), max(aa_da)] if aa_da else None,
            'interventions': inter_summary,
        }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description='Run Experiment C: Paired Counterfactual vs Natural Variance.')
    parser.add_argument('--replicates', type=int, default=5)
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--resume', action='store_true', default=True)
    parser.add_argument('--no-resume', dest='resume', action='store_false')
    args = parser.parse_args()

    cfg = load_config()
    jobs = [(cid, conds, rep) for cid, conds in EXP_C_SPECS for rep in range(1, args.replicates + 1)]
    print(f'Scheduled {len(jobs)} Exp C replicates (model={cfg.model}, workers={args.workers})', flush=True)

    replicates = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(run_replicate, cid, conds, rep, cfg, args.resume): (cid, rep) for cid, conds, rep in jobs}
        for fut in as_completed(futs):
            cid, rep = futs[fut]
            try:
                replicates.append(fut.result())
            except Exception as exc:
                print(f'[ERROR Exp C] {cid} rep {rep}: {exc}', flush=True)

    summary = summarize_exp_c(replicates)
    EXP_C_DIR.mkdir(parents=True, exist_ok=True)
    (EXP_C_DIR / 'exp_c_summary.json').write_text(
        json.dumps({'generated_at': datetime.now().isoformat(), 'model': cfg.model, 'summary': summary}, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )
    print('\n=== EXP C SUMMARY ===')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
