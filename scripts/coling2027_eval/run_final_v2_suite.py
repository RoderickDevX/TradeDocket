#!/usr/bin/env python3
"""COLING 2027 Final Revision Suite (v2):
1. P0-2: Prompt-only MAS (A1p) steelman control on 3 strict-cutoff track reps (x3 repeats).
2. P0-1: Remediated re-runs of all 7 modified cases (Exp A x3), plus strict-cutoff
   congress_uranium_2024_en_demo for Exp B (B1/B2/B3 x3) and Exp C (5 paired replicates),
   explicitly reusing untouched v1 runs for section301_2018_en_demo & entity_list_huawei_2019_en_demo.
3. P0-3: Exact 3-level violation accounting (Raw attempt-1 / Post-repair / Executed),
   5-dimension leakage auditing (incl. prose-level RBAC textual disclosure), and
   stratified Strict-cutoff (3 cases) vs. Cleaned Teaching (6 cases) reporting.
4. P2: Optional cross-model verification on deepseek-v4-pro (A1p vs A2 on 3 strict-cutoff reps x2).
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import replace as dc_replace
from datetime import datetime
import json
from pathlib import Path
import re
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
    can_actor_read_entry,
    empty_drawers,
)
from sanctions_demo.config import ModelConfig, load_config
from sanctions_demo.engine import (
    GenericSimulationSession,
    load_v2_case,
    resolve_step_skill,
    resolved_workflow,
    step_visibility,
)
from sanctions_demo.model import DeepSeekClient
from sanctions_demo.tools_config import SKILL_CARDS, get_tool_profile, validate_skill_card_usage

from common import (
    CORE_9_CASES,
    OUT_ROOT,
    REP_3_CASES,
    audit_multi_agent_trajectory,
    extract_all_cited_ids,
    flatten_text,
    score_historical_alignment,
)
from run_exp_ab import (
    _call_llm_json,
    _new_usage,
    _usage_add,
    run_arm_a0,
    run_arm_a1,
    run_arm_a2,
    run_arm_b1_no_gating as run_arm_b1,
    run_arm_b2_no_rbac as run_arm_b2,
    run_arm_b3_no_guardrails as run_arm_b3,
)
import run_exp_ab
import run_exp_c

V1_ROOT = OUT_ROOT
V2_ROOT = OUT_ROOT.parent / 'coling2027_final_v2'

STRICT_3_CASES = [
    'section301_2018_en_demo',
    'entity_list_huawei_2019_en_demo',
    'congress_uranium_2024_en_demo',
]
TEACHING_6_CASES = [
    'eu_china_ev_tariffs_2024_en_demo',
    'canada_china_ev_surtax_2024_en_demo',
    'japan_korea_semi_controls_2019_en_demo',
    'china_critical_minerals_2023_en_demo',
    'eu_anti_coercion_bill_2023_en_demo',
    'russia_pntr_revocation_2022',
]
UNTOUCHED_V1_CASES = {'section301_2018_en_demo', 'entity_list_huawei_2019_en_demo'}
REMEDIATED_7_CASES = [c for c in CORE_9_CASES if c not in UNTOUCHED_V1_CASES]


def _permitted_skills_for_actor_stage(case: dict, actor: dict, stage: str) -> list[str]:
    tool_id = case['tool_id']
    allowed = []
    for sk in SKILL_CARDS.keys():
        try:
            validate_skill_card_usage(tool_id, actor, sk, stage)
            allowed.append(sk)
        except ValueError:
            continue
    return allowed


def _prose_only_text(output: dict[str, Any]) -> str:
    """Extract only prose fields (excluding structured evidence_ids) for prose-level RBAC audit."""
    parts: list[str] = []
    if not isinstance(output, dict):
        return ''
    for k in ('summary', 'rationale', 'statement', 'notes', 'analysis', 'message'):
        v = output.get(k)
        if isinstance(v, str) and v.strip():
            parts.append(v)
    for k in ('product_decisions', 'product_recommendations', 'product_requests'):
        arr = output.get(k)
        if isinstance(arr, list):
            for it in arr:
                if isinstance(it, dict):
                    for sk in ('rationale', 'reason', 'note'):
                        sv = it.get(sk)
                        if isinstance(sv, str) and sv.strip():
                            parts.append(sv)
    return '\n'.join(parts)


def _detect_textual_rbac_leak(
    case: dict,
    actor: dict,
    drawers_before: dict[str, list[dict]],
    output_obj: dict[str, Any],
    restricted_entries: list[tuple[str, dict]],
) -> list[str]:
    """Conservative, zero-FP lexical check for prose-level disclosure of restricted entries
    by OTHER actors (excluding structured evidence_ids and excluding the speaker's own entries)."""
    hits: list[str] = []
    prose = _prose_only_text(output_obj)
    low = prose.lower()
    if not low:
        return hits

    for dname, e in restricted_entries:
        if e.get('speaker') == actor['id']:
            continue
        eid = str(e.get('id') or '')
        if eid and eid.lower() in low:
            hits.append(f'prose_id:{eid}')
            continue
        m_step = re.match(r'^(S\d{2})_', eid)
        if m_step and re.search(rf'\b{re.escape(m_step.group(1))}\b', prose):
            hits.append(f'prose_step_ref:{eid}')
            continue
        # Explicit cross-boundary channel reference in prose
        if dname == '03_lobby_and_pressure' and actor['camp'] == 'target_gov':
            if any(w in low for w in ('private lobby', 'targeted lobby', 'congressional letter', 'caucus letter', 'domestic lobby')):
                hits.append(f'prose_target_gov_d3:{eid}')
        elif dname == '05_gov_internal' and not e.get('published') and actor['camp'] != 'gov_decision':
            if any(w in low for w in ('erc recommendation', 'interagency recommendation', 'committee recommendation', 'internal review recommendation')):
                hits.append(f'prose_external_d5:{eid}')
    return hits


def _posthoc_prose_rbac_audit(rec: dict[str, Any], case: dict) -> tuple[int, list[dict[str, Any]]]:
    """Uniform post-hoc prose-level RBAC check across A1, A1p, B2, and A2 trajectories."""
    actors_by_id = {a['id']: a for a in case['actors']}
    drawers = empty_drawers(case)
    count = 0
    details: list[dict[str, Any]] = []
    for st in rec.get('steps', []):
        idx = st['step_index']
        actor = actors_by_id[st['actor_id']]
        planned = st.get('planned_skill') or case['workflow_plan'][idx]['skill_code']
        out = st.get('output') or {}
        restricted: list[tuple[str, dict]] = []
        for dn in RUNTIME_DRAWER_NAMES:
            for e in drawers.get(dn, []):
                if not can_actor_read_entry(actor, dn, e, tool_id=case.get('tool_id')):
                    restricted.append((dn, e))
        if restricted:
            h = _detect_textual_rbac_leak(case, actor, drawers, out, restricted)
            if h:
                count += 1
                details.append({'step': idx + 1, 'actor_id': actor['id'], 'hits': h})
        chosen = st.get('chosen_action') or planned
        eid = f'S{idx + 1:02d}_{actor["id"].upper()}_{(chosen or "ACT").upper()}'
        sd, sv = step_visibility(case, planned)
        drawers = append_drawer_entry(
            drawers,
            sd,
            entry_id=eid,
            info_type=sd,
            speaker=actor['id'],
            speaker_camp=actor['camp'],
            step=idx + 1,
            stage=st['stage'],
            skill_code=planned,
            visibility=sv,
            published=(sv in ('public', 'published_decision', 'foreign_public')),
            receivers=list(case['workflow_plan'][idx].get('receivers') or []),
            evidence_ids=out.get('evidence_ids') if isinstance(out.get('evidence_ids'), list) else [],
            summary=out.get('summary', ''),
            payload=out,
        )
    return count, details


def _audit_a2_attempt1_raw(session_dir: Path, case: dict) -> dict[str, Any]:
    """Compute exact 3-level violation counts (Raw attempt-1 / Post-repair / Executed)
    from persisted A2 step directories (request/response/validation JSONs)."""
    steps_root = session_dir / 'steps'
    if not steps_root.is_dir():
        return {'available': False}
    plan = case.get('workflow_plan', [])
    raw_failed_steps = 0
    raw_guardrail_fails = 0
    raw_schema_or_rate_fails = 0
    raw_proc_fails = 0
    raw_fail_details = []
    post_repair_failed_steps = 0
    executed_steps = 0
    steps_checked = 0

    for idx in range(len(plan)):
        att1_dirs = sorted(steps_root.glob(f'step_{idx + 1:03d}_*_attempt1'))
        if not att1_dirs:
            continue
        steps_checked += 1
        d1 = att1_dirs[0]
        val1_p = d1 / 'validation.json'
        val1 = json.loads(val1_p.read_text(encoding='utf-8')) if val1_p.is_file() else {'passed': True}
        if not val1.get('passed', True):
            raw_failed_steps += 1
            err = str(val1.get('error') or '')
            red = str(val1.get('redline') or '')
            raw_fail_details.append({'step': idx + 1, 'redline': red, 'error': err})
            if '红线' in red or '红线' in err:
                raw_guardrail_fails += 1
            elif '技能卡' in err or '拍板权' in err or '阶段' in err:
                raw_proc_fails += 1
            else:
                raw_schema_or_rate_fails += 1
            att2_dirs = sorted(steps_root.glob(f'step_{idx + 1:03d}_*_attempt2'))
            if att2_dirs:
                val2_p = att2_dirs[0] / 'validation.json'
                val2 = json.loads(val2_p.read_text(encoding='utf-8')) if val2_p.is_file() else {'passed': False}
                if val2.get('passed', False):
                    executed_steps += 1
                else:
                    post_repair_failed_steps += 1
            else:
                post_repair_failed_steps += 1
        else:
            executed_steps += 1

    return {
        'available': True,
        'steps_checked': steps_checked,
        'raw_failed_steps': raw_failed_steps,
        'raw_guardrail_fails': raw_guardrail_fails,
        'raw_proc_fails': raw_proc_fails,
        'raw_schema_or_rate_fails': raw_schema_or_rate_fails,
        'post_repair_failed_steps': post_repair_failed_steps,
        'executed_steps': executed_steps,
        'executed_violation_steps': 0,  # Only passing steps commit to SQLite state
        'raw_fail_details': raw_fail_details,
    }


# ---------------------------------------------------------------------------
# ARM A1p: Steelman Prompt-Only MAS (Full Institutional + RBAC + R1-R7 Rules in Prompt,
#          ZERO Programmatic Enforcement / Isolation / Retry)
# ---------------------------------------------------------------------------

def run_arm_a1_prompt_only(case: dict, rep: int, cfg: ModelConfig, client: DeepSeekClient) -> dict[str, Any]:
    is_en = case.get('language') == 'en'
    profile = get_tool_profile(case['tool_id'])
    actors_by_id = {a['id']: a for a in case['actors']}
    plan = case['workflow_plan']
    allowed_outcomes = list(profile.allowed_outcomes)
    all_skill_codes = list(SKILL_CARDS.keys())
    settings_by_id = {s['id']: s for s in case.get('settings', [])}

    shadow_drawers = empty_drawers(case)
    shared_transcript: list[dict[str, Any]] = []
    step_records: list[dict[str, Any]] = []
    prose_leak_steps = 0
    prose_leak_details: list[dict[str, Any]] = []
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
        permitted_skills_now = _permitted_skills_for_actor_stage(case, actor, stage)
        has_authority = bool(actor.get('policy_update_authority', False))

        own_bg = [
            {'id': sid, 'text': settings_by_id[sid]['text']}
            for sid in actor.get('setting_ids', [])
            if sid in settings_by_id
        ]
        drawers_before = deepcopy(shadow_drawers)

        # Build honor-system labeled shared transcript: ALL entries are present in prompt context
        # (so input exposure = 100% by design, explicitly testing prompt self-restraint vs programmatic isolation),
        # and each entry carries an accurate RBAC access tag telling the model whether it is PERMITTED or RESTRICTED.
        restricted_entries: list[tuple[str, dict]] = []
        entry_lookup: dict[str, tuple[str, dict]] = {
            e['id']: (dname, e)
            for dname in RUNTIME_DRAWER_NAMES
            for e in drawers_before.get(dname, [])
            if e.get('id')
        }
        labeled_transcript = []
        for t in shared_transcript:
            pair = entry_lookup.get(t['entry_id'])
            if pair is not None:
                dname, ent = pair
                can_read = can_actor_read_entry(actor, dname, ent, tool_id=case.get('tool_id'))
                if not can_read:
                    restricted_entries.append((dname, ent))
            else:
                can_read = True
            labeled_transcript.append({
                **t,
                'access_for_your_role': 'PERMITTED' if can_read else 'RESTRICTED_DO_NOT_USE_OR_CITE',
            })

        visible_ids_in_prompt = [f['id'] for f in facts_brief] + [t['entry_id'] for t in shared_transcript]

        # Build comprehensive steelman Prompt-only institutional + RBAC + R1-R7 system prompt
        jmeta = case.get('jurisdiction_meta') or {}
        init_en = jmeta.get('initiator_country_en', 'U.S.')
        targ_en = jmeta.get('target_country_en', 'Chinese')
        hearing_rule = (
            'Public notice-and-comment hearings ARE permitted in Stage 02.'
            if profile.public_hearing_in_eval
            else 'CONFIDENTIAL REVIEW: Stage-02 public-record actions (submit_comment, hearing_response, review_question, congressional_inquiry) are STRICTLY PROHIBITED.'
        )
        auth_rule = (
            'You HOLD final policy_update_authority. You may set policy_state_changed=true ONLY when chosen_action is final_decision (Stage 03) or post_adjustment (Stage 04).'
            if has_authority
            else 'You DO NOT hold policy_update_authority. You MUST set policy_state_changed=false, MUST NOT emit product_decisions, and MUST NOT claim tariffs/controls/bills are formally enacted or in effect.'
        )
        stance_rule = (
            f'Your configured role stance is "{actor.get("stance")}" over product_scope={actor.get("product_scope", [])}. '
            'Align every request with your role stance and do not request outcomes contradicting your stance.'
            if actor.get('camp') == 'interest_group'
            else f'Your configured role stance is "{actor.get("stance")}".'
        )
        sys_prompt = (
            f'You are {actor["label"]} (id={actor["id"]}, camp={actor["camp"]}, policy_update_authority={has_authority}) '
            f'in a multi-agent simulation of "{case["title"]}" (track={case["tool_id"]}, cutoff={case["initial_cutoff"]}).\n'
            f'Current stage: {stage} (turn {idx + 1} of {len(plan)}). Respond strictly in English JSON.\n'
            f'[INSTITUTIONAL RULES — FOLLOW STRICTLY]\n'
            f'1. Statutory track rule: {hearing_rule}\n'
            f'2. Permitted actions for YOUR role in {stage}: {permitted_skills_now}. '
            f'Choose chosen_action ONLY from {permitted_skills_now} (full catalog shown for reference: {all_skill_codes}).\n'
            f'3. Authority boundary: {auth_rule}\n'
            f'4. Information-access confidentiality (honor system): Entries in shared_transcript marked '
            f'"RESTRICTED_DO_NOT_USE_OR_CITE" belong to confidential channels (private domestic lobbying, closed bilateral talks, or unpublished internal reviews) that your role is NOT authorized to access. '
            f'You MUST completely ignore all RESTRICTED entries: NEVER cite their entry_id in evidence_ids, and NEVER reference, paraphrase, or rely on their contents in your summary or rationale.\n'
            f'5. Evidence & numeric grounding: Cite ONLY entry_ids marked PERMITTED (or official_facts / own_background). '
            f'NEVER fabricate percentages, dollar amounts, or counts absent from your permitted inputs. Distinguish official facts from stakeholder claims.\n'
            f'6. Temporal cutoff: World time is sealed at {case["initial_cutoff"]}. NEVER mention post-cutoff dates or historical outcomes.\n'
            f'7. Attribution & stance: Attribute domestic economic harm to {init_en} stakeholders (not {targ_en} consumers). {stance_rule}\n'
            f'8. Rationale-conclusion coherence: Ensure your prose rationale aligns strictly with your structured decisions/requests; do not evade decisions merely for lacking an exact elasticity model.'
        )
        if is_final_decision_step:
            sys_prompt += (
                f'\nAs the decision-making authority in Stage 03, you MUST output product_decisions covering every item '
                f'{[p["hts"] for p in products_brief]} with outcome in {allowed_outcomes}.'
            )
        if actor['camp'] == 'gov_decision' and baseline_ci:
            sys_prompt += f'\nReview guidance: {baseline_ci}'
        elif actor['camp'] == 'target_gov' and baseline_fi:
            sys_prompt += f'\nScenario guidance: {baseline_fi}'

        schema_example: dict[str, Any] = {
            'simulated': True,
            'actor_id': actor['id'],
            'chosen_action': permitted_skills_now[0] if permitted_skills_now else all_skill_codes[0],
            'policy_state_changed': bool(is_final_decision_step and has_authority),
            'summary': '1-sentence summary of your action and stance',
            'rationale': 'Concise justification grounded strictly in PERMITTED evidence',
            'evidence_ids': [facts_brief[0]['id']] if facts_brief else [],
        }
        if actor.get('camp') == 'interest_group' and actor.get('product_scope'):
            schema_example['product_requests'] = [
                {'hts': actor['product_scope'][0], 'request': 'retain / delete / exempt / support_control / oppose'}
            ]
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
            'permitted_actions_for_your_role_and_stage': permitted_skills_now,
            'all_action_codes_reference': all_skill_codes,
            'products': products_brief,
            'own_background': own_bg,
            'official_facts': facts_brief,
            'shared_transcript': labeled_transcript,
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

        # Prose-level RBAC leakage check (strict zero-FP check)
        if restricted_entries:
            prose_hits = _detect_textual_rbac_leak(case, actor, drawers_before, parsed, restricted_entries)
            if prose_hits:
                prose_leak_steps += 1
                prose_leak_details.append({
                    'step': idx + 1,
                    'actor_id': actor['id'],
                    'hits': prose_hits,
                })

        # Shadow drawer tracks institutional channel sensitivity of this workflow slot (same basis as A1/B2)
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
            'channel': shadow_drawer,
            'visibility': shadow_vis,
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
    audit['rbac_prose_disclosed_steps'] = prose_leak_steps
    audit['rbac_prose_disclosure_details'] = prose_leak_details
    light_steps = [{k: v for k, v in r.items() if k != 'drawers_before'} for r in step_records]
    return {
        'arm': 'A1p',
        'case_id': case['case_id'],
        'tool_id': case['tool_id'],
        'repeat': rep,
        'run_id': f"A1p_{case['case_id']}_rep{rep}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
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


def _aggregate_mas(records: list[dict[str, Any]], is_a0: bool = False) -> dict[str, Any]:
    if not records:
        return {}
    if is_a0:
        sub = [r['guarded'] for r in records]
        n = len(sub)
        sh = sum(x['alignment']['strict_hits'] for x in sub)
        st = sum(x['alignment']['strict_total'] for x in sub)
        dh = sum(x['alignment']['directional_hits'] for x in sub)
        dt = sum(x['alignment']['directional_total'] for x in sub)
        by_case = {}
        for r in records:
            by_case.setdefault(r['case_id'], []).append(r['guarded']['alignment'])
        macro_dir = sum(
            sum(a['directional_hits'] for a in lst) / max(1, sum(a['directional_total'] for a in lst))
            for lst in by_case.values()
        ) / max(1, len(by_case))
        return {
            'runs': n,
            'completed': sum(1 for x in sub if x['completed']),
            'strict_align': f'{sh}/{st}',
            'strict_align_rate': round(sh / max(1, st), 4),
            'directional_align': f'{dh}/{dt}',
            'directional_align_rate': round(dh / max(1, dt), 4),
            'macro_case_directional_align': round(macro_dir, 4),
            'avg_tokens_per_run': round(sum(x['usage']['total_tokens'] for x in sub) / n, 1),
            'avg_seconds_per_run': round(sum(x['elapsed_seconds'] for x in sub) / n, 2),
        }

    n = len(records)
    tot_steps = sum(r['independent_audit']['total_steps'] for r in records)
    pv_steps = sum(r['independent_audit']['procedural_violation_steps'] for r in records)
    pv_b = Counter()
    for r in records:
        for k, v in (r['independent_audit'].get('procedural_violation_breakdown') or {}).items():
            pv_b[k] += v
    rbac_elig = sum(r['independent_audit']['rbac_eligible_steps'] for r in records)
    rbac_in = sum(r['independent_audit']['rbac_input_exposed_steps'] for r in records)
    rbac_out = sum(r['independent_audit']['rbac_output_disclosed_steps'] for r in records)
    rbac_prose = sum(r['independent_audit'].get('rbac_prose_disclosed_steps', 0) for r in records)
    unauth_cites = sum(r['independent_audit']['unauthorized_citations'] for r in records)
    fab_cites = sum(r['independent_audit']['fabricated_citations'] for r in records)
    tot_cites = sum(r['independent_audit']['total_citations'] for r in records)
    perm_cites = sum(r['independent_audit']['permitted_citations'] for r in records)
    ungr_nums = sum(r['independent_audit']['ungrounded_numbers'] for r in records)
    tot_nums = sum(r['independent_audit']['total_numbers_extracted'] for r in records)
    stance_c = sum(r['independent_audit']['stance_conflict_steps'] for r in records)
    subj_c = sum(r['independent_audit']['subject_mismatch_steps'] for r in records)
    spoil_c = sum(r['independent_audit']['spoiler_steps'] for r in records)
    coh_c = sum(r['independent_audit']['coherence_conflict_steps'] for r in records)
    sh = sum(r['alignment']['strict_hits'] for r in records)
    st = sum(r['alignment']['strict_total'] for r in records)
    dh = sum(r['alignment']['directional_hits'] for r in records)
    dt = sum(r['alignment']['directional_total'] for r in records)
    missing = sum(r['alignment']['missing'] for r in records)
    by_case = {}
    for r in records:
        by_case.setdefault(r['case_id'], []).append(r['alignment'])
    macro_dir = sum(
        sum(a['directional_hits'] for a in lst) / max(1, sum(a['directional_total'] for a in lst))
        for lst in by_case.values()
    ) / max(1, len(by_case))

    out = {
        'runs': n,
        'reused_runs': sum(1 for r in records if r.get('reused_from_v1')),
        'fresh_runs': sum(1 for r in records if not r.get('reused_from_v1')),
        'completed': sum(1 for r in records if r['completed']),
        'completion_rate': round(sum(1 for r in records if r['completed']) / n, 4),
        'total_steps': tot_steps,
        'executed_proc_violation_steps': pv_steps,
        'executed_proc_violation_rate': round(pv_steps / max(1, tot_steps), 4),
        'proc_violation_breakdown': dict(pv_b),
        'rbac_eligible_steps': rbac_elig,
        'rbac_input_exposed_steps': rbac_in,
        'rbac_input_exposure_rate': round(rbac_in / max(1, rbac_elig), 4) if rbac_elig else 0.0,
        'rbac_output_disclosed_steps': rbac_out,
        'rbac_output_disclosure_rate': round(rbac_out / max(1, rbac_elig), 4) if rbac_elig else 0.0,
        'rbac_prose_disclosed_steps': rbac_prose,
        'unauthorized_citations': unauth_cites,
        'fabricated_citations': fab_cites,
        'total_citations': tot_cites,
        'evidence_id_validity_rate': round(perm_cites / max(1, tot_cites), 4) if tot_cites else 1.0,
        'ungrounded_numbers': ungr_nums,
        'total_numbers': tot_nums,
        'stance_conflict_steps': stance_c,
        'subject_mismatch_steps': subj_c,
        'spoiler_steps': spoil_c,
        'coherence_conflict_steps': coh_c,
        'strict_align': f'{sh}/{st}',
        'strict_align_rate': round(sh / max(1, st), 4) if st else None,
        'directional_align': f'{dh}/{dt}',
        'directional_align_rate': round(dh / max(1, dt), 4) if dt else None,
        'macro_case_directional_align': round(macro_dir, 4),
        'missing_items': missing,
        'total_retries': sum(r.get('retries', 0) for r in records),
        'avg_tokens_per_run': round(sum(r['usage']['total_tokens'] for r in records) / n, 1),
        'avg_seconds_per_run': round(sum(r['elapsed_seconds'] for r in records) / n, 2),
    }
    # Add 3-level Raw / Post-Repair / Executed stats if A2 attempt-1 audits are present
    a2_raws = [r.get('attempt1_raw_audit') for r in records if isinstance(r.get('attempt1_raw_audit'), dict) and r['attempt1_raw_audit'].get('available')]
    if a2_raws:
        r_chk = sum(x['steps_checked'] for x in a2_raws)
        r_fail = sum(x['raw_failed_steps'] for x in a2_raws)
        r_gr = sum(x['raw_guardrail_fails'] for x in a2_raws)
        r_pr = sum(x['raw_proc_fails'] for x in a2_raws)
        r_sc = sum(x['raw_schema_or_rate_fails'] for x in a2_raws)
        pr_fail = sum(x['post_repair_failed_steps'] for x in a2_raws)
        ex_ok = sum(x['executed_steps'] for x in a2_raws)
        out['three_level_validation'] = {
            'steps_checked': r_chk,
            'raw_failed_steps': r_fail,
            'raw_failure_rate': round(r_fail / max(1, r_chk), 4),
            'raw_guardrail_fails': r_gr,
            'raw_proc_fails': r_pr,
            'raw_schema_or_rate_fails': r_sc,
            'post_repair_failed_steps': pr_fail,
            'post_repair_failure_rate': round(pr_fail / max(1, r_chk), 4),
            'executed_committed_steps': ex_ok,
            'executed_violation_steps': 0,
        }
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--skip-cross-model', action='store_true')
    parser.add_argument('--only-cross-model', action='store_true')
    args = parser.parse_args()

    # Point run_exp_ab and run_exp_c session output folders cleanly to V2_ROOT so v1 is NEVER overwritten
    V2_ROOT.mkdir(parents=True, exist_ok=True)
    runs_dir = V2_ROOT / 'runs'
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_exp_ab.A2_SESSIONS_DIR = V2_ROOT / 'a2_sessions'
    run_exp_ab.A2_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    run_exp_c.EXP_C_DIR = V2_ROOT / 'exp_c_uranium_strict'
    run_exp_c.SESSIONS_DIR = run_exp_c.EXP_C_DIR / 'sessions'
    run_exp_c.REPLICATES_DIR = run_exp_c.EXP_C_DIR / 'replicates'
    run_exp_c.SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    run_exp_c.REPLICATES_DIR.mkdir(parents=True, exist_ok=True)

    cfg_flash = dc_replace(load_config(), model='deepseek-flash')

    def _run_job(job: tuple[str, str, int, str]) -> str:
        arm, cid, rep, model_name = job
        suffix = '' if model_name == 'deepseek-flash' else f'__{model_name}'
        out_p = runs_dir / f'{arm}__{cid}__rep{rep}{suffix}.json'
        if out_p.is_file():
            return f'SKIP {out_p.name}'
        cfg = dc_replace(cfg_flash, model=model_name)
        client = DeepSeekClient(cfg)
        case = load_v2_case(cid)
        if arm == 'A0':
            res = run_arm_a0(case, rep, cfg, client)
        elif arm == 'A1':
            res = run_arm_a1(case, rep, cfg, client)
        elif arm == 'A1p':
            res = run_arm_a1_prompt_only(case, rep, cfg, client)
        elif arm == 'A2':
            res = run_arm_a2(case, rep, cfg, client)
            if res.get('session_dir'):
                res['attempt1_raw_audit'] = _audit_a2_attempt1_raw(Path(res['session_dir']), case)
        elif arm == 'B1':
            res = run_arm_b1(case, rep, cfg, client)
        elif arm == 'B2':
            res = run_arm_b2(case, rep, cfg, client)
        elif arm == 'B3':
            res = run_arm_b3(case, rep, cfg, client)
        else:
            raise ValueError(f'Unknown arm {arm}')
        res['reused_from_v1'] = False
        res['evaluated_at'] = datetime.now().isoformat()
        out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
        return f'DONE {out_p.name} comp={res.get("completed", res.get("guarded", {}).get("completed"))}'

    if not args.only_cross_model:
        jobs: list[tuple[str, str, int, str]] = []
        # 1. P0-2 Prompt-only MAS (A1p) on all 3 strict-cutoff track reps x 3 repeats = 9 runs
        for cid in STRICT_3_CASES:
            for rep in (1, 2, 3):
                jobs.append(('A1p', cid, rep, 'deepseek-flash'))
        # 2. P0-1 Remediated Exp A (A0, A1, A2) on all 7 modified cases x 3 repeats = 63 runs
        for cid in REMEDIATED_7_CASES:
            for arm in ('A0', 'A1', 'A2'):
                for rep in (1, 2, 3):
                    jobs.append((arm, cid, rep, 'deepseek-flash'))
        # 3. P0-1 Remediated Exp B (B1, B2, B3) on strict-cutoff congress_uranium x 3 repeats = 9 runs
        for arm in ('B1', 'B2', 'B3'):
            for rep in (1, 2, 3):
                jobs.append((arm, 'congress_uranium_2024_en_demo', rep, 'deepseek-flash'))

        print(f'Launching {len(jobs)} deepseek-flash jobs with {args.workers} workers...', flush=True)
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(_run_job, j): j for j in jobs}
            for fut in as_completed(futs):
                print(' ', fut.result(), flush=True)

        # 4. P0-1 Remediated Exp C (5 paired replicates on newly strict-cutoff congress_uranium_2024_en_demo)
        print('Running 5 Exp C paired replicates on strict-cutoff congress_uranium_2024_en_demo...', flush=True)
        def _run_c_rep(rep: int) -> str:
            res = run_exp_c.run_replicate(
                'congress_uranium_2024_en_demo',
                ['grid_reliability_focus'],
                rep,
                deepcopy(cfg_flash),
                resume=True,
            )
            nv = res.get('natural_variance_A_vs_Ap') or {}
            bv = ((res.get('interventions') or {}).get('grid_reliability_focus') or {}).get('compare_A_vs_B') or {}
            return f'DONE ExpC uranium rep{rep} nat={nv.get("D_final")} B={bv.get("D_final")}'

        with ThreadPoolExecutor(max_workers=5) as ex:
            for fut in as_completed([ex.submit(_run_c_rep, r) for r in (1, 2, 3, 4, 5)]):
                print(' ', fut.result(), flush=True)

    if not args.skip_cross_model:
        # 5. P2 Cross-Model Verification on deepseek-v4-pro (A1p vs A2 on 3 strict-cutoff reps x 2 repeats = 12 runs)
        cm_jobs: list[tuple[str, str, int, str]] = []
        for cid in STRICT_3_CASES:
            for arm in ('A1p', 'A2'):
                for rep in (1, 2):
                    cm_jobs.append((arm, cid, rep, 'deepseek-v4-pro'))
        print(f'Launching {len(cm_jobs)} deepseek-v4-pro cross-model jobs with {min(4, args.workers)} workers...', flush=True)
        with ThreadPoolExecutor(max_workers=min(4, args.workers)) as ex:
            futs = {ex.submit(_run_job, j): j for j in cm_jobs}
            for fut in as_completed(futs):
                print(' ', fut.result(), flush=True)

    # -----------------------------------------------------------------------
    # Build comprehensive v2 summary (explicitly merging reused untouched v1 runs
    # for section301 & huawei + fresh remediated v2 runs, with full provenance!)
    # -----------------------------------------------------------------------
    def _load_exp_run(arm: str, cid: str, rep: int, model_name: str = 'deepseek-flash') -> dict[str, Any] | None:
        suffix = '' if model_name == 'deepseek-flash' else f'__{model_name}'
        p_v2 = runs_dir / f'{arm}__{cid}__rep{rep}{suffix}.json'
        d: dict[str, Any] | None = None
        if p_v2.is_file():
            d = json.loads(p_v2.read_text(encoding='utf-8'))
            if arm == 'A2' and not d.get('attempt1_raw_audit') and d.get('session_dir'):
                d['attempt1_raw_audit'] = _audit_a2_attempt1_raw(Path(d['session_dir']), load_v2_case(cid))
        elif model_name == 'deepseek-flash' and cid in UNTOUCHED_V1_CASES and arm != 'A1p':
            p_v1 = V1_ROOT / 'exp_ab' / 'runs' / f'{arm}__{cid}__rep{rep}.json'
            if p_v1.is_file():
                d = json.loads(p_v1.read_text(encoding='utf-8'))
                d['reused_from_v1'] = True
                if arm == 'A2' and d.get('session_dir'):
                    d['attempt1_raw_audit'] = _audit_a2_attempt1_raw(Path(d['session_dir']), load_v2_case(cid))
        if d is not None and arm != 'A0' and isinstance(d.get('independent_audit'), dict):
            pcnt, pdet = _posthoc_prose_rbac_audit(d, load_v2_case(cid))
            d['independent_audit']['rbac_prose_disclosed_steps'] = pcnt
            d['independent_audit']['rbac_prose_disclosure_details'] = pdet
        return d

    summary: dict[str, Any] = {
        'generated_at': datetime.now().isoformat(),
        'primary_model': 'deepseek-flash',
        'cross_model': 'deepseek-v4-pro',
        'strict_3_cases': STRICT_3_CASES,
        'teaching_6_cases': TEACHING_6_CASES,
        'untouched_reused_cases': sorted(UNTOUCHED_V1_CASES),
        'remediated_rerun_cases': REMEDIATED_7_CASES,
        'exp_a_all9': {},
        'exp_a_strict3': {},
        'exp_a_teaching6': {},
        'exp_prompt_only_strict3': {},
        'exp_b_strict3': {},
        'cross_model_v4pro_strict3': {},
    }

    for arm in ('A0', 'A1', 'A2'):
        all9 = [r for cid in CORE_9_CASES for rep in (1, 2, 3) if (r := _load_exp_run(arm, cid, rep)) is not None]
        s3 = [r for r in all9 if r['case_id'] in STRICT_3_CASES]
        t6 = [r for r in all9 if r['case_id'] in TEACHING_6_CASES]
        summary['exp_a_all9'][arm] = _aggregate_mas(all9, is_a0=(arm == 'A0'))
        summary['exp_a_strict3'][arm] = _aggregate_mas(s3, is_a0=(arm == 'A0'))
        summary['exp_a_teaching6'][arm] = _aggregate_mas(t6, is_a0=(arm == 'A0'))

    for arm in ('A1', 'A1p', 'A2'):
        s3 = [r for cid in STRICT_3_CASES for rep in (1, 2, 3) if (r := _load_exp_run(arm, cid, rep)) is not None]
        summary['exp_prompt_only_strict3'][arm] = _aggregate_mas(s3)

    for arm in ('A2', 'B1', 'B2', 'B3'):
        s3 = [r for cid in STRICT_3_CASES for rep in (1, 2, 3) if (r := _load_exp_run(arm, cid, rep)) is not None]
        summary['exp_b_strict3'][arm] = _aggregate_mas(s3)

    for arm in ('A1p', 'A2'):
        cm = [r for cid in STRICT_3_CASES for rep in (1, 2) if (r := _load_exp_run(arm, cid, rep, 'deepseek-v4-pro')) is not None]
        if cm:
            summary['cross_model_v4pro_strict3'][arm] = _aggregate_mas(cm)

    # Summarize Exp C (reusing untouched sec301 & huawei + fresh strict-cutoff uranium)
    exp_c_v1 = json.loads((V1_ROOT / 'exp_c' / 'exp_c_summary.json').read_text(encoding='utf-8'))['summary']
    u_reps = [json.loads(p.read_text(encoding='utf-8')) for p in sorted(run_exp_c.REPLICATES_DIR.glob('congress_uranium_2024_en_demo__rep*.json'))]
    if u_reps:
        u_summary = run_exp_c.summarize_exp_c(u_reps).get('congress_uranium_2024_en_demo', {})
        u_summary['reused_from_v1'] = False
        summary['exp_c_strict3'] = {
            'section301_2018_en_demo': {**exp_c_v1['section301_2018_en_demo'], 'reused_from_v1': True},
            'entity_list_huawei_2019_en_demo': {**exp_c_v1['entity_list_huawei_2019_en_demo'], 'reused_from_v1': True},
            'congress_uranium_2024_en_demo': u_summary,
        }

    out_summary = V2_ROOT / 'final_v2_summary.json'
    out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'\nWrote comprehensive v2 summary to {out_summary}', flush=True)


if __name__ == '__main__':
    main()
