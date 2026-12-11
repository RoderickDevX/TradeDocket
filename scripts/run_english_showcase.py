#!/usr/bin/env python3
"""Run and lock paired English showcase simulations into 系统开发/runs/ for paper figures and screencast."""
from __future__ import annotations

import json
from pathlib import Path
import sys

SYS_ROOT = Path(__file__).resolve().parent.parent
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.config import load_config
from sanctions_demo.engine import GenericSimulationSession, compare_paired_runs, fork_paired_run
from sanctions_demo.model import DeepSeekClient


def run_to_lock(session: GenericSimulationSession) -> dict:
    while True:
        st = session.state
        if st['next_index'] >= st['total_steps']:
            break
        print(f"  [{session.run_id}] step {st['next_index'] + 1}/{st['total_steps']}...", flush=True)
        st = session.advance(retry=False)
        if st.get('runtime_status') == 'failed':
            print(f"    -> guardrail caught violation, auto-retrying step {st['next_index'] + 1}...", flush=True)
            st = session.advance(retry=True)
            if st.get('runtime_status') == 'failed':
                raise RuntimeError(f"Step failed after retry: {st.get('errors', [])[-1:]}")
    session.lock()
    st = session.state
    return {
        'run_id': session.run_id,
        'run_dir': str(session.run_dir),
        'steps': st['next_index'],
        'locked': True,
        'products': {k: v.get('final_decision') for k, v in (st.get('products') or {}).items()},
    }


def main() -> None:
    cfg = load_config()
    client = DeepSeekClient(cfg, timeout=90)
    runs_root = SYS_ROOT / 'runs'
    summary = {}

    jobs = [
        ('section301_2018_en_demo', 'domestic_cost_focus'),
        ('entity_list_huawei_2019_en_demo', 'retaliation_and_cost'),
    ]
    for case_id, fork_cond in jobs:
        print(f"=== Running English showcase: {case_id} (baseline + {fork_cond}) ===", flush=True)
        base_sess = GenericSimulationSession.create(
            case_id=case_id,
            condition='baseline',
            config=cfg,
            runs_root=runs_root,
            client=client,
        )
        base_info = run_to_lock(base_sess)
        base_sess.close()

        fork_sess = fork_paired_run(
            parent_run_dir=Path(base_info['run_dir']),
            new_condition=fork_cond,
            config=cfg,
            runs_root=runs_root,
            client=client,
        )
        fork_info = run_to_lock(fork_sess)
        fork_sess.close()

        cmp_res = compare_paired_runs(Path(base_info['run_dir']), Path(fork_info['run_dir']))
        summary[case_id] = {
            'baseline': base_info,
            'fork': {'condition': fork_cond, **fork_info},
            'branch_point_sha256': cmp_res.get('branch_point_sha256'),
            'diverged_products': [p['hts'] for p in cmp_res.get('product_comparison', []) if p.get('diverged')],
            'held_out_unlocked': bool(cmp_res.get('held_out_history')),
        }

    out_path = SYS_ROOT.parent / '论文投稿_COLING2027_Demo' / 'eval_results' / 'english_showcase_runs.json'
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
