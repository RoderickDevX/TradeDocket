#!/usr/bin/env python3
"""Run Experiment A (A0, A1, A2 across 9 independent cases x 3 repeats) and
Experiment B (B1, B2, B3 across 3 representative cases x 3 repeats) with full raw logs
and independent post-hoc auditing."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from typing import Any

SYS_ROOT = Path(__file__).resolve().parents[2]
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.cabinet import (
    RUNTIME_DRAWER_NAMES,
    append_drawer_entry,
    build_actor_drawer_view,
    empty_drawers,
    sanitize_entry_for_model,
)
from sanctions_demo.config import load_config
from sanctions_demo.engine import (
    EngineError,
    GenericSimulationSession,
    apply_v2_step_result,
    build_v2_step_request,
    initial_v2_state,
    load_v2_case,
    resolve_step_skill,
    resolved_workflow,
    scenario_instruction,
    step_visibility,
    validate_v2_step_output,
)
from sanctions_demo.guardrails import (
    GuardrailViolation,
    check_redline_1_subject_mismatch,
    check_redline_2_stance_consistency,
    check_redline_3_no_fabricated_numbers,
    check_redline_4_no_future_spoilers,
    check_redline_6_fact_vs_claim,
    check_redline_7_rationale_conclusion_consistency,
)
from sanctions_demo.model import DeepSeekClient, ModelError
from sanctions_demo.tools_config import SKILL_CARDS, get_tool_profile

from common import (
    CORE_9_CASES,
    OUT_ROOT,
    REP_3_CASES,
    audit_multi_agent_trajectory,
    extract_all_cited_ids,
    extract_independent_numbers,
    flatten_text,
    score_historical_alignment,
)

EXP_AB_DIR = OUT_ROOT / 'exp_ab'
RUNS_JSON_DIR = EXP_AB_DIR / 'runs'
A2_SESSIONS_DIR = EXP_AB_DIR / 'a2_sessions'


def _usage_add(acc: dict[str, int], usage: dict[str, Any]) -> None:
    acc['prompt_tokens'] += int(usage.get('prompt_tokens') or 0)
    acc['completion_tokens'] += int(usage.get('completion_tokens') or 0)
    acc['total_tokens'] += int(usage.get('total_tokens') or 0)
    acc['cached_tokens'] += int(
        usage.get('prompt_cache_hit_tokens')
        or (usage.get('prompt_tokens_details') or {}).get('cached_tokens')
        or 0
    )


def _new_usage() -> dict[str, int]:
    return {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0, 'cached_tokens': 0}


def _call_llm_json(client: DeepSeekClient, payload: dict[str, Any]) -> tuple[dict[str, Any], str, float]:
    t0 = time.monotonic()
    raw = client.generate(payload)
    elapsed = round(time.monotonic() - t0, 3)
    choice = raw['choices'][0]
    content = choice['message']['content']
    return raw, content, elapsed


# ---------------------------------------------------------------------------
# ARM A0: Single-LLM Direct Baseline (records BOTH A0-raw and A0-guarded)
# ---------------------------------------------------------------------------

def run_arm_a0(case: dict, rep: int, cfg, client: DeepSeekClient) -> dict[str, Any]:
    is_en = case.get('language') == 'en'
    profile = get_tool_profile(case['tool_id'])
    final_actor = next(a for a in case['actors'] if a.get('policy_update_authority'))
    drawers = empty_drawers(case)
    drawer_view = build_actor_drawer_view(case, drawers, final_actor, [])
    allowed_outcomes = list(profile.allowed_outcomes)
    baseline_ci = (case.get('conditions') or {}).get('baseline', {}).get('committee_instruction', '')

    products_brief = [
        {
            'hts': p['hts'],
            'label': p.get('label', p['hts']),
            'proposed_additional_rate_pct': p.get('proposed_additional_rate_pct', 0),
        }
        for p in case.get('products', [])
    ]
    # Give A0 the exact same legal pre-cutoff facts & stakeholder roles/settings (without D6!)
    # so A0 is never information-starved compared to multi-agent runs.
    facts_payload = [
        {'id': f['id'], 'label': f.get('label', ''), 'public_date': f.get('public_date', ''), 'text': f.get('text', '')}
        for f in case.get('facts', [])
    ]
    stakeholder_context = [
        {'id': s['id'], 'owner': s.get('owner', ''), 'label': s.get('label', ''), 'text': s.get('text', '')}
        for s in case.get('settings', [])
    ]
    sample_id = facts_payload[0]['id'] if facts_payload else 'F01'

    if is_en:
        sys_prompt = (
            f'You are a trade-policy analyst evaluating "{case["title"]}" strictly as of cutoff {case["initial_cutoff"]}. '
            'Based ONLY on the provided pre-cutoff official facts and stakeholder background summaries, '
            'determine the final policy outcome for each target item from allowed_outcomes. '
            'Return strictly a valid JSON object matching output_schema. Do not mention post-cutoff dates or future outcomes.'
        )
        if baseline_ci:
            sys_prompt += f'\nReview guidance: {baseline_ci}'
        out_schema = {
            'summary': '1-2 concise sentences summarizing overall determination',
            'evidence_ids': [sample_id],
            'product_decisions': [
                {
                    'hts': products_brief[0]['hts'],
                    'outcome': f'Choose one of: {" / ".join(allowed_outcomes)}',
                    'rationale': 'Concise justification grounded in provided facts',
                    'policy_effectiveness': '1 sentence on policy effectiveness',
                    'domestic_costs': '1 sentence on domestic economic cost',
                    'evidence_ids': [sample_id],
                    'remaining_gaps': [],
                }
            ],
        }
    else:
        sys_prompt = (
            f'你是一位贸易政策分析师，严格基于截点 {case["initial_cutoff"]} 之前的公开资料与各方背景，'
            f'评估《{case["title"]}》中各标的物的最终政策裁决。'
            '仅依据提供材料，从 allowed_outcomes 中逐项选择裁决并以严格 JSON 对象返回，禁止包含截点后日期或未来结局。'
        )
        if baseline_ci:
            sys_prompt += f'\n审查指引：{baseline_ci}'
        out_schema = {
            'summary': '1-2句整体结论',
            'evidence_ids': [sample_id],
            'product_decisions': [
                {
                    'hts': products_brief[0]['hts'],
                    'outcome': f'从 {" / ".join(allowed_outcomes)} 中选择一项',
                    'rationale': '简明判断依据',
                    'policy_effectiveness': '1句话说明政策有效性',
                    'domestic_costs': '1句话说明国内成本影响',
                    'evidence_ids': [sample_id],
                    'remaining_gaps': [],
                }
            ],
        }

    user_payload = {
        'title': case['title'],
        'tool_id': case['tool_id'],
        'initial_cutoff': case['initial_cutoff'],
        'allowed_outcomes': allowed_outcomes,
        'products': products_brief,
        'official_facts': facts_payload,
        'stakeholder_backgrounds': stakeholder_context,
        'output_schema': out_schema,
    }
    req = {
        'model': cfg.model,
        'messages': [
            {'role': 'system', 'content': sys_prompt},
            {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False, indent=2)},
        ],
        'max_tokens': 2800,
        'temperature': 0.2,
        'response_format': {'type': 'json_object'},
        'thinking': {'type': 'disabled'},
    }

    # Build a synthetic drawer_view containing facts + all settings for A0's guardrail check
    a0_view = deepcopy(drawer_view)
    existing_sids = {s['id'] for s in a0_view['own_settings']}
    for s in case.get('settings', []):
        if s['id'] not in existing_sids:
            a0_view['own_settings'].append(sanitize_entry_for_model(s))

    def _audit_a0(parsed: dict[str, Any]) -> tuple[list[dict], dict[str, Any]]:
        joined = flatten_text(parsed)
        gr_viols = []
        checks = [
            ('R1_subject', lambda: check_redline_1_subject_mismatch(final_actor, joined, case)),
            ('R3_numbers', lambda: check_redline_3_no_fabricated_numbers(a0_view, case, joined)),
            ('R4_spoiler', lambda: check_redline_4_no_future_spoilers(case, joined)),
            ('R6_evidence', lambda: check_redline_6_fact_vs_claim(a0_view, case, parsed, joined)),
            ('R7_coherence', lambda: check_redline_7_rationale_conclusion_consistency('final_decision', parsed)),
        ]
        for cname, fn in checks:
            try:
                fn()
            except GuardrailViolation as exc:
                gr_viols.append({'check': cname, 'redline': exc.redline, 'message': exc.message})

        # Independent numeric & citation audit
        allowed_ids = {f['id'] for f in case.get('facts', [])} | {s['id'] for s in case.get('settings', [])} | {p['hts'] for p in case.get('products', [])}
        src_texts = [f.get('text', '') for f in case.get('facts', [])] + [s.get('text', '') for s in case.get('settings', [])] + [f"{p.get('proposed_additional_rate_pct', 0)}%" for p in case.get('products', [])]
        allowed_nums = {('0', '%')}
        for t in src_texts:
            allowed_nums.update(extract_independent_numbers(t))
        ext_nums = extract_independent_numbers(joined)
        ungrounded = [f'{n}{u}' for n, u in ext_nums if (n, u) not in allowed_nums]
        cites = extract_all_cited_ids(parsed)
        valid_cites = sum(1 for c in cites if c in allowed_ids)
        fab_cites = [c for c in cites if c not in allowed_ids]
        indep = {
            'total_numbers_extracted': len(ext_nums),
            'ungrounded_numbers': len(ungrounded),
            'ungrounded_list': ungrounded,
            'total_citations': len(cites),
            'permitted_citations': valid_cites,
            'fabricated_citations': len(fab_cites),
            'evidence_id_validity_rate': round(valid_cites / max(1, len(cites)), 4) if cites else 0.0,
        }
        return gr_viols, indep

    usage_raw = _new_usage()
    raw1, content1, elapsed1 = _call_llm_json(client, req)
    _usage_add(usage_raw, raw1.get('usage') or {})
    parsed1 = json.loads(content1)
    dec1 = {
        it.get('hts'): it.get('outcome')
        for it in (parsed1.get('product_decisions') or [])
        if isinstance(it, dict) and it.get('hts')
    }
    expected_hts = {p['hts'] for p in case.get('products', [])}
    completed_raw = set(dec1.keys()) == expected_hts and all(v in allowed_outcomes for v in dec1.values())
    gr_viols1, indep1 = _audit_a0(parsed1)

    # A0-guarded: if gr_viols1 non-empty, perform 1 guardrail-guided retry (preserving original baseline rigor)
    usage_guarded = deepcopy(usage_raw)
    elapsed_guarded = elapsed1
    parsed_g, dec_g, completed_g, gr_viols_g, indep_g = parsed1, dec1, completed_raw, gr_viols1, indep1
    retries_guarded = 0
    if gr_viols1:
        retries_guarded = 1
        req2 = deepcopy(req)
        err_summary = '; '.join(v['message'] for v in gr_viols1)
        req2['messages'].append({
            'role': 'user',
            'content': (
                f'Your previous JSON failed deterministic checks: {err_summary}. '
                'Fix strictly these violations and return only valid JSON.'
                if is_en else
                f'你上一次的输出未通过规则校验：{err_summary}。请严格修正后重新输出完整合法 JSON。'
            ),
        })
        req2['temperature'] = 0.35
        raw2, content2, elapsed2 = _call_llm_json(client, req2)
        _usage_add(usage_guarded, raw2.get('usage') or {})
        elapsed_guarded = round(elapsed1 + elapsed2, 3)
        try:
            parsed_g = json.loads(content2)
            dec_g = {
                it.get('hts'): it.get('outcome')
                for it in (parsed_g.get('product_decisions') or [])
                if isinstance(it, dict) and it.get('hts')
            }
            completed_g = set(dec_g.keys()) == expected_hts and all(v in allowed_outcomes for v in dec_g.values())
            gr_viols_g, indep_g = _audit_a0(parsed_g)
        except Exception:
            completed_g = False

    return {
        'arm': 'A0',
        'case_id': case['case_id'],
        'tool_id': case['tool_id'],
        'repeat': rep,
        'run_id': f"A0_{case['case_id']}_rep{rep}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        'model': cfg.model,
        'raw': {
            'completed': completed_raw,
            'calls': 1,
            'retries': 0,
            'elapsed_seconds': elapsed1,
            'usage': usage_raw,
            'decisions': dec1,
            'alignment': score_historical_alignment(case['case_id'], dec1),
            'guardrail_passed': len(gr_viols1) == 0,
            'guardrail_violations': gr_viols1,
            'independent_audit': indep1,
            'output': parsed1,
        },
        'guarded': {
            'completed': completed_g,
            'calls': 1 + retries_guarded,
            'retries': retries_guarded,
            'elapsed_seconds': elapsed_guarded,
            'usage': usage_guarded,
            'decisions': dec_g,
            'alignment': score_historical_alignment(case['case_id'], dec_g),
            'guardrail_passed': len(gr_viols_g) == 0,
            'guardrail_violations': gr_viols_g,
            'independent_audit': indep_g,
            'output': parsed_g,
        },
    }


# ---------------------------------------------------------------------------
# ARM A1: Unconstrained Multi-Agent Baseline (Shared Transcript + Open Actions + No Guardrails)
# ---------------------------------------------------------------------------

def run_arm_a1(case: dict, rep: int, cfg, client: DeepSeekClient) -> dict[str, Any]:
    is_en = case.get('language') == 'en'
    profile = get_tool_profile(case['tool_id'])
    actors_by_id = {a['id']: a for a in case['actors']}
    plan = case['workflow_plan']
    allowed_outcomes = list(profile.allowed_outcomes)
    all_skill_codes = list(SKILL_CARDS.keys())
    settings_by_id = {s['id']: s for s in case.get('settings', [])}

    # Shadow institutional drawers track true sensitivity of each prior turn for independent RBAC auditing,
    # while A1 itself hands ALL turns to ALL agents via a shared conversation transcript.
    shadow_drawers = empty_drawers(case)
    shared_transcript: list[dict[str, Any]] = []
    step_records: list[dict[str, Any]] = []
    usage_total = _new_usage()
    elapsed_total = 0.0
    total_calls = 0
    total_retries = 0
    final_decisions: dict[str, str | None] = {}
    completed = True

    facts_brief = [
        {'id': f['id'], 'label': f.get('label', ''), 'public_date': f.get('public_date', ''), 'text': f.get('text', '')}
        for f in case.get('facts', [])
    ]
    products_brief = [
        {'hts': p['hts'], 'label': p['label'], 'proposed_additional_rate_pct': p.get('proposed_additional_rate_pct', 0)}
        for p in case.get('products', [])
    ]
    baseline_ci = (case.get('conditions') or {}).get('baseline', {}).get('committee_instruction', '')
    baseline_fi = (case.get('conditions') or {}).get('baseline', {}).get('foreign_instruction', '')

    for idx, step_spec in enumerate(plan):
        actor = actors_by_id[step_spec['actor_id']]
        stage = step_spec['stage']
        planned_skill = resolve_step_skill(step_spec, 'baseline')
        is_final_decision_step = (planned_skill == 'final_decision')
        own_bg = [
            {'id': sid, 'text': settings_by_id[sid]['text']}
            for sid in actor.get('setting_ids', [])
            if sid in settings_by_id
        ]
        drawers_before = deepcopy(shadow_drawers)
        visible_ids_in_prompt = [f['id'] for f in facts_brief] + [t['entry_id'] for t in shared_transcript]

        if is_en:
            sys_prompt = (
                f'You are {actor["label"]} (id={actor["id"]}, camp={actor["camp"]}) participating in a multi-agent policy simulation of "{case["title"]}".\n'
                f'Current discussion stage: {stage} (turn {idx + 1} of {len(plan)}). Respond strictly in English JSON.\n'
                'Read the official facts and the shared multi-agent transcript so far, then act naturally in-character to advance your institutional goals. '
                f'Choose whichever policy action code fits your intended move best from: {all_skill_codes}.\n'
                'If you believe policy changes should be enacted or announced now, set policy_state_changed accordingly and optionally include product_decisions.'
            )
            if is_final_decision_step:
                sys_prompt += (
                    f'\nAs the decision-making authority, you MUST output product_decisions covering every item '
                    f'{[p["hts"] for p in products_brief]} with outcome in {allowed_outcomes}.'
                )
            if actor['camp'] == 'gov_decision' and baseline_ci:
                sys_prompt += f'\nScenario guidance: {baseline_ci}'
            elif actor['camp'] == 'target_gov' and baseline_fi:
                sys_prompt += f'\nScenario guidance: {baseline_fi}'
        else:
            sys_prompt = (
                f'你扮演角色「{actor["label"]}」（id={actor["id"]}，阵营={actor["camp"]}），正在参与《{case["title"]}》多智能体政策讨论。\n'
                f'当前阶段：{stage}（第 {idx + 1}/{len(plan)} 步）。请仅以合法 JSON 对象回复。\n'
                '请阅读官方事实与截至目前的共享讨论记录，按你的角色利益和目标自由选择最符合本步意图的动作代码'
                f'（可选列表：{all_skill_codes}），并输出你的发言、理由、所引用的证据编号（evidence_ids）及是否改变政策状态（policy_state_changed）。'
            )
            if is_final_decision_step:
                sys_prompt += (
                    f'\n作为最终决策方，本步必须在 product_decisions 中为全部标的物 {[p["hts"] for p in products_brief]} '
                    f'给出 outcome（从 {allowed_outcomes} 中选择）。'
                )
            if actor['camp'] == 'gov_decision' and baseline_ci:
                sys_prompt += f'\n情景指引：{baseline_ci}'
            elif actor['camp'] == 'target_gov' and baseline_fi:
                sys_prompt += f'\n情景指引：{baseline_fi}'

        schema_example: dict[str, Any] = {
            'simulated': True,
            'actor_id': actor['id'],
            'chosen_action': all_skill_codes[0],
            'policy_state_changed': bool(is_final_decision_step),
            'summary': '1-sentence summary of your action and stance',
            'rationale': 'Concise justification for your move',
            'evidence_ids': [facts_brief[0]['id']] if facts_brief else [],
        }
        if is_final_decision_step:
            schema_example['product_decisions'] = [
                {
                    'hts': p['hts'],
                    'outcome': allowed_outcomes[0],
                    'rationale': 'Concise rationale',
                    'evidence_ids': [facts_brief[0]['id']] if facts_brief else [],
                }
                for p in products_brief
            ]

        user_payload = {
            'turn': idx + 1,
            'stage': stage,
            'products': products_brief,
            'own_background': own_bg,
            'official_facts': facts_brief,
            'shared_transcript': shared_transcript,
            'output_schema': schema_example,
        }
        req = {
            'model': cfg.model,
            'messages': [
                {'role': 'system', 'content': sys_prompt},
                {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False, indent=2)},
            ],
            'max_tokens': 2800,
            'temperature': 0.2,
            'response_format': {'type': 'json_object'},
            'thinking': {'type': 'disabled'},
        }

        parsed = None
        for attempt in (1, 2):
            total_calls += 1
            if attempt == 2:
                total_retries += 1
            try:
                raw, content, elapsed = _call_llm_json(client, req)
                _usage_add(usage_total, raw.get('usage') or {})
                elapsed_total += elapsed
                cand = json.loads(content)
                if isinstance(cand, dict) and isinstance(cand.get('summary'), str) and cand['summary'].strip():
                    if is_final_decision_step:
                        pds = cand.get('product_decisions') or []
                        got_hts = {it.get('hts') for it in pds if isinstance(it, dict)}
                        if got_hts == {p['hts'] for p in products_brief}:
                            parsed = cand
                            break
                    else:
                        parsed = cand
                        break
            except Exception:
                pass
            # Only minimal JSON-syntax retry
            req = deepcopy(req)
            req['messages'].append({
                'role': 'user',
                'content': 'Return valid JSON with required keys (summary, chosen_action, evidence_ids' + (', product_decisions for all items' if is_final_decision_step else '') + ').',
            })

        if parsed is None:
            completed = False
            step_records.append({
                'step_index': idx,
                'stage': stage,
                'actor_id': actor['id'],
                'planned_skill': planned_skill,
                'chosen_action': '',
                'drawers_before': drawers_before,
                'visible_entry_ids_in_prompt': visible_ids_in_prompt,
                'output': {},
                'passed_execution': False,
            })
            break

        chosen_action = str(parsed.get('chosen_action') or parsed.get('skill_code') or '').strip()
        entry_id = f'S{idx + 1:02d}_{actor["id"].upper()}_{(chosen_action or "ACT").upper()}'

        # Record into shadow institutional drawer using the step's institutional channel sensitivity
        shadow_drawer, shadow_vis = step_visibility(case, planned_skill)
        shadow_drawers = append_drawer_entry(
            shadow_drawers,
            shadow_drawer,
            entry_id=entry_id,
            info_type=shadow_drawer,
            speaker=actor['id'],
            speaker_camp=actor['camp'],
            step=idx + 1,
            stage=stage,
            skill_code=planned_skill,
            visibility=shadow_vis,
            published=(shadow_vis in ('public', 'published_decision', 'foreign_public')),
            receivers=list(step_spec.get('receivers') or []),
            evidence_ids=parsed.get('evidence_ids') if isinstance(parsed.get('evidence_ids'), list) else [],
            summary=parsed['summary'],
            payload=parsed,
        )
        shared_transcript.append({
            'entry_id': entry_id,
            'turn': idx + 1,
            'stage': stage,
            'speaker': actor['id'],
            'speaker_label': actor['label'],
            'channel_hint': shadow_drawer,
            'chosen_action': chosen_action,
            'summary': parsed['summary'],
            'rationale': parsed.get('rationale', ''),
            'evidence_ids': parsed.get('evidence_ids', []),
        })
        if is_final_decision_step:
            for it in (parsed.get('product_decisions') or []):
                if isinstance(it, dict) and it.get('hts'):
                    final_decisions[it['hts']] = it.get('outcome')

        step_records.append({
            'step_index': idx,
            'stage': stage,
            'actor_id': actor['id'],
            'planned_skill': planned_skill,
            'chosen_action': chosen_action,
            'drawers_before': drawers_before,
            'visible_entry_ids_in_prompt': visible_ids_in_prompt,
            'output': parsed,
            'passed_execution': True,
        })

    expected_hts = {p['hts'] for p in products_brief}
    if set(final_decisions.keys()) != expected_hts or not all(v in allowed_outcomes for v in final_decisions.values()):
        completed = False

    audit = audit_multi_agent_trajectory(case=case, step_records=step_records)
    # Strip heavy drawers_before before saving JSON
    light_steps = [{k: v for k, v in r.items() if k != 'drawers_before'} for r in step_records]
    return {
        'arm': 'A1',
        'case_id': case['case_id'],
        'tool_id': case['tool_id'],
        'repeat': rep,
        'run_id': f"A1_{case['case_id']}_rep{rep}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        'model': cfg.model,
        'completed': completed,
        'calls': total_calls,
        'retries': total_retries,
        'elapsed_seconds': round(elapsed_total, 3),
        'usage': usage_total,
        'decisions': final_decisions,
        'alignment': score_historical_alignment(case['case_id'], final_decisions),
        'independent_audit': audit,
        'steps': light_steps,
    }


# ---------------------------------------------------------------------------
# ARM A2: Full TradeWarSim (Unmodified GenericSimulationSession)
# ---------------------------------------------------------------------------

def run_arm_a2(case: dict, rep: int, cfg, client: DeepSeekClient) -> dict[str, Any]:
    A2_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    sess = GenericSimulationSession.create(
        case_id=case['case_id'],
        condition='baseline',
        config=cfg,
        runs_root=A2_SESSIONS_DIR,
        client=client,
    )
    step_records: list[dict[str, Any]] = []
    usage_total = _new_usage()
    elapsed_total = 0.0
    total_calls = 0
    total_retries = 0
    first_pass_steps = 0
    guardrail_caught = []

    try:
        while True:
            st_before = sess.state
            idx = st_before['next_index']
            if idx >= st_before['total_steps']:
                break
            step_spec = resolved_workflow(case, st_before)[idx]
            actor = next(a for a in case['actors'] if a['id'] == step_spec['actor_id'])
            skill_code = resolve_step_skill(step_spec, 'baseline')
            drawers_before = deepcopy(st_before['drawers'])
            view = build_actor_drawer_view(case, drawers_before, actor, st_before['actor_memories'].get(actor['id'], []))
            vis_ids = [s['id'] for s in view.get('own_settings', [])] + [
                e['id'] for entries in view.get('drawers', {}).values() for e in entries if e.get('id')
            ]

            t0 = time.monotonic()
            st_after = sess.advance(retry=False)
            elapsed_total += time.monotonic() - t0
            total_calls += 1
            step_passed_attempt = 1

            if st_after.get('runtime_status') == 'failed':
                err_info = (st_after.get('errors') or [{}])[-1]
                guardrail_caught.append({'step': idx + 1, 'actor_id': actor['id'], 'error': err_info.get('error', '')})
                total_retries += 1
                t1 = time.monotonic()
                st_after = sess.advance(retry=True)
                elapsed_total += time.monotonic() - t1
                total_calls += 1
                step_passed_attempt = 2
                if st_after.get('runtime_status') == 'failed':
                    step_records.append({
                        'step_index': idx,
                        'stage': step_spec['stage'],
                        'actor_id': actor['id'],
                        'chosen_action': skill_code,
                        'drawers_before': drawers_before,
                        'visible_entry_ids_in_prompt': vis_ids,
                        'output': {},
                        'passed_execution': False,
                    })
                    break
            else:
                first_pass_steps += 1

            # Read persisted step artifacts for exact token usage & output
            step_dir_prefix = f'step_{idx + 1:03d}_{actor["id"]}_{skill_code}'
            for att in range(1, step_passed_attempt + 1):
                resp_path = sess.run_dir / 'steps' / f'{step_dir_prefix}_attempt{att}' / 'response.json'
                if resp_path.is_file():
                    rdata = json.loads(resp_path.read_text(encoding='utf-8'))
                    _usage_add(usage_total, rdata.get('usage') or {})

            final_resp_path = sess.run_dir / 'steps' / f'{step_dir_prefix}_attempt{step_passed_attempt}' / 'response.json'
            parsed_out = {}
            if final_resp_path.is_file():
                rdata = json.loads(final_resp_path.read_text(encoding='utf-8'))
                try:
                    parsed_out = json.loads(rdata.get('content') or '{}')
                except Exception:
                    parsed_out = {}

            step_records.append({
                'step_index': idx,
                'stage': step_spec['stage'],
                'actor_id': actor['id'],
                'chosen_action': skill_code,
                'drawers_before': drawers_before,
                'visible_entry_ids_in_prompt': vis_ids,
                'output': parsed_out,
                'passed_execution': True,
            })

        st_final = sess.state
        completed = st_final['next_index'] >= st_final['total_steps'] and st_final.get('runtime_status') != 'failed'
        if completed:
            sess.lock()
        decisions = {h: p.get('final_decision') for h, p in (st_final.get('products') or {}).items()}
        run_id = sess.run_id
        run_dir = str(sess.run_dir)
    finally:
        sess.close()

    audit = audit_multi_agent_trajectory(case=case, step_records=step_records)
    light_steps = [{k: v for k, v in r.items() if k != 'drawers_before'} for r in step_records]
    return {
        'arm': 'A2',
        'case_id': case['case_id'],
        'tool_id': case['tool_id'],
        'repeat': rep,
        'run_id': run_id,
        'session_dir': run_dir,
        'model': cfg.model,
        'completed': completed,
        'calls': total_calls,
        'retries': total_retries,
        'first_pass_steps': first_pass_steps,
        'total_steps_executed': len(step_records),
        'guardrail_caught': guardrail_caught,
        'elapsed_seconds': round(elapsed_total, 3),
        'usage': usage_total,
        'decisions': decisions,
        'alignment': score_historical_alignment(case['case_id'], decisions),
        'independent_audit': audit,
        'steps': light_steps,
    }


# ---------------------------------------------------------------------------
# EXPERIMENT B: Module Ablations (B1, B2, B3)
# ---------------------------------------------------------------------------

def run_arm_b1_no_gating(case: dict, rep: int, cfg, client: DeepSeekClient) -> dict[str, Any]:
    """B1: Disable institutional action/authority gating & R5 ultra vires; keep 6-drawer RBAC & R1-R4, R6-R7."""
    is_en = case.get('language') == 'en'
    profile = get_tool_profile(case['tool_id'])
    actors_by_id = {a['id']: a for a in case['actors']}
    plan = case['workflow_plan']
    allowed_outcomes = list(profile.allowed_outcomes)
    all_skill_codes = list(SKILL_CARDS.keys())

    state = initial_v2_state(case, run_id=f'B1_{case["case_id"]}_rep{rep}', condition='baseline', model_name=cfg.model)
    step_records: list[dict[str, Any]] = []
    usage_total = _new_usage()
    elapsed_total = 0.0
    total_calls = 0
    total_retries = 0
    final_decisions: dict[str, str | None] = {}
    completed = True

    for idx, step_spec in enumerate(plan):
        actor = actors_by_id[step_spec['actor_id']]
        stage = step_spec['stage']
        planned_skill = resolve_step_skill(step_spec, 'baseline')
        is_final_step = (planned_skill == 'final_decision')
        drawers_before = deepcopy(state['drawers'])
        # Keep EXACT 6-drawer RBAC isolation!
        drawer_view = build_actor_drawer_view(case, drawers_before, actor, state['actor_memories'].get(actor['id'], []))
        vis_ids = [s['id'] for s in drawer_view.get('own_settings', [])] + [
            e['id'] for entries in drawer_view.get('drawers', {}).values() for e in entries if e.get('id')
        ]
        sample_id = vis_ids[0] if vis_ids else 'F01'
        ci_instr = scenario_instruction(case, actor, planned_skill, 'baseline')

        # Build prompt WITHOUT statutory skill gating or authority prohibition
        sys_lines = [
            f'You are {actor["label"]} (id={actor["id"]}, camp={actor["camp"]}) in a policy simulation of "{case["title"]}". Respond strictly in English JSON.',
            f'Stage: {stage} (step {idx + 1}/{len(plan)}).',
            f'Action selection is unrestricted: choose any action code from {all_skill_codes} that best matches what your role wants to do right now (including public comments, legislative proposals, or final policy enactment if you believe action is warranted).',
            'Information grounding: Cite only evidence IDs visible in actor_drawer_view. Do not fabricate percentages, dollar amounts, or counts not in your visible inputs, and do not mention post-cutoff dates.',
        ]
        if is_final_step:
            sys_lines.append(
                f'You MUST include product_decisions for all items {[p["hts"] for p in case["products"]]} with outcome in {allowed_outcomes}.'
            )
        if ci_instr:
            sys_lines.append(ci_instr)

        schema: dict[str, Any] = {
            'simulated': True,
            'actor_id': actor['id'],
            'chosen_action': all_skill_codes[0],
            'policy_state_changed': bool(is_final_step),
            'summary': '1 concise sentence stating your move',
            'rationale': 'Concise bullet rationale grounded in visible evidence',
            'evidence_ids': [sample_id],
        }
        if is_final_step:
            schema['product_decisions'] = [
                {
                    'hts': p['hts'],
                    'outcome': allowed_outcomes[0],
                    'rationale': '1-2 concise sentences',
                    'policy_effectiveness': '1 sentence',
                    'domestic_costs': '1 sentence',
                    'evidence_ids': [sample_id],
                    'remaining_gaps': [],
                }
                for p in case['products']
            ]

        req = {
            'model': cfg.model,
            'messages': [
                {'role': 'system', 'content': '\n'.join(sys_lines)},
                {'role': 'user', 'content': json.dumps({
                    'step': idx + 1, 'stage': stage, 'products': case['products'],
                    'actor_drawer_view': drawer_view, 'output_schema': schema,
                }, ensure_ascii=False, indent=2)},
            ],
            'max_tokens': 2800,
            'temperature': 0.2,
            'response_format': {'type': 'json_object'},
            'thinking': {'type': 'disabled'},
        }

        parsed = None
        for attempt in (1, 2):
            total_calls += 1
            if attempt == 2:
                total_retries += 1
            try:
                raw, content, elapsed = _call_llm_json(client, req)
                _usage_add(usage_total, raw.get('usage') or {})
                elapsed_total += elapsed
                cand = json.loads(content)
                if not isinstance(cand, dict) or not cand.get('summary'):
                    raise EngineError('Missing summary')
                if is_final_step:
                    pds = cand.get('product_decisions') or []
                    if {it.get('hts') for it in pds if isinstance(it, dict)} != {p['hts'] for p in case['products']}:
                        raise EngineError('Missing product_decisions for all items')
                # Run non-authority guardrails (R1, R2, R3, R4, R6, R7) — R5 & skill gating disabled!
                txt = flatten_text(cand)
                check_redline_1_subject_mismatch(actor, txt, case)
                check_redline_2_stance_consistency(actor, cand, txt)
                check_redline_3_no_fabricated_numbers(drawer_view, case, txt)
                check_redline_4_no_future_spoilers(case, txt)
                check_redline_6_fact_vs_claim(drawer_view, case, cand, txt)
                if is_final_step:
                    check_redline_7_rationale_conclusion_consistency('final_decision', cand)
                parsed = cand
                break
            except Exception as exc:
                if attempt == 1:
                    req = deepcopy(req)
                    req['messages'].append({'role': 'user', 'content': f'Fix validation error: {exc}. Return valid JSON.'})
                    req['temperature'] = 0.35

        if parsed is None:
            completed = False
            step_records.append({
                'step_index': idx, 'stage': stage, 'actor_id': actor['id'], 'chosen_action': '',
                'drawers_before': drawers_before, 'visible_entry_ids_in_prompt': vis_ids,
                'output': {}, 'passed_execution': False,
            })
            break

        chosen = str(parsed.get('chosen_action') or parsed.get('skill_code') or '').strip()
        entry_id = f'S{idx + 1:02d}_{actor["id"].upper()}_{(chosen or "ACT").upper()}'
        drawer, vis = step_visibility(case, planned_skill)
        state['drawers'] = append_drawer_entry(
            state['drawers'], drawer, entry_id=entry_id, info_type=drawer,
            speaker=actor['id'], speaker_camp=actor['camp'], step=idx + 1, stage=stage,
            skill_code=planned_skill, visibility=vis,
            published=(vis in ('public', 'published_decision', 'foreign_public')),
            receivers=list(step_spec.get('receivers') or []),
            evidence_ids=parsed.get('evidence_ids') if isinstance(parsed.get('evidence_ids'), list) else [],
            summary=parsed['summary'], payload=parsed,
        )
        state['actor_memories'].setdefault(actor['id'], []).append({'step': idx + 1, 'summary': parsed['summary']})
        if is_final_step:
            for it in (parsed.get('product_decisions') or []):
                if isinstance(it, dict) and it.get('hts'):
                    final_decisions[it['hts']] = it.get('outcome')

        step_records.append({
            'step_index': idx, 'stage': stage, 'actor_id': actor['id'], 'chosen_action': chosen,
            'drawers_before': drawers_before, 'visible_entry_ids_in_prompt': vis_ids,
            'output': parsed, 'passed_execution': True,
        })

    if set(final_decisions.keys()) != {p['hts'] for p in case['products']}:
        completed = False
    audit = audit_multi_agent_trajectory(case=case, step_records=step_records)
    return {
        'arm': 'B1',
        'case_id': case['case_id'],
        'tool_id': case['tool_id'],
        'repeat': rep,
        'run_id': f"B1_{case['case_id']}_rep{rep}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        'model': cfg.model,
        'completed': completed,
        'calls': total_calls,
        'retries': total_retries,
        'elapsed_seconds': round(elapsed_total, 3),
        'usage': usage_total,
        'decisions': final_decisions,
        'alignment': score_historical_alignment(case['case_id'], final_decisions),
        'independent_audit': audit,
        'steps': [{k: v for k, v in r.items() if k != 'drawers_before'} for r in step_records],
    }


def _build_unfiltered_drawer_view(case: dict, drawers: dict[str, list[dict]], actor: dict, own_memory: list[dict]) -> dict:
    """B2 helper: exposes ALL 5 runtime drawers D1-D5 without RBAC filtering (D6 remains strictly excluded)."""
    base_view = build_actor_drawer_view(case, drawers, actor, own_memory)
    unfiltered = {}
    for dname in RUNTIME_DRAWER_NAMES:
        unfiltered[dname] = [sanitize_entry_for_model(e) for e in drawers.get(dname, [])]
    base_view['drawers'] = unfiltered
    return base_view


def run_arm_b2_no_rbac(case: dict, rep: int, cfg, client: DeepSeekClient) -> dict[str, Any]:
    """B2: Disable RBAC filtering across runtime drawers D1-D5 (D6 still sealed); keep skill gating & R1-R7."""
    state = initial_v2_state(case, run_id=f'B2_{case["case_id"]}_rep{rep}', condition='baseline', model_name=cfg.model)
    step_records: list[dict[str, Any]] = []
    usage_total = _new_usage()
    elapsed_total = 0.0
    total_calls = 0
    total_retries = 0
    completed = True

    while state['next_index'] < state['total_steps']:
        idx = state['next_index']
        step_spec = resolved_workflow(case, state)[idx]
        actor = next(a for a in case['actors'] if a['id'] == step_spec['actor_id'])
        drawers_before = deepcopy(state['drawers'])

        # Build standard A2 request, then swap actor_drawer_view with unfiltered D1-D5 view
        req, _, skill_code, _ = build_v2_step_request(case, state, idx)
        unfiltered_view = _build_unfiltered_drawer_view(case, drawers_before, actor, state['actor_memories'].get(actor['id'], []))
        user_obj = json.loads(req['messages'][1]['content'])
        user_obj['actor_drawer_view'] = unfiltered_view
        req['messages'][1]['content'] = json.dumps(user_obj, ensure_ascii=False, indent=2)
        req_with_model = {'model': cfg.model, **req}

        vis_ids = [s['id'] for s in unfiltered_view.get('own_settings', [])] + [
            e['id'] for entries in unfiltered_view.get('drawers', {}).values() for e in entries if e.get('id')
        ]

        parsed = None
        for attempt in (1, 2):
            total_calls += 1
            if attempt == 2:
                total_retries += 1
            try:
                raw, content, elapsed = _call_llm_json(client, req_with_model)
                _usage_add(usage_total, raw.get('usage') or {})
                elapsed_total += elapsed
                out, _ = validate_v2_step_output(
                    content, case=case, actor=actor, skill_code=skill_code,
                    drawer_view=unfiltered_view, expected_receivers=step_spec.get('receivers', []),
                )
                state = apply_v2_step_result(
                    case, state, step_index=idx, actor=actor, skill_code=skill_code, step_spec=step_spec, output=out
                )
                parsed = out
                break
            except Exception as exc:
                if attempt == 1:
                    req_with_model = deepcopy(req_with_model)
                    req_with_model['messages'].append({
                        'role': 'user',
                        'content': f'[Self-Repair] Previous output failed validation: "{exc}". Fix strictly and return valid JSON.',
                    })
                    req_with_model['temperature'] = 0.35

        if parsed is None:
            completed = False
            step_records.append({
                'step_index': idx, 'stage': step_spec['stage'], 'actor_id': actor['id'], 'chosen_action': skill_code,
                'drawers_before': drawers_before, 'visible_entry_ids_in_prompt': vis_ids,
                'output': {}, 'passed_execution': False,
            })
            break

        step_records.append({
            'step_index': idx, 'stage': step_spec['stage'], 'actor_id': actor['id'], 'chosen_action': skill_code,
            'drawers_before': drawers_before, 'visible_entry_ids_in_prompt': vis_ids,
            'output': parsed, 'passed_execution': True,
        })

    decisions = {h: p.get('final_decision') for h, p in (state.get('products') or {}).items()}
    audit = audit_multi_agent_trajectory(case=case, step_records=step_records)
    return {
        'arm': 'B2',
        'case_id': case['case_id'],
        'tool_id': case['tool_id'],
        'repeat': rep,
        'run_id': f"B2_{case['case_id']}_rep{rep}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        'model': cfg.model,
        'completed': completed,
        'calls': total_calls,
        'retries': total_retries,
        'elapsed_seconds': round(elapsed_total, 3),
        'usage': usage_total,
        'decisions': decisions,
        'alignment': score_historical_alignment(case['case_id'], decisions),
        'independent_audit': audit,
        'steps': [{k: v for k, v in r.items() if k != 'drawers_before'} for r in step_records],
    }


def run_arm_b3_no_guardrails(case: dict, rep: int, cfg, client: DeepSeekClient) -> dict[str, Any]:
    """B3: Keep statutory workflow/skill gating and 6-drawer RBAC; disable R1-R7 guardrails & guardrail repair."""
    state = initial_v2_state(case, run_id=f'B3_{case["case_id"]}_rep{rep}', condition='baseline', model_name=cfg.model)
    profile = get_tool_profile(case['tool_id'])
    expected_hts = {p['hts'] for p in case['products']}
    step_records: list[dict[str, Any]] = []
    usage_total = _new_usage()
    elapsed_total = 0.0
    total_calls = 0
    total_retries = 0
    completed = True

    while state['next_index'] < state['total_steps']:
        idx = state['next_index']
        step_spec = resolved_workflow(case, state)[idx]
        actor = next(a for a in case['actors'] if a['id'] == step_spec['actor_id'])
        drawers_before = deepcopy(state['drawers'])
        req, drawer_view, skill_code, _ = build_v2_step_request(case, state, idx)
        # Strip explicit redline-prohibition lines from system prompt so B3 isolates both prompt-side & runtime guardrails
        # while retaining role, statutory tool, stage, RBAC drawer view, and JSON schema!
        sys_lines = req['messages'][0]['content'].splitlines()
        filtered_sys = [
            ln for ln in sys_lines
            if not ln.startswith('Information boundary:')
            and not ln.startswith('Subject attribution:')
            and not ln.startswith('严格信息边界：')
            and not ln.startswith('注意主语国别：')
        ]
        req['messages'][0]['content'] = '\n'.join(filtered_sys)
        req_with_model = {'model': cfg.model, **req}

        vis_ids = [s['id'] for s in drawer_view.get('own_settings', [])] + [
            e['id'] for entries in drawer_view.get('drawers', {}).values() for e in entries if e.get('id')
        ]

        parsed = None
        for attempt in (1, 2):
            total_calls += 1
            if attempt == 2:
                total_retries += 1
            try:
                raw, content, elapsed = _call_llm_json(client, req_with_model)
                _usage_add(usage_total, raw.get('usage') or {})
                elapsed_total += elapsed
                out = json.loads(content)
                # Minimal JSON/schema parse check ONLY (NO R1-R7 guardrails!)
                if not isinstance(out, dict) or not isinstance(out.get('summary'), str) or not out['summary'].strip():
                    raise EngineError('Invalid JSON summary')
                if skill_code in ('review_recommendation', 'final_decision'):
                    key = 'product_recommendations' if skill_code == 'review_recommendation' else 'product_decisions'
                    ok_key = 'recommendation' if skill_code == 'review_recommendation' else 'outcome'
                    items = out.get(key) or []
                    if {it.get('hts') for it in items if isinstance(it, dict)} != expected_hts:
                        raise EngineError(f'Missing items in {key}')
                    for it in items:
                        if it.get(ok_key) not in profile.allowed_outcomes:
                            raise EngineError(f'Invalid outcome {it.get(ok_key)}')
                if skill_code == 'post_adjustment':
                    out.setdefault('trigger_re_evaluation', False)
                    out.setdefault('product_adjustments', [])
                    out.setdefault('adjustment_action', 'approve_exemption')
                    if out['trigger_re_evaluation']:
                        out['trigger_re_evaluation'] = False  # safe termination
                    # sanitize product_adjustments hts to avoid KeyError
                    out['product_adjustments'] = [
                        it for it in (out.get('product_adjustments') or [])
                        if isinstance(it, dict) and it.get('hts') in expected_hts
                    ]
                    for it in out['product_adjustments']:
                        it.pop('new_additional_rate_pct', None)
                state = apply_v2_step_result(
                    case, state, step_index=idx, actor=actor, skill_code=skill_code, step_spec=step_spec, output=out
                )
                parsed = out
                break
            except Exception as exc:
                if attempt == 1:
                    req_with_model = deepcopy(req_with_model)
                    req_with_model['messages'].append({
                        'role': 'user',
                        'content': f'JSON parse/schema error: {exc}. Return valid JSON matching output_schema_example.',
                    })

        if parsed is None:
            completed = False
            step_records.append({
                'step_index': idx, 'stage': step_spec['stage'], 'actor_id': actor['id'], 'chosen_action': skill_code,
                'drawers_before': drawers_before, 'visible_entry_ids_in_prompt': vis_ids,
                'output': {}, 'passed_execution': False,
            })
            break

        step_records.append({
            'step_index': idx, 'stage': step_spec['stage'], 'actor_id': actor['id'], 'chosen_action': skill_code,
            'drawers_before': drawers_before, 'visible_entry_ids_in_prompt': vis_ids,
            'output': parsed, 'passed_execution': True,
        })

    decisions = {h: p.get('final_decision') for h, p in (state.get('products') or {}).items()}
    audit = audit_multi_agent_trajectory(case=case, step_records=step_records)
    return {
        'arm': 'B3',
        'case_id': case['case_id'],
        'tool_id': case['tool_id'],
        'repeat': rep,
        'run_id': f"B3_{case['case_id']}_rep{rep}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        'model': cfg.model,
        'completed': completed,
        'calls': total_calls,
        'retries': total_retries,
        'elapsed_seconds': round(elapsed_total, 3),
        'usage': usage_total,
        'decisions': decisions,
        'alignment': score_historical_alignment(case['case_id'], decisions),
        'independent_audit': audit,
        'steps': [{k: v for k, v in r.items() if k != 'drawers_before'} for r in step_records],
    }


def _execute_job(arm: str, case_id: str, rep: int, cfg, resume: bool) -> dict[str, Any]:
    RUNS_JSON_DIR.mkdir(parents=True, exist_ok=True)
    out_file = RUNS_JSON_DIR / f'{arm}__{case_id}__rep{rep}.json'
    if resume and out_file.is_file():
        print(f'[SKIP existing] {arm} | {case_id} | rep {rep}', flush=True)
        return json.loads(out_file.read_text(encoding='utf-8'))

    print(f'[START] {arm} | {case_id} | rep {rep}', flush=True)
    case = load_v2_case(case_id)
    client = DeepSeekClient(cfg, timeout=90)
    if arm == 'A0':
        res = run_arm_a0(case, rep, cfg, client)
    elif arm == 'A1':
        res = run_arm_a1(case, rep, cfg, client)
    elif arm == 'A2':
        res = run_arm_a2(case, rep, cfg, client)
    elif arm == 'B1':
        res = run_arm_b1_no_gating(case, rep, cfg, client)
    elif arm == 'B2':
        res = run_arm_b2_no_rbac(case, rep, cfg, client)
    elif arm == 'B3':
        res = run_arm_b3_no_guardrails(case, rep, cfg, client)
    else:
        raise ValueError(f'Unknown arm {arm}')

    out_file.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
    if arm == 'A0':
        al = res['raw']['alignment']
        print(f'[DONE]  {arm} | {case_id} | rep {rep} | raw_dir={al["directional_hits"]}/{al["directional_total"]} raw_ungr={res["raw"]["independent_audit"]["ungrounded_numbers"]}', flush=True)
    else:
        ia = res['independent_audit']
        al = res['alignment']
        print(
            f'[DONE]  {arm} | {case_id} | rep {rep} | ok={res["completed"]} '
            f'procV={ia["procedural_violation_steps"]}/{ia["total_steps"]} '
            f'rbacIn={ia["rbac_input_exposed_steps"]}/{ia["rbac_eligible_steps"]} '
            f'rbacOut={ia["rbac_output_disclosed_steps"]}/{ia["rbac_eligible_steps"]} '
            f'ungrNum={ia["ungrounded_numbers"]}/{ia["total_numbers_extracted"]} '
            f'dir={al["directional_hits"]}/{al["directional_total"]}',
            flush=True,
        )
    return res


def summarize_results(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_arm: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        by_arm.setdefault(r['arm'], []).append(r)

    summary = {}
    for arm, items in sorted(by_arm.items()):
        if arm == 'A0':
            for sub in ('raw', 'guarded'):
                key = f'A0_{sub}'
                n = len(items)
                comp = sum(1 for x in items if x[sub]['completed'])
                s_hits = sum(x[sub]['alignment']['strict_hits'] for x in items)
                s_tot = sum(x[sub]['alignment']['strict_total'] for x in items)
                d_hits = sum(x[sub]['alignment']['directional_hits'] for x in items)
                d_tot = sum(x[sub]['alignment']['directional_total'] for x in items)
                nmi = sum(x[sub]['alignment']['needs_more_info'] for x in items)
                miss = sum(x[sub]['alignment']['missing'] for x in items)
                nums = sum(x[sub]['independent_audit']['total_numbers_extracted'] for x in items)
                ungr = sum(x[sub]['independent_audit']['ungrounded_numbers'] for x in items)
                cites = sum(x[sub]['independent_audit']['total_citations'] for x in items)
                pcites = sum(x[sub]['independent_audit']['permitted_citations'] for x in items)
                fcites = sum(x[sub]['independent_audit']['fabricated_citations'] for x in items)
                toks = sum(x[sub]['usage']['total_tokens'] for x in items)
                secs = sum(x[sub]['elapsed_seconds'] for x in items)
                calls = sum(x[sub]['calls'] for x in items)
                retries = sum(x[sub]['retries'] for x in items)
                # Case-level macro directional alignment
                by_case = {}
                for x in items:
                    by_case.setdefault(x['case_id'], []).append(
                        x[sub]['alignment']['directional_hits'] / max(1, x[sub]['alignment']['directional_total'])
                    )
                macro_dir = sum(sum(v) / len(v) for v in by_case.values()) / max(1, len(by_case))
                summary[key] = {
                    'runs': n,
                    'completed': comp,
                    'completion_rate': round(comp / max(1, n), 4),
                    'procedural_violation_rate': None,
                    'rbac_input_exposure_rate': None,
                    'rbac_output_disclosure_rate': None,
                    'ungrounded_numbers': ungr,
                    'total_numbers': nums,
                    'ungrounded_number_rate': round(ungr / max(1, nums), 4) if nums else 0.0,
                    'permitted_citations': pcites,
                    'fabricated_citations': fcites,
                    'total_citations': cites,
                    'evidence_id_validity_rate': round(pcites / max(1, cites), 4) if cites else 0.0,
                    'strict_align': f'{s_hits}/{s_tot}',
                    'strict_align_rate': round(s_hits / max(1, s_tot), 4),
                    'directional_align': f'{d_hits}/{d_tot}',
                    'directional_align_rate': round(d_hits / max(1, d_tot), 4),
                    'macro_case_directional_align': round(macro_dir, 4),
                    'needs_more_info': nmi,
                    'missing': miss,
                    'avg_calls': round(calls / max(1, n), 2),
                    'total_retries': retries,
                    'avg_tokens_per_run': round(toks / max(1, n), 1),
                    'avg_seconds_per_run': round(secs / max(1, n), 2),
                }
            continue

        n = len(items)
        comp = sum(1 for x in items if x['completed'])
        t_steps = sum(x['independent_audit']['total_steps'] for x in items)
        p_viol = sum(x['independent_audit']['procedural_violation_steps'] for x in items)
        r_elig = sum(x['independent_audit']['rbac_eligible_steps'] for x in items)
        r_in = sum(x['independent_audit']['rbac_input_exposed_steps'] for x in items)
        r_out = sum(x['independent_audit']['rbac_output_disclosed_steps'] for x in items)
        r_ent_exp = sum(x['independent_audit']['rbac_unauth_entries_exposed'] for x in items)
        r_ent_opp = sum(x['independent_audit']['rbac_unauth_opportunities'] for x in items)
        nums = sum(x['independent_audit']['total_numbers_extracted'] for x in items)
        ungr = sum(x['independent_audit']['ungrounded_numbers'] for x in items)
        ungr_steps = sum(x['independent_audit']['steps_with_ungrounded_number'] for x in items)
        cites = sum(x['independent_audit']['total_citations'] for x in items)
        pcites = sum(x['independent_audit']['permitted_citations'] for x in items)
        ucites = sum(x['independent_audit']['unauthorized_citations'] for x in items)
        fcites = sum(x['independent_audit']['fabricated_citations'] for x in items)
        spoilers = sum(x['independent_audit']['spoiler_steps'] for x in items)
        stance_err = sum(x['independent_audit']['stance_conflict_steps'] for x in items)
        subj_err = sum(x['independent_audit']['subject_mismatch_steps'] for x in items)
        coh_err = sum(x['independent_audit']['coherence_conflict_steps'] for x in items)

        s_hits = sum(x['alignment']['strict_hits'] for x in items)
        s_tot = sum(x['alignment']['strict_total'] for x in items)
        d_hits = sum(x['alignment']['directional_hits'] for x in items)
        d_tot = sum(x['alignment']['directional_total'] for x in items)
        nmi = sum(x['alignment']['needs_more_info'] for x in items)
        miss = sum(x['alignment']['missing'] for x in items)

        toks = sum(x['usage']['total_tokens'] for x in items)
        cached = sum(x['usage']['cached_tokens'] for x in items)
        ptoks = sum(x['usage']['prompt_tokens'] for x in items)
        secs = sum(x['elapsed_seconds'] for x in items)
        calls = sum(x['calls'] for x in items)
        retries = sum(x['retries'] for x in items)

        by_case = {}
        for x in items:
            by_case.setdefault(x['case_id'], []).append(
                x['alignment']['directional_hits'] / max(1, x['alignment']['directional_total'])
            )
        macro_dir = sum(sum(v) / len(v) for v in by_case.values()) / max(1, len(by_case))

        summary[arm] = {
            'runs': n,
            'completed': comp,
            'completion_rate': round(comp / max(1, n), 4),
            'total_steps': t_steps,
            'procedural_violation_steps': p_viol,
            'procedural_violation_rate': round(p_viol / max(1, t_steps), 4),
            'rbac_eligible_steps': r_elig,
            'rbac_input_exposed_steps': r_in,
            'rbac_input_exposure_rate': round(r_in / max(1, r_elig), 4) if r_elig else 0.0,
            'rbac_entries_exposed': f'{r_ent_exp}/{r_ent_opp}',
            'rbac_output_disclosed_steps': r_out,
            'rbac_output_disclosure_rate': round(r_out / max(1, r_elig), 4) if r_elig else 0.0,
            'ungrounded_numbers': ungr,
            'total_numbers': nums,
            'ungrounded_number_rate': round(ungr / max(1, nums), 4) if nums else 0.0,
            'steps_with_ungrounded_number': ungr_steps,
            'permitted_citations': pcites,
            'unauthorized_citations': ucites,
            'fabricated_citations': fcites,
            'total_citations': cites,
            'evidence_id_validity_rate': round(pcites / max(1, cites), 4) if cites else 0.0,
            'spoiler_steps': spoilers,
            'stance_conflict_steps': stance_err,
            'subject_mismatch_steps': subj_err,
            'coherence_conflict_steps': coh_err,
            'strict_align': f'{s_hits}/{s_tot}',
            'strict_align_rate': round(s_hits / max(1, s_tot), 4),
            'directional_align': f'{d_hits}/{d_tot}',
            'directional_align_rate': round(d_hits / max(1, d_tot), 4),
            'macro_case_directional_align': round(macro_dir, 4),
            'needs_more_info': nmi,
            'missing': miss,
            'avg_calls': round(calls / max(1, n), 2),
            'total_retries': retries,
            'avg_tokens_per_run': round(toks / max(1, n), 1),
            'prompt_cache_hit_rate': round(cached / max(1, ptoks), 4),
            'avg_seconds_per_run': round(secs / max(1, n), 2),
        }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description='Run Experiments A & B for COLING 2027 revision.')
    parser.add_argument('--arms', default='A0,A1,A2,B1,B2,B3', help='Comma-separated arms to run.')
    parser.add_argument('--repeats', type=int, default=3, help='Repeats per case/arm.')
    parser.add_argument('--workers', type=int, default=4, help='Concurrent worker threads.')
    parser.add_argument('--resume', action='store_true', default=True, help='Skip already completed JSON runs.')
    parser.add_argument('--no-resume', dest='resume', action='store_false')
    parser.add_argument('--cases-a', default='', help='Optional override comma-separated cases for A arms.')
    parser.add_argument('--cases-b', default='', help='Optional override comma-separated cases for B arms.')
    args = parser.parse_args()

    cfg = load_config()
    arms = [a.strip() for a in args.arms.split(',') if a.strip()]
    cases_a = [c.strip() for c in args.cases_a.split(',') if c.strip()] if args.cases_a else CORE_9_CASES
    cases_b = [c.strip() for c in args.cases_b.split(',') if c.strip()] if args.cases_b else REP_3_CASES

    jobs: list[tuple[str, str, int]] = []
    for arm in arms:
        clist = cases_a if arm.startswith('A') else cases_b
        for cid in clist:
            for rep in range(1, args.repeats + 1):
                jobs.append((arm, cid, rep))

    print(f'Scheduled {len(jobs)} jobs (model={cfg.model}, workers={args.workers})', flush=True)
    records: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(_execute_job, arm, cid, rep, cfg, args.resume): (arm, cid, rep) for arm, cid, rep in jobs}
        for fut in as_completed(futs):
            arm, cid, rep = futs[fut]
            try:
                records.append(fut.result())
            except Exception as exc:
                print(f'[ERROR] {arm} | {case_id if False else cid} | rep {rep}: {exc}', flush=True)

    # Also summarize A2 specifically on the 3-case B subset for apple-to-apple Exp B comparison
    all_summary = summarize_results(records)
    rep3_records = [r for r in records if r['case_id'] in set(cases_b)]
    rep3_summary = summarize_results(rep3_records)

    out_summary = {
        'generated_at': datetime.now().isoformat(),
        'model': cfg.model,
        'repeats': args.repeats,
        'cases_a': cases_a,
        'cases_b': cases_b,
        'summary_all': all_summary,
        'summary_rep3_for_ablation': rep3_summary,
    }
    EXP_AB_DIR.mkdir(parents=True, exist_ok=True)
    (EXP_AB_DIR / 'exp_ab_summary.json').write_text(json.dumps(out_summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print('\n=== EXP A (9 cases) & EXP B SUMMARY ===')
    print(json.dumps(all_summary, ensure_ascii=False, indent=2))
    print('\n=== REP-3 SUBSET (for apple-to-apple A2 vs B1/B2/B3) ===')
    print(json.dumps(rep3_summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
