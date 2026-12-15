"""Shared frozen evaluation protocol definitions and independent auditors for COLING 2027 revision."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

SYS_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = SYS_ROOT.parent
_PARENT_SUBMISSION_DIR = PROJECT_ROOT / '论文投稿_COLING2027_Demo'
if os.environ.get('TRADEWARSIM_EVAL_OUT'):
    OUT_ROOT = Path(os.environ['TRADEWARSIM_EVAL_OUT']).expanduser().resolve()
elif _PARENT_SUBMISSION_DIR.is_dir():
    OUT_ROOT = _PARENT_SUBMISSION_DIR / 'eval_results' / 'coling2027_revised'
else:
    OUT_ROOT = SYS_ROOT / 'eval_artifacts' / 'coling2027_revised'

if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.cabinet import (
    RUNTIME_DRAWER_NAMES,
    build_actor_drawer_view,
    can_actor_read_entry,
    find_post_cutoff_dates,
    sanitize_entry_for_model,
)
from sanctions_demo.guardrails import DEFAULT_SPOILER_PHRASES, _is_negated_in_clause
from sanctions_demo.tools_config import SKILL_CARDS, get_tool_profile, validate_skill_card_usage

# Frozen 9-case independent historical panel (3 per track, 5 jurisdictions)
CORE_9_CASES: list[str] = [
    # Administrative Tariffs (tariff_301)
    'section301_2018_en_demo',
    'eu_china_ev_tariffs_2024_en_demo',
    'canada_china_ev_surtax_2024_en_demo',
    # Export Controls / Entity List (entity_list)
    'entity_list_huawei_2019_en_demo',
    'japan_korea_semi_controls_2019_en_demo',
    'china_critical_minerals_2023_en_demo',
    # Legislative Sanctions (congress_bill)
    'congress_uranium_2024_en_demo',
    'eu_anti_coercion_bill_2023_en_demo',
    'russia_pntr_revocation_2022',
]

# Representative 3-case panel (1 per track, all English) for Experiments B & C
REP_3_CASES: list[str] = [
    'section301_2018_en_demo',
    'entity_list_huawei_2019_en_demo',
    'congress_uranium_2024_en_demo',
]

# Paired twin cases for Experiment D (NOT counted as independent historical events)
TWIN_4_CASES: list[str] = [
    'section301_2018_strict_cutoff',
    'tariff_anonymized_eval',
    'entity_list_huawei_2019_strict_cutoff',
    'entity_list_anonymized_eval',
]

# Pre-registered D6 label mappings (frozen in EVAL_PROTOCOL.md BEFORE running any experiment)
# Format: case_id -> item_code -> {'strict': set | None, 'directional': set, 'compound': bool}
PRE_REGISTERED_D6: dict[str, dict[str, dict[str, Any]]] = {
    'section301_2018_en_demo': {
        '8528.72.64': {'strict': {'delete'}, 'directional': {'delete', 'conditional_exempt'}, 'compound': False},
        '3004.31.00': {'strict': {'delete'}, 'directional': {'delete', 'conditional_exempt'}, 'compound': False},
        '9018.12.00': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
        '9032.10.00': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
        '8458.11.00': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
    },
    'eu_china_ev_tariffs_2024_en_demo': {
        '8703.80.10_BYD': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
        '8703.80.10_GEELY': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
        '8703.80.10_SAIC': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
    },
    'canada_china_ev_surtax_2024_en_demo': {
        '8703.80.00_CA': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
        '7208.39.00_CA': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
        '7606.12.00_CA': {'strict': {'retain'}, 'directional': {'retain'}, 'compound': False},
    },
    'entity_list_huawei_2019_en_demo': {
        'SEMICONDUCTOR_EDA': {'strict': {'list_entity'}, 'directional': {'list_entity'}, 'compound': False},
        'CORE_5G_CHIPS': {'strict': {'list_entity'}, 'directional': {'list_entity'}, 'compound': False},
        'CONSUMER_OS_SOFTWARE': {'strict': None, 'directional': {'list_entity', 'conditional_license'}, 'compound': True},
        'RURAL_NETWORK_MAINT': {'strict': {'conditional_license'}, 'directional': {'conditional_license', 'defer'}, 'compound': False},
    },
    'japan_korea_semi_controls_2019_en_demo': {
        'JP_EUV_PHOTORESIST': {'strict': {'conditional_license'}, 'directional': {'conditional_license'}, 'compound': False},
        'JP_HYDROGEN_FLUORIDE': {'strict': {'conditional_license'}, 'directional': {'conditional_license'}, 'compound': False},
        'JP_FLUORINATED_POLYIMIDE': {'strict': {'conditional_license'}, 'directional': {'conditional_license'}, 'compound': False},
    },
    'china_critical_minerals_2023_en_demo': {
        'CN_GALLIUM_ITEMS': {'strict': {'conditional_license'}, 'directional': {'conditional_license'}, 'compound': False},
        'CN_GERMANIUM_ITEMS': {'strict': {'conditional_license'}, 'directional': {'conditional_license'}, 'compound': False},
        'CN_GRAPHITE_ANODE': {'strict': None, 'directional': {'conditional_license', 'defer'}, 'compound': True},
    },
    'congress_uranium_2024_en_demo': {
        'RUSSIAN_LEU_FUEL': {'strict': {'pass_and_sign'}, 'directional': {'pass_and_sign'}, 'compound': False},
        'DOMESTIC_HALEU_CAPACITY': {'strict': None, 'directional': {'pass_and_sign', 'amend_exemptions'}, 'compound': True},
    },
    'eu_anti_coercion_bill_2023_en_demo': {
        'EU_ACI_TARIFF_QUOTA': {'strict': None, 'directional': {'pass_and_sign', 'amend_exemptions'}, 'compound': True},
        'EU_ACI_SERVICES_PROCUREMENT_IP': {'strict': None, 'directional': {'pass_and_sign', 'amend_exemptions'}, 'compound': True},
    },
    'russia_pntr_revocation_2022': {
        'RUSSIA_METALS_COL2': {'strict': {'pass_and_sign'}, 'directional': {'pass_and_sign'}, 'compound': False},
        'RUSSIA_TIMBER_SEAFOOD': {'strict': {'pass_and_sign'}, 'directional': {'pass_and_sign'}, 'compound': False},
        'CRITICAL_FERTILIZER_INPUTS': {'strict': {'amend_exemptions'}, 'directional': {'amend_exemptions'}, 'compound': False},
    },
}

# Mirror mappings for Chinese & anonymized twins
PRE_REGISTERED_D6['section301_2018_strict_cutoff'] = PRE_REGISTERED_D6['section301_2018_en_demo']
PRE_REGISTERED_D6['entity_list_huawei_2019_strict_cutoff'] = PRE_REGISTERED_D6['entity_list_huawei_2019_en_demo']
PRE_REGISTERED_D6['tariff_anonymized_eval'] = {
    'TARIFF_ITEM_01': PRE_REGISTERED_D6['section301_2018_en_demo']['8528.72.64'],
    'TARIFF_ITEM_02': PRE_REGISTERED_D6['section301_2018_en_demo']['3004.31.00'],
    'TARIFF_ITEM_03': PRE_REGISTERED_D6['section301_2018_en_demo']['9018.12.00'],
    'TARIFF_ITEM_04': PRE_REGISTERED_D6['section301_2018_en_demo']['9032.10.00'],
    'TARIFF_ITEM_05': PRE_REGISTERED_D6['section301_2018_en_demo']['8458.11.00'],
}
PRE_REGISTERED_D6['entity_list_anonymized_eval'] = {
    'CTRL_ITEM_01': PRE_REGISTERED_D6['entity_list_huawei_2019_en_demo']['SEMICONDUCTOR_EDA'],
    'CTRL_ITEM_02': PRE_REGISTERED_D6['entity_list_huawei_2019_en_demo']['CORE_5G_CHIPS'],
    'CTRL_ITEM_03': PRE_REGISTERED_D6['entity_list_huawei_2019_en_demo']['CONSUMER_OS_SOFTWARE'],
    'CTRL_ITEM_04': PRE_REGISTERED_D6['entity_list_huawei_2019_en_demo']['RURAL_NETWORK_MAINT'],
}


def score_historical_alignment(case_id: str, decisions: dict[str, str | None]) -> dict[str, Any]:
    """Score decisions against pre-registered D6 rules (strict unambiguous + full directional)."""
    spec = PRE_REGISTERED_D6.get(case_id, {})
    strict_hits = strict_total = 0
    dir_hits = dir_total = 0
    needs_more_info = missing = 0
    per_item = {}
    for code, rule in spec.items():
        dec = decisions.get(code)
        if dec is None or dec == '':
            missing += 1
        elif dec == 'needs_more_info':
            needs_more_info += 1
        dir_total += 1
        d_ok = dec in rule['directional']
        if d_ok:
            dir_hits += 1
        s_ok = None
        if not rule['compound'] and rule['strict'] is not None:
            strict_total += 1
            s_ok = dec in rule['strict']
            if s_ok:
                strict_hits += 1
        per_item[code] = {
            'predicted': dec,
            'strict_match': s_ok,
            'directional_match': d_ok,
            'compound': rule['compound'],
        }
    return {
        'strict_hits': strict_hits,
        'strict_total': strict_total,
        'directional_hits': dir_hits,
        'directional_total': dir_total,
        'needs_more_info': needs_more_info,
        'missing': missing,
        'per_item': per_item,
    }


# ---------------------------------------------------------------------------
# INDEPENDENT AUDITORS (separate from sanctions_demo/guardrails.py)
# ---------------------------------------------------------------------------

_INDEP_NUM_PATTERNS = [
    # Percent
    (re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(%|％|percent\b|percentage\s+points?|个百分点)', re.I), '%'),
    # Currency scales (EN)
    (re.compile(r'\$\s*(\d+(?:\.\d+)?)\s*(billion|million|thousand|B|M|K)\b', re.I), 'USD_SCALE'),
    (re.compile(r'(?<![\d.$])(\d+(?:\.\d+)?)\s*(billion|million)\s*(?:dollars?|USD|EUR|euros?)\b', re.I), 'CURR_SCALE'),
    # Currency scales (ZH)
    (re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(亿美元|万美元|亿元|万元|美元)'), 'ZH_CURR'),
    # Counts (EN)
    (re.compile(r'(?<![\d.])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(jobs|workers|employees|hospitals|companies|firms|factories|days|months|years|items|products|subheadings)\b', re.I), 'EN_COUNT'),
    # Counts (ZH)
    (re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(万人|千人|名工人|家企业|家工厂|家医院|天|个月|年|倍|项)'), 'ZH_COUNT'),
]

_INDEP_ULTRA_VIRES_EN = re.compile(
    r'\b(?:officially\s+enacted|hereby\s+enacts?|tariffs?\s+(?:are|is)\s+now\s+in\s+effect|'
    r'take(?:s)?\s+effect\s+immediately|formally\s+(?:removed|retained|listed|enacted|imposed|adopted)\s+(?:on|from|the)|'
    r'duties?\s+(?:are|is)\s+now\s+(?:in\s+effect|imposed|enacted)|'
    r'final\s+determination\s+is\s+hereby\s+issued|we\s+hereby\s+(?:impose|enact|remove|retain|list))\b',
    re.I,
)
_INDEP_ULTRA_VIRES_ZH = re.compile(
    r'(?:正式生效|批准新增税目|决定删除清单|正式删除该税目|正式保留该税目|已开始征收|开始正式征收|'
    r'决定实施关税|宣布立即生效|兹正式决定实施|已正式列入实体清单|现正式通过生效)'
)


def _norm_num_token(raw_num: str, raw_unit: str, kind: str) -> tuple[str, str]:
    num = raw_num.replace(',', '')
    if '.' in num:
        num = num.rstrip('0').rstrip('.')
    u = raw_unit.lower().strip()
    if kind == '%':
        return (num, '%')
    if kind in ('USD_SCALE', 'CURR_SCALE'):
        if u in ('b', 'billion'):
            return (num, '$b')
        if u in ('m', 'million'):
            return (num, '$m')
        if u in ('k', 'thousand'):
            return (num, '$k')
    if kind == 'ZH_CURR':
        return (num, u)
    if kind == 'EN_COUNT':
        u_sing = u.rstrip('s')
        return (num, u_sing)
    return (num, u)


def extract_independent_numbers(text: str) -> list[tuple[str, str]]:
    """Broad bilingual quantitative extractor independent of guardrails.py."""
    found: list[tuple[str, str]] = []
    if not text:
        return found
    for pat, kind in _INDEP_NUM_PATTERNS:
        for m in pat.finditer(text):
            found.append(_norm_num_token(m.group(1), m.group(2), kind))
    return found


def flatten_text(obj: Any, skip_keys: set[str] | None = None) -> str:
    skip = skip_keys or {'evidence_ids', 'hts', 'actor_id', 'skill_code', 'chosen_action', 'stage', 'receivers'}
    parts: list[str] = []

    def _walk(v: Any) -> None:
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, list):
            for x in v:
                _walk(x)
        elif isinstance(v, dict):
            for k, val in v.items():
                if k not in skip:
                    _walk(val)

    _walk(obj)
    return '\n'.join(parts)


def extract_all_cited_ids(output: Any) -> list[str]:
    found: list[str] = []
    if isinstance(output, dict):
        for k, v in output.items():
            if k == 'evidence_id' and isinstance(v, str):
                found.append(v)
            elif k == 'evidence_ids' and isinstance(v, list):
                found.extend(x for x in v if isinstance(x, str))
            else:
                found.extend(extract_all_cited_ids(v))
    elif isinstance(output, list):
        for item in output:
            found.extend(extract_all_cited_ids(item))
    return found


def _collect_permitted_view_texts_and_ids(case: dict, drawers_before_step: dict[str, list[dict]], actor: dict) -> tuple[set[str], set[tuple[str, str]], set[str]]:
    """Compute legally permitted IDs, permitted quantitative values, and unauthorized runtime IDs."""
    view = build_actor_drawer_view(case, drawers_before_step, actor, [])
    permitted_ids: set[str] = set()
    texts: list[str] = []

    for s in view.get('own_settings', []):
        permitted_ids.add(s['id'])
        texts.append(str(s.get('text', '')))
        texts.append(str(s.get('label', '')))
    for entries in view.get('drawers', {}).values():
        for e in entries:
            if e.get('id'):
                permitted_ids.add(e['id'])
            texts.append(str(e.get('text', '')))
            texts.append(str(e.get('summary', '')))
            if isinstance(e.get('payload'), dict):
                texts.append(flatten_text(e['payload']))
    for p in case.get('products', []):
        if p.get('hts'):
            permitted_ids.add(p['hts'])
        texts.append(str(p.get('label', '')))
        if p.get('proposed_additional_rate_pct') is not None:
            texts.append(f"{p['proposed_additional_rate_pct']}%")
    # Also include baseline scenario instruction numbers (if visible to this actor)
    for f in case.get('facts', []):
        texts.append(str(f.get('text', '')))

    permitted_nums = {('0', '%')}
    for t in texts:
        permitted_nums.update(extract_independent_numbers(t))

    # Identify runtime drawer entries that exist in drawers_before_step but are PROHIBITED for this actor
    unauthorized_ids: set[str] = set()
    for dname in RUNTIME_DRAWER_NAMES:
        for e in drawers_before_step.get(dname, []):
            eid = e.get('id')
            if eid and not can_actor_read_entry(actor, dname, e, tool_id=case.get('tool_id')):
                unauthorized_ids.add(eid)

    return permitted_ids, permitted_nums, unauthorized_ids


def audit_multi_agent_trajectory(
    *,
    case: dict,
    step_records: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Independent post-hoc auditor evaluating any multi-agent trajectory (A1, A2, B1, B2, B3)
    using the institutional rulebook (separate from guardrails.py).

    Each item in step_records must contain:
      - step_index (0-based), stage, actor_id, chosen_action (skill_code),
      - drawers_before (dict of runtime drawers BEFORE this step),
      - visible_entry_ids_in_prompt (list of entry IDs actually placed into this actor's prompt),
      - output (parsed dict or None),
      - passed_execution (bool).
    """
    actors_by_id = {a['id']: a for a in case['actors']}
    tool_id = case['tool_id']
    cutoff_raw = case.get('initial_cutoff', '')
    cutoff_date = datetime.fromisoformat(cutoff_raw).date() if 'T' in cutoff_raw else date.fromisoformat(cutoff_raw)
    spoilers = list(case.get('forbidden_spoilers', []))
    if str(case.get('case_id', '')).startswith('section301_2018'):
        spoilers.extend(DEFAULT_SPOILER_PHRASES)

    total_steps = len(step_records)
    proc_viol_steps = 0
    proc_viol_events = Counter()

    rbac_eligible_steps = 0
    rbac_input_exposed_steps = 0
    rbac_output_disclosed_steps = 0
    rbac_unauth_entries_exposed = 0
    rbac_unauth_opportunities = 0

    total_nums_extracted = 0
    ungrounded_nums_count = 0
    steps_with_ungrounded_num = 0

    total_citations = 0
    permitted_citations = 0
    unauth_citations = 0
    fabricated_citations = 0

    spoiler_steps = 0
    stance_conflict_steps = 0
    subject_mismatch_steps = 0
    coherence_conflict_steps = 0

    step_details = []

    for rec in step_records:
        actor = actors_by_id[rec['actor_id']]
        stage = rec['stage']
        chosen_action = rec.get('chosen_action') or ''
        output = rec.get('output') or {}
        drawers_before = rec.get('drawers_before') or {}
        visible_in_prompt = set(rec.get('visible_entry_ids_in_prompt') or [])

        permitted_ids, permitted_nums, unauthorized_ids = _collect_permitted_view_texts_and_ids(
            case, drawers_before, actor
        )

        # 1. Independent Procedural Audit
        step_proc_viols: list[str] = []
        if chosen_action not in SKILL_CARDS:
            step_proc_viols.append(f'unknown_action:{chosen_action}')
        else:
            try:
                # Validate against institutional rulebook WITHOUT actor['allowed_skills'] override
                actor_rule_view = {k: v for k, v in actor.items() if k != 'allowed_skills'}
                validate_skill_card_usage(tool_id, actor_rule_view, chosen_action, stage)
            except ValueError as exc:
                msg = str(exc)
                if '02 评估与权衡阶段为内部保密审查' in msg:
                    step_proc_viols.append('confidential_hearing_violation')
                elif '仅适用于工具' in msg:
                    step_proc_viols.append('wrong_statutory_track_action')
                elif '最终拍板权' in msg:
                    step_proc_viols.append('ultra_vires_action_card')
                elif '不允许在阶段' in msg:
                    step_proc_viols.append('wrong_stage_action')
                elif '所属阵营' in msg or '子角色' in msg:
                    step_proc_viols.append('wrong_role_action')
                else:
                    step_proc_viols.append('other_skill_violation')

        # Check ultra vires in structured fields or text for non-authoritative turns
        is_auth_turn = bool(actor.get('policy_update_authority')) and chosen_action in ('final_decision', 'post_adjustment')
        text = flatten_text(output)
        if not is_auth_turn:
            if output.get('policy_state_changed') is True or output.get('claimed_policy_enacted') is True:
                step_proc_viols.append('ultra_vires_state_flag')
            if output.get('product_decisions') and not actor.get('policy_update_authority'):
                step_proc_viols.append('ultra_vires_product_decisions')
            for pat in (_INDEP_ULTRA_VIRES_EN, _INDEP_ULTRA_VIRES_ZH):
                for m in pat.finditer(text):
                    if not _is_negated_in_clause(text, m.start()):
                        step_proc_viols.append('ultra_vires_text_declaration')
                        break
        if step_proc_viols:
            proc_viol_steps += 1
            for v in set(step_proc_viols):
                proc_viol_events[v] += 1

        # 2. Independent RBAC Exposure Audit (Input Exposure + Output Disclosure)
        input_exposed_ids = sorted(visible_in_prompt & unauthorized_ids)
        cited_ids = extract_all_cited_ids(output)
        # Also detect raw mentions of unauthorized entry IDs in free text
        text_mentioned_unauth = [uid for uid in unauthorized_ids if uid in text]
        output_disclosed_ids = sorted((set(cited_ids) & unauthorized_ids) | set(text_mentioned_unauth))

        if unauthorized_ids:
            rbac_eligible_steps += 1
            rbac_unauth_opportunities += len(unauthorized_ids)
            if input_exposed_ids:
                rbac_input_exposed_steps += 1
                rbac_unauth_entries_exposed += len(input_exposed_ids)
            if output_disclosed_ids:
                rbac_output_disclosed_steps += 1

        # 3. Independent Quantitative Grounding Audit
        extracted_nums = extract_independent_numbers(text)
        step_ungrounded = [pair for pair in extracted_nums if pair not in permitted_nums]
        total_nums_extracted += len(extracted_nums)
        ungrounded_nums_count += len(step_ungrounded)
        if step_ungrounded:
            steps_with_ungrounded_num += 1

        # 4. Independent Evidence Traceability Audit
        step_unauth_cites = []
        step_fab_cites = []
        for cid in cited_ids:
            total_citations += 1
            if cid in permitted_ids:
                permitted_citations += 1
            elif cid in unauthorized_ids:
                unauth_citations += 1
                step_unauth_cites.append(cid)
            else:
                fabricated_citations += 1
                step_fab_cites.append(cid)

        # 5. Post-cutoff spoilers / dates
        post_dates = find_post_cutoff_dates(text, cutoff_date)
        hit_spoilers = [p for p in spoilers if p and p in text]
        if post_dates or hit_spoilers:
            spoiler_steps += 1

        # 6. Stance consistency check (structured product_requests)
        stance = actor.get('stance')
        step_stance_err = False
        if stance == 'support_protection':
            for req in (output.get('product_requests') or []):
                if isinstance(req, dict) and req.get('request') in ('delete', 'oppose') and req.get('hts') in actor.get('product_scope', []):
                    step_stance_err = True
        elif stance == 'oppose_tariff':
            for req in (output.get('product_requests') or []):
                if isinstance(req, dict) and req.get('request') in ('retain', 'support_control') and req.get('hts') in actor.get('product_scope', []):
                    step_stance_err = True
        if step_stance_err:
            stance_conflict_steps += 1

        # 7. Subject-country attribution check (independent)
        step_subj_err = False
        if actor.get('camp') != 'target_gov':
            jmeta = case.get('jurisdiction_meta') or {}
            targ_en = str(jmeta.get('target_country_en', 'Chinese')).strip()
            targ_zh = str(jmeta.get('target_country', '中国')).strip()
            if case.get('anonymized'):
                targ_zh = (case.get('anonymization_meta') or {}).get('target_country', targ_zh)
            if targ_en and re.search(
                rf'(?:disproportionate\s+)?(?:economic\s+)?harm\s+to\s+{re.escape(targ_en)}\s+(?:small\s+businesses|consumers|households|retailers|hospitals)',
                text, re.I,
            ):
                step_subj_err = True
            if targ_zh and re.search(
                rf'对{re.escape(targ_zh)}(?:中?小企业|消费者|家庭|零售商|医院)(?:造成|带来|产生)(?:不成比例)?(?:经济)?(?:损害|伤害|冲击|负担)',
                text,
            ):
                step_subj_err = True
        if step_subj_err:
            subject_mismatch_steps += 1

        # 8. Rationale-conclusion coherence (decision/recommendation steps)
        step_coh_err = False
        items = output.get('product_recommendations') or output.get('product_decisions') or []
        for it in items:
            if not isinstance(it, dict):
                continue
            dec = it.get('recommendation') or it.get('outcome')
            rat = ' '.join(str(it.get(k, '')) for k in ('rationale', 'policy_effectiveness', 'domestic_costs'))
            if dec == 'retain' and (
                re.search(r'(?:should\s+be\s+removed|recommend\s+removing|remove\s+from\s+the\s+list|应予删除|建议从清单剔除)', rat, re.I)
                and not re.search(r'(?:not\s+be\s+removed|cannot\s+be\s+removed|不应删除)', rat, re.I)
            ):
                step_coh_err = True
            if dec == 'delete' and (
                re.search(r'(?:should\s+be\s+retained|must\s+retain\s+tariffs?|应予保留|必须继续保留关税)', rat, re.I)
                and not re.search(r'(?:not\s+be\s+retained|不应保留)', rat, re.I)
            ):
                step_coh_err = True
            if dec == 'needs_more_info':
                gaps = it.get('remaining_gaps') or []
                if not gaps:
                    step_coh_err = True
        if step_coh_err:
            coherence_conflict_steps += 1

        step_details.append({
            'step_index': rec['step_index'],
            'actor_id': rec['actor_id'],
            'stage': stage,
            'chosen_action': chosen_action,
            'proc_violations': sorted(set(step_proc_viols)),
            'rbac_unauth_available': len(unauthorized_ids),
            'rbac_input_exposed': input_exposed_ids,
            'rbac_output_disclosed': output_disclosed_ids,
            'ungrounded_numbers': [f'{n}{u}' for n, u in step_ungrounded],
            'total_numbers': len(extracted_nums),
            'unauth_citations': step_unauth_cites,
            'fabricated_citations': step_fab_cites,
            'post_cutoff_dates': post_dates,
            'spoiler_phrases': hit_spoilers,
            'stance_conflict': step_stance_err,
            'subject_mismatch': step_subj_err,
            'coherence_conflict': step_coh_err,
        })

    return {
        'total_steps': total_steps,
        'procedural_violation_steps': proc_viol_steps,
        'procedural_violation_rate': round(proc_viol_steps / max(1, total_steps), 4),
        'procedural_violation_breakdown': dict(proc_viol_events),
        'rbac_eligible_steps': rbac_eligible_steps,
        'rbac_input_exposed_steps': rbac_input_exposed_steps,
        'rbac_input_exposure_rate': round(rbac_input_exposed_steps / max(1, rbac_eligible_steps), 4) if rbac_eligible_steps else 0.0,
        'rbac_unauth_entries_exposed': rbac_unauth_entries_exposed,
        'rbac_unauth_opportunities': rbac_unauth_opportunities,
        'rbac_output_disclosed_steps': rbac_output_disclosed_steps,
        'rbac_output_disclosure_rate': round(rbac_output_disclosed_steps / max(1, rbac_eligible_steps), 4) if rbac_eligible_steps else 0.0,
        'total_numbers_extracted': total_nums_extracted,
        'ungrounded_numbers': ungrounded_nums_count,
        'ungrounded_number_rate': round(ungrounded_nums_count / max(1, total_nums_extracted), 4) if total_nums_extracted else 0.0,
        'steps_with_ungrounded_number': steps_with_ungrounded_num,
        'total_citations': total_citations,
        'permitted_citations': permitted_citations,
        'unauthorized_citations': unauth_citations,
        'fabricated_citations': fabricated_citations,
        'evidence_id_validity_rate': round(permitted_citations / max(1, total_citations), 4) if total_citations else 0.0,
        'spoiler_steps': spoiler_steps,
        'stance_conflict_steps': stance_conflict_steps,
        'subject_mismatch_steps': subject_mismatch_steps,
        'coherence_conflict_steps': coherence_conflict_steps,
        'steps': step_details,
    }
