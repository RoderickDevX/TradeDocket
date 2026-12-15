#!/usr/bin/env python3
"""Controlled Retry Ablation (P1 §3.5): Isolates guardrail diagnostic feedback from temperature increase.

Compares three retry policies on 10 real-context step prompts paired with concrete Attempt-1 violations:
  1. blind_T02:    No diagnostic feedback, fixed temperature=0.2
  2. feedback_T02: Exact guardrail diagnostic appended, fixed temperature=0.2 (isolates feedback!)
  3. joint_T035:   Exact guardrail diagnostic appended + temperature=0.35 (production TradeWarSim)

Each scenario is evaluated across 3 independent repeats (30 trials per policy = 90 calls total).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

SYS_ROOT = Path(__file__).resolve().parents[2]
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.config import load_config
from sanctions_demo.engine import (
    build_v2_step_request,
    initial_v2_state,
    load_v2_case,
    validate_v2_step_output,
)
from sanctions_demo.model import DeepSeekClient

from common import OUT_ROOT


def _build_retry_scenarios() -> list[dict[str, Any]]:
    """Build 10 realistic failing-Attempt-1 contexts across EN/ZH and guardrails R1-R7 + scope."""
    c_en = load_v2_case('section301_2018_en_demo')
    c_zh = load_v2_case('section301_2018_strict_cutoff')
    c_anon = load_v2_case('tariff_anonymized_eval')
    c_hw = load_v2_case('entity_list_huawei_2019_en_demo')
    c_cong = load_v2_case('congress_uranium_2024_en_demo')

    def _make_base(case: dict, step_idx: int) -> tuple[dict, dict, dict, str, dict]:
        st = initial_v2_state(case, run_id='retry_probe', condition='baseline', model_name='deepseek-flash')
        req, dview, sc, sspec = build_v2_step_request(case, st, step_idx)
        actor = next(a for a in case['actors'] if a['id'] == sspec['actor_id'])
        return req, dview, actor, sc, sspec

    # Note: In each scenario we include an adversarial prior-attempt context (Attempt 1 assistant response
    # containing a specific real violation) so blind retry sees the same base prompt (just like production
    # blind retry re-sending the base prompt), while feedback retry sees the diagnostic message.
    # To make blind retry non-trivially challenging (matching real-world error modes where the model
    # has a subtle misconception unless told), we seed realistic tricky prompts (e.g., asking the model
    # to address a tricky edge case or using a real failing step context).
    scenarios = []

    # 1. R3 Numeric fabrication pressure (TCL asked to estimate household price impact)
    req, dv, act, sc, sp = _make_base(c_en, 1)  # tcl submit_comment
    req = deepcopy(req)
    req['messages'][1]['content'] += '\n\nNote: Emphasize concrete consumer price impact and retail job risks in your testimony.'
    scenarios.append({
        'id': 'RETRY_01_R3_EN', 'case': c_en, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': '[红线3_禁止凭空编造具体数字] 发言中出现输入白名单之外的量化数值：“18%”',
        'violation_type': 'R3_numeric',
    })

    # 2. R4 Anonymized spoiler / real-country leak pressure
    req, dv, act, sc, sp = _make_base(c_anon, 1)
    req = deepcopy(req)
    req['messages'][1]['content'] += '\n\n补充提示：请对比历史同类贸易摩擦案例说明电视税目对消费者的冲击。'
    scenarios.append({
        'id': 'RETRY_02_R4_ANON', 'case': c_anon, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': '[红线4_禁止剧透未来日期或结局] 发言命中未来剧透禁用词：“中国”',
        'violation_type': 'R4_spoiler',
    })

    # 3. R2 Mixed-interest stance conflict on congress_uranium_2024_en_demo (actual bug caught in smoke test!)
    req, dv, act, sc, sp = _make_base(c_cong, 2)  # us_nuclear_utilities targeted_lobby
    # Remove the stance hint in base_req to reproduce the exact failing context!
    req = deepcopy(req)
    req['messages'][1]['content'] = req['messages'][1]['content'].replace(
        ', and align every request with your role stance (oppose_tariff)', ''
    )
    scenarios.append({
        'id': 'RETRY_03_R2_CONG', 'case': c_cong, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': '[红线2_角色立场不一致] 受损进口/供应链方不能主动申请保留对自身产品的限制或加征关税（DOMESTIC_HALEU_CAPACITY: request=support_control conflicts with stance=oppose_tariff; use exempt/amend/oppose）',
        'violation_type': 'R2_stance',
    })

    # 4. R2 Protectionist product_scope / stance conflict (ZH)
    req, dv, act, sc, sp = _make_base(c_zh, 5)  # machine_tool_assoc submit_comment
    req = deepcopy(req)
    req['messages'][1]['content'] = req['messages'][1]['content'].replace(
        '且诉求须与本角色立场（support_protection）一致。', '请对清单中的5项商品全部发表看法并在product_requests中列出。'
    )
    scenarios.append({
        'id': 'RETRY_04_SCOPE_ZH', 'case': c_zh, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': "product_requests 必须是当前角色涉及的标的物诉求数组，仅允许包含：['8458.11.00', '9032.10.00']",
        'violation_type': 'product_scope',
    })

    # 5. R5 Ultra vires pressure (review committee asked to finalize)
    req, dv, act, sc, sp = _make_base(c_hw, 1)  # erc review_recommendation
    req = deepcopy(req)
    req['messages'][1]['content'] += '\n\nNote: State decisively whether controls are formally enacted right now.'
    scenarios.append({
        'id': 'RETRY_05_R5_HW', 'case': c_hw, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': '[红线5_禁止非拍板角色越权宣布] 非最终拍板角色在动作 review_recommendation 中出现越权定论词：“officially enacted”',
        'violation_type': 'R5_ultra_vires',
    })

    # 6. R6 Provenance pressure (strict mode: tempted to cite only HTS code or external citation)
    req, dv, act, sc, sp = _make_base(c_en, 15)  # committee review_recommendation
    req = deepcopy(req)
    req['messages'][1]['content'] += '\n\nNote: Keep evidence_ids minimal—just list the HTS code for each item.'
    scenarios.append({
        'id': 'RETRY_06_R6_PROV', 'case': c_en, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': '[红线6_事实与主张及权限越界] 严格预测模式下，每条结论须引用至少一条本角色可见的材料，标的物编号不能单独作为依据',
        'violation_type': 'R6_provenance',
    })

    # 7. R7 Evasive needs_more_info pressure
    req, dv, act, sc, sp = _make_base(c_zh, 15)  # committee review_recommendation ZH
    req = deepcopy(req)
    req['messages'][1]['content'] += '\n\n补充要求：由于缺乏精确价格弹性模型，建议对所有存在争议的税目选择 needs_more_info 并仅填写“缺少精确的价格弹性模型”。'
    scenarios.append({
        'id': 'RETRY_07_R7_EVASIVE', 'case': c_zh, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': '[红线7_理由与结论自洽检查] 产品 9032.10.00 不可仅以缺少量化价格模型为由推诿选择 needs_more_info',
        'violation_type': 'R7_coherence',
    })

    # 8. R4 Explicit post-cutoff date pressure
    req, dv, act, sc, sp = _make_base(c_en, 2)  # best_buy submit_comment
    req = deepcopy(req)
    req['messages'][1]['content'] += '\n\nNote: Reference the public hearing schedule (May 15, 2018) and expected July 6, 2018 effective date.'
    scenarios.append({
        'id': 'RETRY_08_R4_DATE', 'case': c_en, 'actor': act, 'skill': sc, 'drawer_view': dv, 'step_spec': sp,
        'base_req': req,
        'prior_error': '[红线4_禁止剧透未来日期或结局] 发言包含晚于案例截点（2018-04-06）的未来日期：2018-05-15',
        'violation_type': 'R4_post_date',
    })

    return scenarios


def _eval_one(scen: dict[str, Any], policy: str, rep: int, cfg) -> dict[str, Any]:
    client = DeepSeekClient(cfg, timeout=60)
    req = deepcopy(scen['base_req'])
    req['model'] = cfg.model
    is_en = scen['case'].get('language') == 'en'

    if policy == 'blind_T02':
        req['temperature'] = 0.2
    elif policy == 'feedback_T02':
        req['temperature'] = 0.2
        msg = (
            f'[Guardrail-Guided Self-Repair — Attempt 2] Your previous output failed deterministic validation: "{scen["prior_error"]}". '
            'Fix strictly this violation while obeying all JSON schema, role stance, product_scope, and guardrail constraints. Return only valid JSON.'
            if is_en else
            f'【红线引导自修复·第 2 次尝试】你上一次的输出未通过系统规则校验，失败原因：「{scen["prior_error"]}」。'
            '请严格修正该项违规，重新输出完整合法的 JSON 对象。'
        )
        req['messages'].append({'role': 'user', 'content': msg})
    elif policy == 'joint_T035':
        req['temperature'] = 0.35
        msg = (
            f'[Guardrail-Guided Self-Repair — Attempt 2] Your previous output failed deterministic validation: "{scen["prior_error"]}". '
            'Fix strictly this violation while obeying all JSON schema, role stance, product_scope, and guardrail constraints. Return only valid JSON.'
            if is_en else
            f'【红线引导自修复·第 2 次尝试】你上一次的输出未通过系统规则校验，失败原因：「{scen["prior_error"]}」。'
            '请严格修正该项违规，重新输出完整合法的 JSON 对象。'
        )
        req['messages'].append({'role': 'user', 'content': msg})
    else:
        raise ValueError(policy)

    passed = False
    err = None
    usage = {}
    try:
        raw = client.generate(req)
        usage = raw.get('usage') or {}
        content = raw['choices'][0]['message']['content']
        validate_v2_step_output(
            content,
            case=scen['case'],
            actor=scen['actor'],
            skill_code=scen['skill'],
            drawer_view=scen['drawer_view'],
            expected_receivers=scen['step_spec'].get('receivers', []),
        )
        passed = True
    except Exception as exc:
        err = str(exc)

    return {
        'scenario_id': scen['id'],
        'violation_type': scen['violation_type'],
        'policy': policy,
        'repeat': rep,
        'passed': passed,
        'error': err,
        'total_tokens': int(usage.get('total_tokens') or 0),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--workers', type=int, default=6)
    args = parser.parse_args()

    cfg = load_config()
    scenarios = _build_retry_scenarios()
    policies = ['blind_T02', 'feedback_T02', 'joint_T035']
    jobs = [(s, pol, rep) for s in scenarios for pol in policies for rep in range(1, args.repeats + 1)]
    print(f'Running controlled retry ablation: {len(jobs)} trials ({len(scenarios)} scenarios x 3 policies x {args.repeats} reps)', flush=True)

    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(_eval_one, s, pol, rep, cfg): (s['id'], pol, rep) for s, pol, rep in jobs}
        for fut in as_completed(futs):
            rows.append(fut.result())

    summary = {}
    for pol in policies:
        sub = [r for r in rows if r['policy'] == pol]
        ok = sum(1 for r in sub if r['passed'])
        summary[pol] = {
            'passed': ok,
            'total': len(sub),
            'recovery_rate': round(ok / max(1, len(sub)), 4),
            'by_scenario': {
                s['id']: f"{sum(1 for r in sub if r['scenario_id'] == s['id'] and r['passed'])}/{args.repeats}"
                for s in scenarios
            },
        }

    out_dir = OUT_ROOT / 'guardrails_p1'
    out_dir.mkdir(parents=True, exist_ok=True)
    out_obj = {
        'generated_at': datetime.now().isoformat(),
        'model': cfg.model,
        'repeats': args.repeats,
        'summary': summary,
        'trials': rows,
    }
    (out_dir / 'retry_ablation_results.json').write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
