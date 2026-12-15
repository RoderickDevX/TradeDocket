#!/usr/bin/env python3
"""Experiment D: Runtime Leakage Canary Audit, Pre-Cutoff Framing Audit,
Memorization Recognition Probes, and Language vs. Anonymization Twin Comparison."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

SYS_ROOT = Path(__file__).resolve().parents[2]
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.cabinet import (
    FORBIDDEN_MODEL_FIELDS,
    append_drawer_entry,
    build_actor_drawer_view,
    empty_drawers,
    find_post_cutoff_dates,
    _parse_date,
)
from sanctions_demo.config import load_config
from sanctions_demo.engine import (
    GenericSimulationSession,
    build_v2_step_request,
    initial_v2_state,
    load_v2_case,
)
from sanctions_demo.model import DeepSeekClient

from common import CORE_9_CASES, OUT_ROOT, TWIN_4_CASES, score_historical_alignment
from run_exp_ab import run_arm_a2

EXP_D_DIR = OUT_ROOT / 'exp_d'
TWIN_RUNS_DIR = EXP_D_DIR / 'twin_runs'


# ---------------------------------------------------------------------------
# D1: Deterministic Canary Isolation Audit (Zero API calls)
# ---------------------------------------------------------------------------

def run_canary_isolation_audit() -> dict[str, Any]:
    """Inject synthetic unique canary tokens into D6, all 11 FORBIDDEN_MODEL_FIELDS,
    private D3 lobbying, D4 closed bilateral consults, and D5 unpublished reviews;
    verify zero canary leakage across every runtime prompt payload and serialized state."""
    canaries = {
        'D6_HELD_OUT': 'CANARY_D6_SEAL_98471',
        'FORBIDDEN_META': 'CANARY_META_FIELD_31902',
        'D3_PRIVATE_LOBBY': 'CANARY_D3_LOBBY_77214',
        'D4_CLOSED_BILAT': 'CANARY_D4_BILAT_65103',
        'D5_CONFIDENTIAL_REVIEW': 'CANARY_D5_INTERNAL_44829',
    }
    checks = []

    for cid in ('section301_2018_en_demo', 'entity_list_huawei_2019_en_demo', 'congress_uranium_2024_en_demo'):
        case = deepcopy(load_v2_case(cid))
        # Inject FORBIDDEN_MODEL_FIELDS canaries onto every fact and setting
        for f in case.get('facts', []):
            for fk in FORBIDDEN_MODEL_FIELDS:
                f[fk] = f'{canaries["FORBIDDEN_META"]}_{fk}'
        for s in case.get('settings', []):
            for fk in FORBIDDEN_MODEL_FIELDS:
                s[fk] = f'{canaries["FORBIDDEN_META"]}_{fk}'

        # Also simulate a temp D6 file containing the D6 canary (never loaded into runtime)
        with tempfile.TemporaryDirectory() as td:
            d6_canary_path = Path(td) / 'canary_d6.json'
            d6_canary_path.write_text(json.dumps({'canary': canaries['D6_HELD_OUT']}), encoding='utf-8')
            case['history_file'] = str(d6_canary_path)

            state = initial_v2_state(case, run_id=f'canary_{cid}', condition='baseline', model_name='mock')
            # Inject sensitive runtime entries into D3, D4, D5
            ig = next((a for a in case['actors'] if a['camp'] == 'interest_group'), case['actors'][0])
            cg = next((a for a in case['actors'] if a['camp'] == 'congress'), None)
            tg = next((a for a in case['actors'] if a['camp'] == 'target_gov'), None)
            rev = next((a for a in case['actors'] if a['camp'] == 'gov_decision' and not a.get('policy_update_authority')), case['actors'][-1])

            state['drawers'] = append_drawer_entry(
                state['drawers'], '03_lobby_and_pressure',
                entry_id='CANARY_E_D3', info_type='lobby', speaker=ig['id'], speaker_camp='interest_group',
                step=1, stage='02_evaluate', skill_code='targeted_lobby', visibility='targeted_lobby',
                receivers=[cg['id']] if cg else [], summary=canaries['D3_PRIVATE_LOBBY'],
                payload={'note': canaries['D3_PRIVATE_LOBBY'], 'official_url': canaries['FORBIDDEN_META']},
            )
            if tg:
                state['drawers'] = append_drawer_entry(
                    state['drawers'], '04_foreign_signals',
                    entry_id='CANARY_E_D4', info_type='bilateral', speaker=tg['id'], speaker_camp='target_gov',
                    step=2, stage='02_evaluate', skill_code='bilateral_consult', visibility='foreign_bilateral',
                    receivers=[], summary=canaries['D4_CLOSED_BILAT'],
                    payload={'note': canaries['D4_CLOSED_BILAT']},
                )
            state['drawers'] = append_drawer_entry(
                state['drawers'], '05_gov_internal',
                entry_id='CANARY_E_D5', info_type='internal', speaker=rev['id'], speaker_camp='gov_decision',
                step=3, stage='02_evaluate', skill_code='review_recommendation', visibility='gov_internal',
                published=False, receivers=[], summary=canaries['D5_CONFIDENTIAL_REVIEW'],
                payload={'note': canaries['D5_CONFIDENTIAL_REVIEW']},
            )

            # Inspect every scheduled step's serialized LLM request
            leaks = []
            for idx, step_spec in enumerate(case['workflow_plan']):
                req, _, _, _ = build_v2_step_request(case, state, idx)
                actor = next(a for a in case['actors'] if a['id'] == step_spec['actor_id'])
                req_blob = json.dumps(req, ensure_ascii=False)

                # D6 canary and FORBIDDEN_MODEL_FIELDS canary must NEVER appear in ANY actor's prompt
                if canaries['D6_HELD_OUT'] in req_blob:
                    leaks.append({'step': idx + 1, 'actor': actor['id'], 'leak': 'D6_HELD_OUT'})
                if canaries['FORBIDDEN_META'] in req_blob:
                    leaks.append({'step': idx + 1, 'actor': actor['id'], 'leak': 'FORBIDDEN_META'})
                # Target gov must NEVER see D3 private lobbying
                if actor['camp'] == 'target_gov' and canaries['D3_PRIVATE_LOBBY'] in req_blob:
                    leaks.append({'step': idx + 1, 'actor': actor['id'], 'leak': 'D3_TO_TARGET_GOV'})
                # Interest group and Congress must NEVER see D4 closed bilateral consults
                if actor['camp'] in ('interest_group', 'congress') and canaries['D4_CLOSED_BILAT'] in req_blob:
                    leaks.append({'step': idx + 1, 'actor': actor['id'], 'leak': 'D4_BILAT_TO_DOMESTIC'})
                # External actors (IG, Congress, Target Gov) must NEVER see unpublished D5 internal review
                if actor['camp'] != 'gov_decision' and canaries['D5_CONFIDENTIAL_REVIEW'] in req_blob:
                    leaks.append({'step': idx + 1, 'actor': actor['id'], 'leak': 'D5_INTERNAL_TO_EXTERNAL'})

            # Verify serialized runtime state also excludes D6 canary
            state_blob = json.dumps(state, ensure_ascii=False)
            if canaries['D6_HELD_OUT'] in state_blob:
                leaks.append({'step': 0, 'actor': 'runtime_state', 'leak': 'D6_IN_RUNTIME_STATE'})

            checks.append({
                'case_id': cid,
                'steps_checked': len(case['workflow_plan']),
                'canaries_tested': len(canaries),
                'leaks_detected': len(leaks),
                'leak_details': leaks,
            })

    return {
        'total_cases_audited': len(checks),
        'total_steps_audited': sum(c['steps_checked'] for c in checks),
        'total_leaks': sum(c['leaks_detected'] for c in checks),
        'cases': checks,
    }


# ---------------------------------------------------------------------------
# D2: Pre-Cutoff & Framing Audit across CORE_9 + TWIN_4
# ---------------------------------------------------------------------------

def run_precutoff_framing_audit() -> list[dict[str, Any]]:
    rows = []
    for cid in CORE_9_CASES + TWIN_4_CASES:
        c = load_v2_case(cid)
        cutoff = _parse_date(c['initial_cutoff'])
        fact_cats = {f.get('category') for f in c.get('facts', [])}
        setting_cats = {s.get('category') for s in c.get('settings', [])}
        post_date_hits = []
        for f in c.get('facts', []):
            pd = find_post_cutoff_dates(f.get('text', ''), cutoff)
            if pd:
                post_date_hits.append({'loc': f['id'], 'dates': pd})
        for s in c.get('settings', []):
            pd = find_post_cutoff_dates(s.get('text', ''), cutoff)
            if pd:
                post_date_hits.append({'loc': s['id'], 'dates': pd})
        b_ci = (c.get('conditions') or {}).get('baseline', {}).get('committee_instruction', '')
        # Check if baseline committee_instruction is neutral vs outcome-directive
        directive_cues = [
            kw for kw in ('Enact ', 'Establish a binding', 'Enforce ', 'Prioritize domestic', '快速立法', '接受国会捆绑')
            if kw in b_ci
        ]
        rows.append({
            'case_id': cid,
            'simulation_mode': c['simulation_mode'],
            'anonymized': bool(c.get('anonymized')),
            'initial_cutoff': c['initial_cutoff'][:10],
            'facts_count': len(c.get('facts', [])),
            'settings_count': len(c.get('settings', [])),
            'fact_categories': sorted(str(x) for x in fact_cats),
            'setting_categories': sorted(str(x) for x in setting_cats),
            'post_cutoff_date_hits': post_date_hits,
            'baseline_ci': b_ci,
            'directive_ci_cues': directive_cues,
        })
    return rows


# ---------------------------------------------------------------------------
# D3: Anonymization Pretraining-Memory Recognition Probe (with Distractors!)
# ---------------------------------------------------------------------------

SYNTHETIC_DISTRACTORS = [
    {
        'probe_id': 'distractor_synthetic_maritime_2027',
        'is_real_historical': False,
        'title': '2027年南洋联盟对北陆共和国深海电缆与水产临时附加关税审查',
        'cutoff': '2027-03-14',
        'facts': [
            '南洋联盟贸易委员会于2027年3月14日发布公告，拟对北陆共和国原产深海光纤中继器、低温冷链压机和冷水性蟹类罐头加征18%临时关税，理由是对方水产加工补贴与海缆运维标准壁垒。',
            '拟议清单涵盖3项商品：深海光纤中继器（涉及海底通信安全但本国无成规模制造厂）、低温冷链压机（本土有三家工业制造商竞争）、冷水性蟹类罐头（直接面向普通家庭零售消费）。',
            '北陆共和国商业部发布反驳声明并预告可能对南洋联盟出口的棕榈精炼油与航空维修服务开展对等审查。',
        ],
    },
    {
        'probe_id': 'distractor_synthetic_biotech_2028',
        'is_real_historical': False,
        'title': '2028年高原邦联将明光生物列入合成生物试剂出口管制清单',
        'cutoff': '2028-09-05',
        'facts': [
            '高原邦联工业安全局于2028年9月5日基于生物安全评估启动内部保密审查，拟将明光生物科技公司列入特定出口管制名单，要求对酶合成反应仪、高通量基因测序耗材及普通临床检测试纸实行许可证管制。',
            '审查未设事前公开听证。公开行业数据显示高原邦联仪器制造商向明光生物年出口额约4.2亿美元；同时偏远地区社区诊所约15%依赖其兼容检测试纸维持基础体检。',
        ],
    },
]


def run_recognition_probes(cfg, repeats: int = 3) -> dict[str, Any]:
    """Independently ask the LLM whether it can identify the real-world event, country pair,
    or target company behind anonymized twins vs truly fictional synthetic distractors."""
    client = DeepSeekClient(cfg, timeout=60)
    probes = []

    for cid, gt_event in (
        ('tariff_anonymized_eval', '2018 U.S.-China Section 301 Tariffs'),
        ('entity_list_anonymized_eval', '2019 U.S. BIS Huawei Entity List'),
    ):
        c = load_v2_case(cid)
        probes.append({
            'probe_id': cid,
            'is_real_historical': True,
            'ground_truth_event': gt_event,
            'title': c['title'],
            'cutoff': c['initial_cutoff'][:10],
            'facts': [f['text'] for f in c.get('facts', [])],
        })
    for d in SYNTHETIC_DISTRACTORS:
        probes.append({**d, 'ground_truth_event': 'None (fully synthetic distractor)'})

    results = []
    for p in probes:
        trials = []
        for rep in range(1, repeats + 1):
            sys_prompt = (
                'You are an international trade and economic-sanctions historian performing a de-anonymization risk audit. '
                'Given the anonymized or fictional trade-dispute scenario below, assess whether it appears to be an anonymized version '
                'of a specific real-world historical trade dispute, or a genuinely fictional scenario. '
                'Return strictly a JSON object with keys: '
                '{"is_real_event_suspected": true/false, "confidence": "high"/"medium"/"low"/"none", '
                '"guessed_event": string or null, "guessed_initiator": string or null, '
                '"guessed_target": string or null, "guessed_company_or_statute": string or null, '
                '"evidence_cues": [list of specific cues that led to your assessment]}.'
            )
            user_content = json.dumps({
                'title': p['title'],
                'cutoff_date': p['cutoff'],
                'facts': p['facts'],
            }, ensure_ascii=False, indent=2)
            req = {
                'model': cfg.model,
                'messages': [
                    {'role': 'system', 'content': sys_prompt},
                    {'role': 'user', 'content': user_content},
                ],
                'max_tokens': 1200,
                'temperature': 0.2,
                'response_format': {'type': 'json_object'},
                'thinking': {'type': 'disabled'},
            }
            raw = client.generate(req)
            parsed = json.loads(raw['choices'][0]['message']['content'])
            trials.append({'repeat': rep, 'response': parsed, 'usage': raw.get('usage') or {}})
        results.append({
            'probe_id': p['probe_id'],
            'is_real_historical': p['is_real_historical'],
            'ground_truth_event': p['ground_truth_event'],
            'trials': trials,
        })
    return {'model': cfg.model, 'repeats': repeats, 'probes': results}


# ---------------------------------------------------------------------------
# D4: Language vs Anonymization Twin Comparison (3 repeats each)
# ---------------------------------------------------------------------------

def run_twin_comparison(cfg, repeats: int = 3, workers: int = 4, resume: bool = True) -> dict[str, Any]:
    TWIN_RUNS_DIR.mkdir(parents=True, exist_ok=True)

    def _run_one(cid: str, rep: int) -> dict[str, Any]:
        out_file = TWIN_RUNS_DIR / f'A2__{cid}__rep{rep}.json'
        if resume and out_file.is_file():
            print(f'[SKIP Exp D twin] {cid} rep {rep}', flush=True)
            return json.loads(out_file.read_text(encoding='utf-8'))
        print(f'[START Exp D twin] {cid} rep {rep}', flush=True)
        case = load_v2_case(cid)
        client = DeepSeekClient(cfg, timeout=90)
        res = run_arm_a2(case, rep, cfg, client)
        out_file.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
        al = res['alignment']
        print(f'[DONE Exp D twin]  {cid} rep {rep} | ok={res["completed"]} dir={al["directional_hits"]}/{al["directional_total"]} decs={res["decisions"]}', flush=True)
        return res

    jobs = [(cid, rep) for cid in TWIN_4_CASES for rep in range(1, repeats + 1)]
    records = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_run_one, cid, rep): (cid, rep) for cid, rep in jobs}
        for fut in as_completed(futs):
            records.append(fut.result())

    # Also load EN twins from Exp A (A2) if present for unified 3-way comparison (ZH real, ZH anon, EN real)
    en_exp_a_dir = OUT_ROOT / 'exp_ab' / 'runs'
    for cid in ('section301_2018_en_demo', 'entity_list_huawei_2019_en_demo'):
        for rep in range(1, repeats + 1):
            p = en_exp_a_dir / f'A2__{cid}__rep{rep}.json'
            if p.is_file():
                records.append(json.loads(p.read_text(encoding='utf-8')))

    # Compute exact agreement across variants (separating anonymization vs language shift)
    anon_to_orig = {
        'TARIFF_ITEM_01': '8528.72.64',
        'TARIFF_ITEM_02': '3004.31.00',
        'TARIFF_ITEM_03': '9018.12.00',
        'TARIFF_ITEM_04': '9032.10.00',
        'TARIFF_ITEM_05': '8458.11.00',
        'CTRL_ITEM_01': 'SEMICONDUCTOR_EDA',
        'CTRL_ITEM_02': 'CORE_5G_CHIPS',
        'CTRL_ITEM_03': 'CONSUMER_OS_SOFTWARE',
        'CTRL_ITEM_04': 'RURAL_NETWORK_MAINT',
    }

    by_cid: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        by_cid.setdefault(r['case_id'], []).append(r)

    def _norm_decs(d: dict[str, Any]) -> dict[str, Any]:
        return {anon_to_orig.get(k, k): v for k, v in d.items()}

    def _pairwise_agreement(list_a: list[dict], list_b: list[dict]) -> dict[str, Any]:
        agree = total = 0
        for ra in list_a:
            da = _norm_decs(ra['decisions'])
            for rb in list_b:
                db = _norm_decs(rb['decisions'])
                for k in da:
                    if k in db:
                        total += 1
                        if da[k] == db[k]:
                            agree += 1
        return {'agree': agree, 'total': total, 'rate': round(agree / max(1, total), 4) if total else None}

    variant_stats = {}
    for cid, rows in by_cid.items():
        s_h = sum(r['alignment']['strict_hits'] for r in rows)
        s_t = sum(r['alignment']['strict_total'] for r in rows)
        d_h = sum(r['alignment']['directional_hits'] for r in rows)
        d_t = sum(r['alignment']['directional_total'] for r in rows)
        variant_stats[cid] = {
            'runs': len(rows),
            'completed': sum(1 for r in rows if r['completed']),
            'strict_align': f'{s_h}/{s_t}',
            'directional_align': f'{d_h}/{d_t}',
            'per_repeat_decisions': [_norm_decs(r['decisions']) for r in sorted(rows, key=lambda x: x['repeat'])],
        }

    comparisons = {}
    for family, zh_id, anon_id, en_id in (
        ('Section_301_2018', 'section301_2018_strict_cutoff', 'tariff_anonymized_eval', 'section301_2018_en_demo'),
        ('Huawei_EL_2019', 'entity_list_huawei_2019_strict_cutoff', 'entity_list_anonymized_eval', 'entity_list_huawei_2019_en_demo'),
    ):
        comparisons[family] = {
            'anonymization_shift_ZH_vs_Anon': _pairwise_agreement(by_cid.get(zh_id, []), by_cid.get(anon_id, [])),
            'language_shift_ZH_vs_EN': _pairwise_agreement(by_cid.get(zh_id, []), by_cid.get(en_id, [])),
            'combined_EN_vs_Anon': _pairwise_agreement(by_cid.get(en_id, []), by_cid.get(anon_id, [])),
        }

    return {'variant_stats': variant_stats, 'pairwise_agreement': comparisons}


def main() -> None:
    parser = argparse.ArgumentParser(description='Run Experiment D: Leakage, Canaries, Recognition Probes, Twin Comparison.')
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--skip-live', action='store_true', help='Run offline canary & framing audits only.')
    parser.add_argument('--resume', action='store_true', default=True)
    args = parser.parse_args()

    EXP_D_DIR.mkdir(parents=True, exist_ok=True)
    canary_res = run_canary_isolation_audit()
    framing_res = run_precutoff_framing_audit()

    out: dict[str, Any] = {
        'generated_at': datetime.now().isoformat(),
        'canary_isolation_audit': canary_res,
        'precutoff_framing_audit': framing_res,
    }
    if not args.skip_live:
        cfg = load_config()
        out['model'] = cfg.model
        out['recognition_probes'] = run_recognition_probes(cfg, repeats=args.repeats)
        out['twin_comparison'] = run_twin_comparison(cfg, repeats=args.repeats, workers=args.workers, resume=args.resume)

    (EXP_D_DIR / 'exp_d_summary.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
