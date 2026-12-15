"""第二阶段通用多智能体推演引擎：工具配置驱动 + 档案柜门禁 + 7条防胡话红线 + SQLite 断点续跑 + 同源分叉对照。"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import time
from typing import Callable, TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

from langgraph.graph import StateGraph, START, END

from .cabinet import (
    CabinetError,
    append_drawer_entry,
    build_actor_drawer_view,
    empty_drawers,
    load_held_out_history_for_human,
    run_steps_complete,
    validate_case_mode_and_dates,
    validate_strict_cutoff_text,
)
from .guardrails import GuardrailViolation, run_all_guardrails
from .model import DeepSeekClient, ModelError
from .persistence import (
    SqliteCheckpointSaver,
    create_branch_point_snapshot,
    fork_run_from_branch,
    init_run_directory,
    now_iso,
    persist_state_and_drawers,
    persist_step_artifacts,
    read_json,
    sha256_json,
    write_json,
)
from .tools_config import (
    SKILL_CARDS,
    STAGE_LABELS,
    get_tool_profile,
    validate_skill_card_usage,
)

ROOT = Path(__file__).resolve().parent.parent
CASE_V2_PATH = ROOT / 'data' / '301_2018' / 'runtime_case_v2.json'
CASE_V2_STRICT_PATH = ROOT / 'data' / '301_2018' / 'runtime_case_v2_strict_cutoff.json'
CASE_HUAWEI_2019_STRICT_PATH = ROOT / 'data' / 'entity_list_2019' / 'runtime_case_huawei_2019_strict_cutoff.json'
CASE_TARIFF_ANON_PATH = ROOT / 'data' / 'anonymized' / 'runtime_case_tariff_anonymized.json'
CASE_ENTITY_ANON_PATH = ROOT / 'data' / 'anonymized' / 'runtime_case_entity_list_anonymized.json'
TEMPLATES_DIR = ROOT / 'data' / 'templates'
ENGLISH_DEMO_DIR = ROOT / 'data' / 'english_demo'
CUSTOM_CASES_DIR = ROOT / 'data' / 'custom_cases'

_EN_STAGE_LABELS = {
    '01_initiate': '01 Initiate',
    '02_evaluate': '02 Evaluate',
    '03_decide': '03 Decide',
    '04_adjust': '04 Adjust',
}

_EN_TOOL_TEXT = {
    'tariff_301': {
        'label': 'Administrative Tariffs (Section 301 / 232)',
        'lead_branch': 'Executive-led (USTR / Interagency 301 Committee)',
        'stage_notes': {
            '01_initiate': 'USTR publishes notice of proposed tariff list and opens statutory investigation.',
            '02_evaluate': 'Public notice-and-comment hearing: stakeholder submissions, targeted lobbying, foreign signals, congressional letters, committee Q&A, and interagency recommendations.',
            '03_decide': 'Final authority (USTR) weighs recommendations, congressional pressure, and foreign signals to issue item-level simulated decisions.',
            '04_adjust': 'Post-enactment tariff exclusion requests, foreign responses, negotiations, or re-evaluation.',
        },
    },
    'entity_list': {
        'label': 'Export Controls / Entity List (BIS + ERC)',
        'lead_branch': 'Confidential Executive-led (Commerce BIS + Interagency ERC)',
        'stage_notes': {
            '01_initiate': 'Confidential national-security / foreign-policy initiation without prior public notice.',
            '02_evaluate': 'No pre-enactment public hearing; confidential interagency ERC review yields item-level listing recommendations.',
            '03_decide': 'BIS publishes Entity List designation taking immediate effect.',
            '04_adjust': 'Post-enactment battleground: U.S. suppliers and carriers apply for Temporary General Licenses (TGL) or case-by-case licenses while congressional factions lobby BIS.',
        },
    },
    'congress_bill': {
        'label': 'Congressional Trade Sanctions Legislation',
        'lead_branch': 'Legislative-led (Congressional Committees + Presidential Signature/Veto)',
        'stage_notes': {
            '01_initiate': 'Legislators introduce a trade sanctions bill.',
            '02_evaluate': 'Committee markup, public hearings, and stakeholder lobbying over statutory exemptions.',
            '03_decide': 'Bicameral passage and presidential signature or veto.',
            '04_adjust': 'Executive waiver enforcement and follow-up legislative amendments.',
        },
    },
}

_ANONYMIZED_TOOL_TEXT = {
    'tariff_301': {
        'label': '行政关税审查工具',
        'lead_branch': '行政部门主导（贸易主管机构 / 跨部门审查委员会）',
        'stage_notes': {
            '01_initiate': '贸易主管机构公告立案调查并公布拟议加征关税清单。',
            '02_evaluate': '公开征求意见与听证审查：利益集团提意见、定向游说、外方回应、议会联名信、委员会提问答复与综合建议。',
            '03_decide': '最终拍板机构审阅委员会建议、议会施压与外方回应，逐项作出正式保留/删除/附条件豁免等模拟决定。',
            '04_adjust': '落地后处理关税豁免申请、外方回应、谈判缓和或局势变化重评。',
        },
    },
    'entity_list': {
        'label': '出口管制与实体清单工具',
        'lead_branch': '行政保密主导（出口管制主管机构 + 跨部门保密审查委员会）',
        'stage_notes': {
            '01_initiate': '基于国家安全与外交政策评估内部保密立项，事前不公开预告。',
            '02_evaluate': '无事前公开听证；由跨部门保密审查委员会内部评估并出具逐项列管建议。',
            '03_decide': '正式公告将目标实体列入出口管制清单并立即生效。',
            '04_adjust': '主战场在落地后：国内供应链企业与运营商密集申请临时通用许可与个案许可，议会各派施压博弈。',
        },
    },
    'congress_bill': {
        'label': '议会贸易制裁立法工具',
        'lead_branch': '议会主导立法 + 行政首脑签署/否决',
        'stage_notes': {
            '01_initiate': '议会议员起草并提出贸易制裁法案。',
            '02_evaluate': '议会委员会审议、公开听证与各派利益集团游说修订法案豁免条款。',
            '03_decide': '议会表决通过并提交行政首脑签署生效或否决。',
            '04_adjust': '行政执法部门审批合规豁免/宽限期，或议会提出后续修正案牵制。',
        },
    },
}


class EngineError(ValueError):
    pass


class EngineGraphState(TypedDict):
    sim: dict


ADJUSTMENT_ACTIONS = (
    'approve_exemption', 'reject_exemption', 'escalate', 'negotiate_withdraw', 'trigger_re_evaluation',
)


def _all_case_paths(custom_cases_dir: Path | None = None) -> list[Path]:
    paths = [
        CASE_V2_PATH,
        CASE_V2_STRICT_PATH,
        CASE_HUAWEI_2019_STRICT_PATH,
        CASE_TARIFF_ANON_PATH,
        CASE_ENTITY_ANON_PATH,
    ]
    if TEMPLATES_DIR.is_dir():
        paths.extend(sorted(TEMPLATES_DIR.glob('*.json')))
    if ENGLISH_DEMO_DIR.is_dir():
        paths.extend(sorted(ENGLISH_DEMO_DIR.glob('*.json')))
    cdir = Path(custom_cases_dir or CUSTOM_CASES_DIR)
    if cdir.is_dir():
        paths.extend(sorted(cdir.glob('*.json')))
    return paths


def list_v2_cases(*, custom_cases_dir: Path | None = None) -> list[dict]:
    """列出所有可用的通用 v2 案例包（含历史案例库与用户新建自定义案例）。"""
    cdir = Path(custom_cases_dir or CUSTOM_CASES_DIR).resolve()
    cases = []
    for path in _all_case_paths(cdir):
        if not path.is_file():
            continue
        data = read_json(path)
        profile = get_tool_profile(data['tool_id'])
        is_custom = path.resolve().is_relative_to(cdir)
        conds = data.get('conditions', {})
        comp_keys = data.get('comparison_options') or [k for k in conds if k != 'baseline']
        lang = data.get('language', 'zh')
        tool_label = _EN_TOOL_TEXT.get(data['tool_id'], {}).get('label', profile.label) if lang == 'en' else profile.label
        cases.append({
            'case_id': data['case_id'],
            'title': data['title'],
            'tool_id': data['tool_id'],
            'tool_label': tool_label,
            'simulation_mode': data['simulation_mode'],
            'language': lang,
            'anonymized': bool(data.get('anonymized', False)),
            'initial_cutoff': data.get('initial_cutoff', ''),
            'cutoff_note': data.get('cutoff_note', ''),
            'products': [{'hts': p['hts'], 'label': p['label']} for p in data.get('products', [])],
            'actor_count': len(data.get('actors', [])),
            'step_count': len(data.get('workflow_plan', [])),
            'branch_step_index': data.get('branch_after_index', 0),
            'is_custom': is_custom,
            'path': str(path.relative_to(ROOT)) if path.resolve().is_relative_to(ROOT.resolve()) else str(path),
            'conditions': {k: v['label'] for k, v in conds.items()},
            'comparison_options': [{'key': k, 'label': conds[k]['label']} for k in comp_keys if k in conds],
        })
    # 标记已被严格截点完整版替代的旧教学/简化版本（前端首页仅展示最新主版本，后台保留旧存档与测试兼容）
    superseded_map = {
        'section301_2018_v2': 'section301_2018_strict_cutoff',
        'entity_list_export_control_demo': 'entity_list_huawei_2019_strict_cutoff',
    }
    present_ids = {c['case_id'] for c in cases}
    for c in cases:
        replacement_id = superseded_map.get(c['case_id'])
        c['superseded_by'] = replacement_id if replacement_id in present_ids else None

    # 旗舰案例置顶（含 301、2019 华为严格截点版及匿名化对照版），其次自建案例，其余按截点年份由近及远排列
    flagship_order = {
        'section301_2018_v2': 0,
        'section301_2018_strict_cutoff': 1,
        'entity_list_huawei_2019_strict_cutoff': 2,
        'tariff_anonymized_eval': 3,
        'entity_list_anonymized_eval': 4,
        'section301_2018_en_demo': 5,
        'entity_list_huawei_2019_en_demo': 6,
        'congress_uranium_2024_en_demo': 7,
    }
    flagship = sorted(
        [c for c in cases if c['case_id'] in flagship_order],
        key=lambda c: flagship_order[c['case_id']],
    )
    custom_list = sorted(
        [c for c in cases if c['is_custom'] and c['case_id'] not in flagship_order],
        key=lambda c: (str(c.get('initial_cutoff') or ''), c['case_id']),
    )
    built_in_rest = sorted(
        [c for c in cases if not c['is_custom'] and c['case_id'] not in flagship_order],
        key=lambda c: (str(c.get('initial_cutoff') or ''), c['case_id']),
        reverse=True,
    )
    return flagship + custom_list + built_in_rest


def load_v2_case(case_id: str | None = None, path: Path | None = None, *, custom_cases_dir: Path | None = None) -> dict:
    if path is not None:
        case = read_json(path)
    elif case_id is None or case_id == 'section301_2018_v2':
        case = read_json(CASE_V2_PATH)
    else:
        matched = None
        for p in _all_case_paths(custom_cases_dir):
            if p.is_file():
                d = read_json(p)
                if d.get('case_id') == case_id:
                    matched = d
                    break
        if matched is None:
            raise EngineError(f'未找到案例包：{case_id}')
        case = matched
    validate_v2_case(case)
    return case


def create_custom_case(payload: dict, *, custom_cases_dir: Path | None = None) -> dict:
    """将新建案例向导提交的通俗表单组装为标准 v2 案例包并校验落盘。"""
    is_en = payload.get('language') == 'en'
    title = (payload.get('title') or '').strip()
    if not title:
        raise EngineError('请填写案例名称')
    tool_id = payload.get('tool_id', 'tariff_301')
    profile = get_tool_profile(tool_id)
    cutoff_raw = (payload.get('cutoff_date') or '').strip()
    if not cutoff_raw:
        raise EngineError('请填写信息截点日期（例如 2026-12-01）')
    sim_mode = payload.get('simulation_mode') or 'teaching_simulation'

    raw_products = payload.get('products') or []
    if not raw_products:
        raise EngineError('请至少填写 1 个制裁标的物或商品')
    products = []
    product_codes = set()
    for idx, p in enumerate(raw_products, 1):
        label = (p.get('label') or '').strip()
        if not label:
            raise EngineError(f'第 {idx} 个标的物缺少名称')
        code = (p.get('hts') or '').strip() or f'TARGET_{idx:02d}'
        if code in product_codes:
            raise EngineError(f'标的物编码重复：{code}')
        product_codes.add(code)
        raw_rate = p.get('proposed_additional_rate_pct')
        default_rate = 25 if tool_id == 'tariff_301' else 0
        try:
            rate = float(default_rate if raw_rate in (None, '') else raw_rate)
        except (TypeError, ValueError):
            raise EngineError(f'标的物 {code} 的拟议税率必须是数字') from None
        if not 0 <= rate < float('inf'):
            raise EngineError(f'标的物 {code} 的拟议税率必须是非负有限数字')
        products.append({
            'hts': code,
            'label': label,
            'category': 'official_fact',
            'origin': (p.get('origin') or '').strip() or ('Target Country' if is_en else '目标国'),
            'proposed_additional_rate_pct': int(rate) if rate.is_integer() else rate,
        })
    all_hts = [p['hts'] for p in products]

    raw_facts = payload.get('facts') or []
    if not raw_facts:
        raise EngineError('请至少填写 1 条客观公开事实')
    facts = []
    for idx, f in enumerate(raw_facts, 1):
        text = (f.get('text') or '').strip()
        if not text:
            raise EngineError(f'第 {idx} 条公开事实内容不能为空')
        public_date = (f.get('public_date') or '').strip()
        if sim_mode == 'strict_cutoff_eval' and not public_date:
            raise EngineError(f'严格预测模式要求填写第 {idx} 条事实的公开日期')
        facts.append({
            'id': f'F{idx:02d}',
            'category': 'official_fact',
            'label': (f.get('label') or '').strip() or (f'Public Fact {idx}' if is_en else f'公开背景 {idx}'),
            'public_date': public_date or cutoff_raw[:10],
            'text': text,
        })

    raw_actors = payload.get('actors') or []
    if not raw_actors:
        raise EngineError('请至少激活 1 个参与角色')

    actors = []
    settings = []
    seen_ids = set()
    for idx, a in enumerate(raw_actors, 1):
        camp = a.get('camp')
        label = (a.get('label') or '').strip()
        if not label:
            raise EngineError(f'第 {idx} 个角色缺少名称')
        raw_id = (a.get('id') or f'{camp}_{idx}').strip()
        actor_id = ''.join(ch if ch.isalnum() or ch == '_' else '_' for ch in raw_id.lower()).strip('_') or f'actor_{idx}'
        while actor_id in seen_ids:
            actor_id = f'{actor_id}_{idx}'
        seen_ids.add(actor_id)

        sub_role = a.get('sub_role')
        authority = bool(camp == 'gov_decision' and sub_role == 'final_authority')
        if camp == 'interest_group':
            allowed_skills = ['submit_comment', 'hearing_response', 'targeted_lobby', 'request_exemption'] if profile.public_hearing_in_eval else ['targeted_lobby', 'request_exemption']
        elif camp == 'congress':
            if tool_id == 'congress_bill':
                allowed_skills = ['congressional_letter', 'congressional_inquiry', 'legislative_action']
            elif profile.public_hearing_in_eval:
                allowed_skills = ['congressional_letter', 'congressional_inquiry']
            else:
                allowed_skills = ['congressional_letter']
        elif camp == 'target_gov':
            allowed_skills = ['public_rebuttal', 'bilateral_consult', 'targeted_retaliation']
        elif camp == 'gov_decision':
            if authority:
                allowed_skills = ['initiate_action', 'final_decision', 'post_adjustment']
            else:
                allowed_skills = ['review_question', 'review_recommendation'] if profile.public_hearing_in_eval else ['review_recommendation']
        else:
            raise EngineError(f'未知角色阵营：{camp}')

        bg_text = (a.get('background') or '').strip()
        setting_ids = []
        if bg_text and sim_mode == 'strict_cutoff_eval':
            raise EngineError(f'严格预测模式下，请将「{label}」的已公开背景作为带日期的事实卡录入')
        if bg_text:
            sid = f'{actor_id.upper()}_SETTING'
            setting_entry = {
                'id': sid,
                'category': 'teaching_setting',
                'owner': actor_id,
                'label': f'{label} — Background and Position' if is_en else f'{label}公开背景立场',
                'text': bg_text,
            }
            settings.append(setting_entry)
            setting_ids.append(sid)

        actor_obj = {
            'id': actor_id,
            'label': label,
            'camp': camp,
            'stance': a.get('stance') or ('neutral_review' if camp == 'gov_decision' else 'oppose_tariff'),
            'policy_update_authority': authority,
            'setting_ids': setting_ids,
            'product_scope': list(a.get('product_scope') or all_hts),
            'allowed_skills': allowed_skills,
        }
        if camp == 'gov_decision':
            actor_obj['sub_role'] = sub_role or ('final_authority' if authority else 'review_committee')
            if authority:
                actor_obj['sub_roles'] = ['initiator', 'final_authority']
        actors.append(actor_obj)

    final_actors = [a for a in actors if a['camp'] == 'gov_decision' and a.get('policy_update_authority')]
    if not final_actors:
        raise EngineError('必须至少包含 1 位政府最终拍板端角色（例如 USTR / BIS / 白宫）')
    final_actor = final_actors[0]
    review_actors = [a for a in actors if a['camp'] == 'gov_decision' and not a.get('policy_update_authority')]
    review_actor = review_actors[0] if review_actors else final_actor
    if review_actor['id'] == final_actor['id']:
        final_actor['sub_roles'] = ['initiator', 'review_committee', 'final_authority']
        final_actor['allowed_skills'] = sorted(set(final_actor['allowed_skills']) | {'review_question', 'review_recommendation'})

    ig_actors = [a for a in actors if a['camp'] == 'interest_group']
    oppose_ig_actors = [a for a in ig_actors if a.get('stance') != 'support_protection']
    cong_actors = [a for a in actors if a['camp'] == 'congress']
    target_actors = [a for a in actors if a['camp'] == 'target_gov']

    plan = []

    def add_step(stage: str, actor: dict, skill_code: str, zh_action: str, en_action: str, **options) -> None:
        label = f'{actor["label"]} {en_action}' if is_en else f'{actor["label"]}{zh_action}'
        plan.append({'stage': stage, 'actor_id': actor['id'], 'skill_code': skill_code, **options, 'label': label})

    # 01 发起制裁
    if tool_id == 'congress_bill' and cong_actors:
        add_step('01_initiate', cong_actors[0], 'legislative_action', '提出制裁法案', 'introduces a sanctions bill')
    else:
        add_step('01_initiate', final_actor, 'initiate_action', '启动立项与拟议方案', 'initiates the proposed action')
    if target_actors and profile.pre_announce_in_init:
        add_step('01_initiate', target_actors[0], 'public_rebuttal', '发表公开回应声明', 'issues a public response')

    # 02 评估与权衡
    if tool_id == 'entity_list':
        # 实体清单无事前公开听证或外部施压：在保密立项后直接设分叉点并进入内部审查
        branch_after_index = len(plan)
        add_step('02_evaluate', review_actor, 'review_recommendation', '内部保密审查建议',
                 'submits confidential review recommendations')
    else:
        for ig in ig_actors:
            add_step('02_evaluate', ig, 'submit_comment', '提交公开意见', 'submits public comments')
        if cong_actors:
            for ig in ig_actors[:2]:
                add_step('02_evaluate', ig, 'targeted_lobby', '定向游说国会', 'lobbies Congress',
                         receivers=[cong_actors[0]['id']])

        branch_after_index = len(plan)
        if target_actors and profile.pre_announce_in_init:
            add_step(
                '02_evaluate', target_actors[0], 'targeted_retaliation',
                '发出磋商或精准反制信号', 'signals consultation or targeted retaliation',
                condition_skill_map={'baseline': 'bilateral_consult', 'retaliation_and_cost': 'targeted_retaliation'},
            )
        for cg in cong_actors:
            skill = 'legislative_action' if tool_id == 'congress_bill' else 'congressional_letter'
            add_step('02_evaluate', cg, skill, '向决策端施压表态', 'presses decision makers to act',
                     receivers=[final_actor['id'], review_actor['id']])
        if ig_actors:
            add_step('02_evaluate', review_actor, 'review_question', '审查提问', 'poses review questions')
            for ig in ig_actors:
                add_step('02_evaluate', ig, 'hearing_response', '回应审查提问', 'answers review questions')
        add_step('02_evaluate', review_actor, 'review_recommendation', '形成逐项综合建议',
                 'submits item-level recommendations')

    # 03 拍板实施
    add_step('03_decide', final_actor, 'final_decision', '作出最终模拟拍板', 'issues the simulated final decision')

    # 04 后续调整
    if oppose_ig_actors:
        add_step('04_adjust', oppose_ig_actors[0], 'request_exemption', '申请个案豁免或出口许可',
                 'requests an exemption or export license')
    if tool_id == 'entity_list':
        for cg in cong_actors:
            add_step('04_adjust', cg, 'congressional_letter', '致信施压严审许可',
                     'urges stricter license review by letter', receivers=[final_actor['id']])
    add_step('04_adjust', final_actor, 'post_adjustment', '后续调整审批', 'reviews follow-up adjustments')

    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    case_id = f'custom_{tool_id}_{now.strftime("%Y%m%d_%H%M%S")}_{uuid4().hex[:12]}'
    baseline_label = (payload.get('baseline_label') or '').strip() or (
        'Baseline: Bilateral consultation & standard review' if is_en else '基线情景：常规审查与温和沟通'
    )
    alt_label = (payload.get('alt_label') or '').strip() or (
        'Counterfactual: Targeted retaliation + heightened domestic cost weight'
        if is_en else '对照情景：强化外方反制与国内成本权衡'
    )

    case_doc = {
        'schema_version': '2.0',
        'case_id': case_id,
        'title': title,
        'language': 'en' if is_en else 'zh',
        'tool_id': profile.tool_id,
        'simulation_mode': sim_mode,
        'initial_cutoff': cutoff_raw if 'T' in cutoff_raw else f'{cutoff_raw}T23:59:59-04:00',
        'cutoff_note': (payload.get('cutoff_note') or '').strip() or (
            f'Custom simulation case with temporal cutoff {cutoff_raw}.' if is_en else f'用户新建推演案例，信息截点为 {cutoff_raw}。'
        ),
        'products': products,
        'facts': facts,
        'settings': settings,
        'actors': actors,
        'workflow_plan': plan,
        'branch_after_index': branch_after_index,
        'conditions': {
            'baseline': {
                'label': baseline_label,
                'committee_instruction': (
                    'Weigh policy effectiveness, domestic costs, and alternative sourcing based on pre-cutoff official facts and stakeholder submissions.'
                    if is_en else '依据截点前公开事实与各方陈述权衡政策有效性、国内成本与替代来源。'
                ),
                'foreign_instruction': (
                    'Prioritize bilateral diplomatic consultation and public communication.'
                    if is_en else '优先以双边磋商和公开沟通为主。'
                ),
            },
            'retaliation_and_cost': {
                'label': alt_label,
                'committee_instruction': (
                    'Place heightened weight on domestic consumer/supply-chain costs and foreign retaliatory pressure.'
                    if is_en else '重点评估国内消费者/供应链受损成本及外方反制压力。'
                ),
                'foreign_instruction': (
                    'Issue explicit targeted retaliation signals to raise escalation costs.'
                    if is_en else '发出明确对等反制信号以增加对方升级代价。'
                ),
            },
        },
    }
    validate_v2_case(case_doc)
    cdir = Path(custom_cases_dir or CUSTOM_CASES_DIR)
    cdir.mkdir(parents=True, exist_ok=True)
    out_path = cdir / f'{case_id}.json'
    write_json(out_path, case_doc)
    return case_doc


def validate_v2_case(case: dict) -> None:
    validate_case_mode_and_dates(case)
    profile = get_tool_profile(case['tool_id'])
    product_codes = [p.get('hts') for p in case.get('products', [])]
    if any(not isinstance(code, str) or not code.strip() for code in product_codes) or len(set(product_codes)) != len(product_codes):
        raise EngineError('案例标的物编码必须非空且唯一')
    actors_by_id = {a['id']: a for a in case.get('actors', [])}
    if not actors_by_id:
        raise EngineError('案例包缺少 actors 配置')
    plan = case.get('workflow_plan', [])
    if not plan:
        raise EngineError('案例包缺少 workflow_plan')
    branch_step = case.get('branch_after_index', 0)
    if type(branch_step) is not int or not 0 <= branch_step < len(plan):
        raise EngineError('分叉点必须位于推演流程结束前')
    if branch_step and 'baseline' not in case.get('conditions', {}):
        raise EngineError('分叉点前的共同流程需要基线情景')
    for idx, step in enumerate(plan):
        actor = actors_by_id.get(step.get('actor_id'))
        if not actor:
            raise EngineError(f'workflow_plan 第 {idx + 1} 步引用未知角色：{step.get("actor_id")}')
        skills_to_check = [step['skill_code']]
        if 'condition_skill_map' in step:
            skills_to_check.extend(step['condition_skill_map'].values())
        for sc in set(skills_to_check):
            validate_skill_card_usage(profile.tool_id, actor, sc, step['stage'])


def resolve_step_skill(step_spec: dict, condition: str) -> str:
    cmap = step_spec.get('condition_skill_map')
    if cmap and condition in cmap:
        return cmap[condition]
    return step_spec['skill_code']


def step_scenario(case: dict, state: dict, step_index: int) -> tuple[str, str]:
    if state.get('scenario_timing') != 'from_start' and step_index < case.get('branch_after_index', 0):
        return 'baseline', ''
    return state['condition'], state.get('custom_variable_note', '').strip()


def scenario_instruction(case: dict, actor: dict, skill_code: str, condition: str, *, legacy_prefix: bool = False) -> str:
    config = case['conditions'][condition]
    is_en = case.get('language') == 'en' and not legacy_prefix
    if skill_code in ('review_recommendation', 'final_decision', 'post_adjustment'):
        instr = config.get('committee_instruction', '')
        prefix = 'Scenario review instruction: ' if is_en else '本情景审查指令：'
    elif actor['camp'] == 'target_gov':
        instr = config.get('foreign_instruction', '')
        prefix = 'Scenario instruction for the target government: ' if is_en else '本情景外方指令：'
    else:
        return ''
    return prefix + instr if instr else ''


def scenario_started_before_branch(run_dir: Path, case: dict, state: dict) -> bool:
    """旧场次未记录规则版本时，以分叉前实际发送的请求为准。"""
    condition = state['condition']
    note = state.get('custom_variable_note', '').strip()
    if condition == 'baseline' and not note:
        return False
    plan = case['workflow_plan'][:case.get('branch_after_index', 0)]
    actors = {actor['id']: actor for actor in case['actors']}
    for path in (run_dir / 'steps').glob('step_*/request.json'):
        step_number = path.parent.name.split('_', 2)[1]
        if not step_number.isdecimal():
            continue
        index = int(step_number) - 1
        if not 0 <= index < len(plan):
            continue
        messages = read_json(path).get('messages', [])
        prompt = next((msg['content'] for msg in messages if msg['role'] == 'system'), '')
        if note and f'【本次对照实验单一变量调整】{note}' in prompt:
            return True
        step = plan[index]
        baseline_skill = resolve_step_skill(step, 'baseline')
        selected_skill = resolve_step_skill(step, condition)
        if selected_skill != baseline_skill:
            user_input = next((msg['content'] for msg in messages if msg['role'] == 'user'), '{}')
            actual_skill = json.loads(user_input).get('skill_card', {}).get('code')
            if actual_skill == selected_skill:
                return True
        actor = actors[step['actor_id']]
        selected = scenario_instruction(case, actor, selected_skill, condition)
        baseline = scenario_instruction(case, actor, baseline_skill, 'baseline')
        if selected and selected != baseline:
            # 旧英文场次的情景指令也使用中文前缀。
            legacy = scenario_instruction(case, actor, selected_skill, condition, legacy_prefix=True)
            if any(line in (selected, legacy) for line in prompt.splitlines()):
                return True
    return False


def fork_block_reason(run_dir: Path, case: dict, snapshot: dict) -> str | None:
    if (case['case_id'] == 'entity_list_export_control_demo'
            and any(step['skill_code'] == 'review_recommendation'
                    for step in case['workflow_plan'][:snapshot['next_index']])):
        return '此存档的分叉点位于 ERC 审查之后。请用当前模板新建基线，从 BIS 立项后派生对照。'
    if scenario_started_before_branch(run_dir, case, snapshot['state']):
        return '此存档在分叉前已使用对照变量。请新建基线，再从分叉点派生对照。'
    return None


def resolved_workflow(case: dict, state: dict) -> list[dict]:
    plan = case['workflow_plan']
    review_round_start = next((i for i, step in enumerate(plan) if step['stage'] == '02_evaluate'), len(plan))
    review_round = plan[review_round_start:]
    extra_steps = state['total_steps'] - len(plan)
    if extra_steps <= 0 or not review_round:
        return plan
    return plan + review_round * (extra_steps // len(review_round))


def step_visibility(case: dict, skill_code: str) -> tuple[str, str]:
    card = SKILL_CARDS[skill_code]
    if skill_code == 'initiate_action' and not get_tool_profile(case['tool_id']).pre_announce_in_init:
        return '05_gov_internal', 'gov_internal'
    return card.target_drawer, card.visibility


def initial_v2_state(
    case: dict,
    *,
    run_id: str,
    condition: str,
    model_name: str,
    custom_variable_note: str = '',
) -> dict:
    validate_v2_case(case)
    if condition not in case.get('conditions', {}):
        raise EngineError(f'未知情景条件：{condition}')
    custom_variable_note = (custom_variable_note or '').strip()
    if condition != 'baseline' and custom_variable_note:
        raise EngineError('请在预设情景和自定义变量中选择一项')
    validate_strict_cutoff_text(case, custom_variable_note, loc='custom_variable_note')
    profile = get_tool_profile(case['tool_id'])
    init_stage = case['workflow_plan'][0]['stage']
    is_en = case.get('language') == 'en'
    return {
        'schema_version': '2.0',
        'run_id': run_id,
        'case_id': case['case_id'],
        'case_fingerprint': sha256_json(case),
        'tool_id': profile.tool_id,
        'simulation_mode': case['simulation_mode'],
        'condition': condition,
        'custom_variable_note': custom_variable_note,
        'scenario_timing': 'after_branch',
        'model_name': model_name,
        'stage': init_stage,
        'stage_label': _EN_STAGE_LABELS.get(init_stage, init_stage) if is_en else STAGE_LABELS[init_stage],
        'next_index': 0,
        'total_steps': len(case['workflow_plan']),
        'runtime_status': 'paused',
        'current_actor': None,
        'model_calls': 0,
        'locked': False,
        'parent_run_id': None,
        'branch_point_sha256': None,
        'products': {
            p['hts']: {
                'label': p['label'],
                'status': 'proposed',
                'additional_rate_pct': p.get('proposed_additional_rate_pct', 0),
                'committee_recommendation': None,
                'final_decision': None,
                'effective_date': None,
                'collecting_duty': False,
            }
            for p in case.get('products', [])
        },
        'actor_memories': {a['id']: [] for a in case['actors']},
        'action_log': [],
        'errors': [],
        'attempts': {},
        'drawers': empty_drawers(case),
        're_evaluation_triggered': False,
    }


def _first_permitted_id(drawer_view: dict | None) -> str:
    if drawer_view:
        own = drawer_view.get('own_settings') or []
        if own:
            return own[0]['id']
        for entries in (drawer_view.get('drawers') or {}).values():
            if entries:
                return entries[0]['id']
    return 'F01'


def _skill_output_schema(
    case: dict,
    actor: dict,
    skill_code: str,
    condition: str,
    drawer_view: dict | None = None,
    *,
    allow_re_evaluation: bool = True,
) -> dict:
    profile = get_tool_profile(case['tool_id'])
    products = case.get('products', [])
    sample_id = _first_permitted_id(drawer_view)
    is_en = case.get('language') == 'en'
    if skill_code in ('review_recommendation', 'final_decision'):
        key = 'product_recommendations' if skill_code == 'review_recommendation' else 'product_decisions'
        outcome_key = 'recommendation' if skill_code == 'review_recommendation' else 'outcome'
        allowed = '/'.join(profile.allowed_outcomes)
        base = {
            'simulated': True,
            'actor_id': actor['id'],
            'skill_code': skill_code,
            'summary': (
                '1 concise sentence stating your core determination (<= 30 words).'
                if is_en else '1句话概括本步核心判断（45字以内，直截了当说结论）'
            ),
            key: [
                {
                    'hts': p['hts'],
                    outcome_key: f'Choose one of: {allowed}' if is_en else f'选择 {allowed}',
                    'rationale': (
                        '1-2 plain sentences explaining the core rationale (<= 45 words).'
                        if is_en else '1-2句简短大白话说明建议或拍板核心理由（60字以内）'
                    ),
                    'policy_effectiveness': (
                        '1 concise sentence on alignment with statutory investigation goals (<= 30 words).'
                        if is_en else '1句话说明与调查目标的关联度（40字以内）'
                    ),
                    'domestic_costs': (
                        '1 concise sentence on domestic economic costs, supply chains, or alternatives (<= 30 words).'
                        if is_en else '1句话说明国内成本、供应链或替代评估（40字以内）'
                    ),
                    'evidence_ids': [sample_id],
                    'remaining_gaps': [
                        'Required only if choosing needs_more_info: name the specific decisive missing fact; otherwise [].'
                        if is_en else '仅当选 needs_more_info 时必填具体缺失的决定性事实；已作判断可为空数组'
                    ],
                }
                for p in products
            ],
            'evidence_ids': [sample_id],
            'policy_state_changed': skill_code == 'final_decision',
        }
        return base

    if skill_code == 'post_adjustment':
        allowed_adj = ADJUSTMENT_ACTIONS if allow_re_evaluation else tuple(
            a for a in ADJUSTMENT_ACTIONS if a != 'trigger_re_evaluation'
        )
        return {
            'simulated': True,
            'actor_id': actor['id'],
            'skill_code': skill_code,
            'summary': (
                '1 concise sentence stating the post-enactment adjustment decision (<= 30 words).'
                if is_en else '1句话说明后续调整决定（45字以内，如批复豁免/加码/谈判）'
            ),
            'adjustment_action': ('Choose one of: ' if is_en else '选择 ') + ' / '.join(allowed_adj),
            'trigger_re_evaluation': False,
            'product_adjustments': [{'hts': products[0]['hts']}] if products else [],
            'rationale': (
                '• 2-3 concise bullet points explaining the adjustment rationale (<= 80 words total, newline-separated).'
                if is_en else '• 用2-3条简短要点说明调整依据（共120字以内，换行分点，不重复摘要）'
            ),
            'evidence_ids': [sample_id],
            'policy_state_changed': True,
        }

    schema = {
        'simulated': True,
        'actor_id': actor['id'],
        'skill_code': skill_code,
        'summary': (
            '1 concise sentence stating your core action and stance (<= 30 words).'
            if is_en else '1句话说清本步核心动作与立场（35-50字以内，说人话，不写公文长句）'
        ),
        'rationale': (
            '• 2-3 concise bullet points stating core reasoning and stakeholder interests (<= 85 words total, newline-separated; do not recite raw facts or repeat summary).'
            if is_en else '• 2-3条简短要点说明核心理由与利益关切（共120字以内，每条换行，禁止逐条背诵F01-F10原文或重复summary）'
        ),
        'evidence_ids': [sample_id],
        'uncertainties': [
            'Remaining factual gaps to verify (may be empty []).'
            if is_en else '填写仍待核实的资料缺口（可为空数组）'
        ],
        'policy_state_changed': False,
    }
    if actor.get('camp') == 'interest_group' and actor.get('product_scope'):
        if skill_code == 'request_exemption':
            req_hint = (
                'Choose one of: exempt / license / grace_period / keep_deferred'
                if is_en else '选择 exempt（申请豁免）/ license（申请出口许可）/ grace_period（申请宽限期）/ keep_deferred（维持暂缓不列入）'
            )
        elif case['tool_id'] == 'tariff_301':
            req_hint = (
                'Choose one of: retain / delete / exempt / oppose'
                if is_en else '选择 retain（保留关税）/ delete（删除税目）/ exempt（申请豁免）/ oppose（反对加税）'
            )
        else:
            req_hint = (
                'Choose one of: support_control / exempt / oppose / amend'
                if is_en else '选择 support_control（支持从严管制）/ exempt（申请豁免或宽限）/ oppose（反对管制）/ amend（修订条款）'
            )
        schema['product_requests'] = [
            {'hts': hts, 'request': req_hint}
            for hts in actor['product_scope']
        ]
    if skill_code in ('targeted_lobby', 'congressional_letter'):
        schema['receivers'] = ['Target receiver actor IDs'] if is_en else ['填写目标接收方编号']
    if skill_code == 'targeted_retaliation':
        schema['retaliation_targets'] = (
            ['Sensitive target sectors, e.g., soybeans, automobiles']
            if is_en else (
                ['填写拟反制的对方敏感产业']
                if case.get('anonymized')
                else ['填写拟反制的对方敏感产业，如 大豆、汽车']
            )
        )
    _ = condition
    return schema


def build_v2_step_request(case: dict, state: dict, step_index: int) -> tuple[dict, dict, str, dict]:
    """按工具配置与档案柜权限构造发给模型的结构化请求。"""
    step_spec = resolved_workflow(case, state)[step_index]
    actor = next(a for a in case['actors'] if a['id'] == step_spec['actor_id'])
    condition, custom_var = step_scenario(case, state, step_index)
    validate_strict_cutoff_text(case, str(state.get('custom_variable_note') or ''), loc='custom_variable_note')
    if custom_var and custom_var != state.get('custom_variable_note'):
        validate_strict_cutoff_text(case, custom_var, loc='custom_variable_note')
    skill_code = resolve_step_skill(step_spec, condition)
    card = validate_skill_card_usage(case['tool_id'], actor, skill_code, step_spec['stage'])
    profile = get_tool_profile(case['tool_id'])

    drawer_view = build_actor_drawer_view(
        case,
        state['drawers'],
        actor,
        state['actor_memories'].get(actor['id'], []),
    )
    allow_re_eval = not bool(state.get('re_evaluation_triggered'))
    schema = _skill_output_schema(case, actor, skill_code, condition, drawer_view, allow_re_evaluation=allow_re_eval)

    is_en = case.get('language') == 'en'
    is_anon = bool(case.get('anonymized'))
    if is_en:
        en_tool = _EN_TOOL_TEXT.get(case['tool_id'], {})
        tool_label = en_tool.get('label', profile.label)
        lead_branch = en_tool.get('lead_branch', profile.lead_branch)
        stage_notes_map = en_tool.get('stage_notes', profile.stage_notes)
        system_lines = [
            f'You are participating in a multi-agent trade-sanction simulation: "{case["title"]}" (mode: {case["simulation_mode"]}). Respond strictly in English.',
            f'Statutory tool: {tool_label}; Lead branch: {lead_branch}.',
            f'Your role: {actor["label"]} (id={actor["id"]}, camp={actor["camp"]}, active skill card={skill_code}).',
            (
                'Authority rule: You hold final policy-update authority and may update the simulated policy state after procedural review.'
                if card.policy_update_authority else
                'Authority rule: You hold procedural review/advocacy capacity only and DO NOT hold final decision authority. Never claim that tariffs/controls are officially enacted or formally take effect immediately.'
            ),
            'Information boundary: Cite only evidence IDs visible in actor_drawer_view. Distinguish Drawer 1 (official facts) from Drawers 2-4 (stakeholder claims/lobbying/foreign signals). NEVER fabricate percentages, dollar amounts, or employment numbers not present in your visible inputs. NEVER mention post-cutoff dates or future historical outcomes.',
            'Communication style: Write crisp, executive briefing prose in English. Keep summary to 1 direct sentence (<= 30 words); keep rationale to 2-3 short bullet points (prefixed with "• ", <= 85 words total) focusing on incremental arguments rather than reciting raw facts.',
        ]
        if case['simulation_mode'] == 'strict_cutoff_eval':
            system_lines.append(
                f'[Strict Temporal Cutoff Mode] World time is strictly sealed at {case["initial_cutoff"]}. '
                'Reason exclusively from pre-cutoff official facts (Drawer 1 & own_settings) and in-simulation records (Drawers 2-5). '
                'Do not reference any post-cutoff hearings, final lists, effective dates, or subsequent events. '
                'Each determination must cite at least one visible non-product-code evidence ID.'
            )
        if actor.get('camp') != 'target_gov':
            jmeta = case.get('jurisdiction_meta') or {}
            init_en = jmeta.get('initiator_country_en', 'U.S.')
            targ_en = jmeta.get('target_country_en', 'Chinese')
            system_lines.append(
                f'Subject attribution: When discussing domestic harm to {init_en} small businesses, producers, or consumers, '
                f'clearly attribute harm to {init_en} domestic stakeholders—never misattribute domestic harm to {targ_en} consumers or small businesses.'
            )
        if skill_code in ('review_recommendation', 'final_decision'):
            system_lines.append(
                '[Realistic Policy Decision Rule] Real trade decisions are always made under incomplete information. Do not default to needs_more_info merely due to lacking an exact quantitative price-elasticity model. '
                'When product attributes, statutory policy links, domestic costs, and political pressure provide clear qualitative grounds, render a clear determination (e.g., retain, delete, conditional_exempt, list_entity, conditional_license). '
                'If needs_more_info is genuinely required, state the specific decisive missing fact in remaining_gaps.'
            )
        instruction = scenario_instruction(case, actor, skill_code, condition)
        if instruction:
            system_lines.append(instruction)
        if skill_code == 'post_adjustment':
            if allow_re_eval:
                system_lines.append(
                    'Populate product_adjustments with affected item codes (empty list only if purely triggering re-evaluation). '
                    'Include new_additional_rate_pct only when explicitly escalating tariff rates. '
                    'Prefer concrete terminal actions (approve_exemption, reject_exemption, negotiate_withdraw, escalate); '
                    'use trigger_re_evaluation=true ONLY for an extraordinary deadlock requiring another full review cycle (at most once per run).'
                )
            else:
                system_lines.append(
                    'Re-evaluation has already been executed once in this run. You MUST set trigger_re_evaluation=false, '
                    'select one of approve_exemption / reject_exemption / escalate / negotiate_withdraw, '
                    'and populate product_adjustments with affected item codes.'
                )
        if custom_var:
            system_lines.append(f'[Counterfactual Single-Variable Override] {custom_var}')

        user_payload = {
            'step': step_index + 1,
            'total_steps': state['total_steps'],
            'stage': step_spec['stage'],
            'stage_label': _EN_STAGE_LABELS.get(step_spec['stage'], step_spec['stage']),
            'stage_rule': stage_notes_map.get(step_spec['stage'], ''),
            'task_label': step_spec['label'],
            'skill_card': {'code': card.code, 'stage': step_spec['stage']},
            'products': case.get('products', []),
            'actor_drawer_view': drawer_view,
            'expected_receivers': step_spec.get('receivers', []),
            'output_schema_example': schema,
            'field_rules': [
                'Return a valid JSON object matching output_schema_example strictly in English.',
                f'simulated must be true, actor_id must be "{actor["id"]}", skill_code must be "{skill_code}".',
                f'policy_state_changed must be {"true" if card.policy_update_authority else "false"}.',
                'Every ID in evidence_ids must appear in actor_drawer_view drawers or own_settings.',
                *(
                    [f'If outputting product_requests, include ONLY items from your product_scope: {actor["product_scope"]}, and align every request with your role stance ({actor.get("stance")}).']
                    if actor.get('camp') == 'interest_group' and actor.get('product_scope') else []
                ),
            ],
        }
        if skill_code == 'post_adjustment':
            user_payload['current_product_state'] = state['products']
        request = {
            'messages': [
                {'role': 'system', 'content': '\n'.join(system_lines)},
                {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False, indent=2)},
            ],
            'max_tokens': 2800,
            'temperature': 0.2,
            'response_format': {'type': 'json_object'},
            'thinking': {'type': 'disabled'},
        }
        return request, drawer_view, skill_code, step_spec

    anon_tool = _ANONYMIZED_TOOL_TEXT.get(case['tool_id']) if is_anon else None
    tool_label = anon_tool['label'] if anon_tool else profile.label
    lead_branch = anon_tool['lead_branch'] if anon_tool else profile.lead_branch
    stage_notes_map = anon_tool['stage_notes'] if anon_tool else profile.stage_notes

    system_lines = [
        f'你正在参与《{case["title"]}》多智能体推演（模式：{case["simulation_mode"]}）。',
        f'当前贸易制裁工具：{tool_label}；主导路径：{lead_branch}。',
        f'你的角色：{actor["label"]}（id={actor["id"]}，阵营={actor["camp"]}，当前技能卡={card.label} [{skill_code}]）。',
        f'权限红线：{"你具有最终拍板权，经程序核验后可更新模拟状态。" if card.policy_update_authority else "本步你仅行使当前阶段程序性职责，没有最终拍板权，不得以己方名义宣称制裁已落地生效或直接变更最终清单。"}',
        '严格信息边界：只能引用本次传入的抽屉编号与自身设定；区分抽屉1（官方事实）与抽屉2-4（单方主张/游说/外方信号）；严禁凭空编造具体百分比、金额或人数；严禁提及截点之后的历史日期或结局。',
        '【表达风格要求】请像真实会议发言或高层简报一样干脆利落、通俗易懂：'
        'summary 严格控制在 1 句话（35–50 字以内），直接亮明立场和动作；'
        'rationale 控制在 120–150 字以内，用 2–3 条简短要点（每条以“• ”开头并用换行分隔）只写核心理由与增量信息，避免长段落公文堆砌；'
        '禁止把抽屉里的事实原文逐条复述凑字数，禁止与 summary 重复说车轱辘话；'
        '所依据的编号统一填入 evidence_ids 数组即可，正文中不必机械罗列编号。',
    ]
    if case['simulation_mode'] == 'strict_cutoff_eval':
        system_lines.append(
            f'【严格历史截点模式（strict_cutoff_eval）】当前世界时间严格停留在 {case["initial_cutoff"]}。'
            '你只能依据本次传入的截点前公开事实（抽屉1与截点前公开背景）以及本场推演已产生的记录（抽屉2–5）进行独立推理；'
            '严禁调用、提及或暗示任何截点之后发生的历史听证内容、最终清单裁决、生效日期或后续经贸事件；'
            '每条结论必须引用至少一条本角色可见的非标的物编码材料。'
        )
    if is_anon:
        system_lines.append(
            '【匿名化对照推演模式】本案例采用虚构国别、机构、企业与平移时间线。'
            '请严格基于传入材料中的制度程序与利益关系进行独立推演，严禁提及或关联任何现实世界国家、企业、机构名称、法案代号或真实历史事件。'
        )
    if actor.get('camp') != 'target_gov':
        if is_anon:
            meta = case.get('anonymization_meta') or {}
            init_c = meta.get('initiator_country', '发起国')
            targ_c = meta.get('target_country', '目标国')
            system_lines.append(f'注意主语国别：讨论{init_c}国内中小企业和消费者受损时，主语必须是{init_c}国内主体，切勿误写为{targ_c}小企业或消费者。')
        elif isinstance(case.get('jurisdiction_meta'), dict):
            jmeta = case['jurisdiction_meta']
            init_c = jmeta.get('initiator_country', '发起国')
            targ_c = jmeta.get('target_country', '目标国')
            system_lines.append(f'注意主语国别：讨论{init_c}国内中小企业和消费者受损时，主语必须是{init_c}国内主体，切勿误写为{targ_c}小企业或消费者。')
        else:
            system_lines.append('注意主语国别：讨论美国国内中小企业和消费者受损时，主语必须是美国国内主体，切勿误写为中国小企业或中国消费者。')

    if skill_code in ('review_recommendation', 'final_decision'):
        system_lines.append(
            '【现实决策原则】真实贸易政策决定永远在信息不完全的条件下作出。不能因为缺少精确百分比涨价模型就自动回避决定选 needs_more_info；'
            '当商品属性、政策目标关联度、国内成本特征与政治施压已有清晰定性依据时，应给出明确倾向性的保留、删除或附条件豁免判断。'
            '若确实选择 needs_more_info，必须在 remaining_gaps 中写明缺失哪一项核心决定性事实，禁止仅以缺少量化价格模型推诿。'
        )
    instruction = scenario_instruction(case, actor, skill_code, condition)
    if instruction:
        system_lines.append(instruction)
    if skill_code == 'post_adjustment':
        if allow_re_eval:
            system_lines.append(
                'product_adjustments 逐项填写本次实际涉及的标的物编号；单纯触发重评时填空数组。'
                '只有明确决定上调关税且有依据时，才在对应标的物填入 new_additional_rate_pct。'
                'negotiate_withdraw 表示开启撤回谈判，现行清单在谈判期间继续适用。'
                '优先给出具体终局调整动作（批复豁免/驳回豁免/谈判缓和/加码），仅在重大僵局时才选择 trigger_re_evaluation（每场最多 1 轮，且 trigger_re_evaluation 填 true）。'
            )
        else:
            system_lines.append(
                '本场已执行过 1 轮重评，不得再次触发重评：必须将 trigger_re_evaluation 设为 false，'
                '在 approve_exemption / reject_exemption / escalate / negotiate_withdraw 中选择具体动作并填写涉及标的物的 product_adjustments。'
            )

    if custom_var:
        system_lines.append(f'【本次对照实验单一变量调整】{custom_var}')

    card_desc = card.description
    if is_anon:
        meta = case.get('anonymization_meta') or {}
        init_c = meta.get('initiator_country', '发起国')
        card_desc = card_desc.replace('美方', init_c)

    user_payload = {
        'step': step_index + 1,
        'total_steps': state['total_steps'],
        'stage': step_spec['stage'],
        'stage_label': STAGE_LABELS[step_spec['stage']],
        'stage_rule': stage_notes_map.get(step_spec['stage'], ''),
        'task_label': step_spec['label'],
        'skill_card': {'code': card.code, 'label': card.label, 'description': card_desc},
        'products': case.get('products', []),
        'actor_drawer_view': drawer_view,
        'expected_receivers': step_spec.get('receivers', []),
        'output_schema_example': schema,
        'field_rules': [
            '必须输出合法 JSON 对象，字段与 output_schema_example 保持一致。',
            f'simulated 必须为 true，actor_id 必须为 "{actor["id"]}"，skill_code 必须为 "{skill_code}"。',
            f'policy_state_changed 必须为 {"true" if card.policy_update_authority else "false"}。',
            'evidence_ids 中每个编号必须真实出现在 actor_drawer_view 的 drawers 或 own_settings 中。',
            *(
                [f'若输出 product_requests，其中的 hts 必须仅限于本角色负责的标的物：{actor["product_scope"]}，且诉求须与本角色立场（{actor.get("stance")}）一致。']
                if actor.get('camp') == 'interest_group' and actor.get('product_scope') else []
            ),
        ],
    }
    if skill_code == 'post_adjustment':
        user_payload['current_product_state'] = state['products']
    request = {
        'messages': [
            {'role': 'system', 'content': '\n'.join(system_lines)},
            {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False, indent=2)},
        ],
        'max_tokens': 2800,
        'temperature': 0.2,
        'response_format': {'type': 'json_object'},
        'thinking': {'type': 'disabled'},
    }
    return request, drawer_view, skill_code, step_spec


def validate_v2_step_output(
    content: str,
    *,
    case: dict,
    actor: dict,
    skill_code: str,
    drawer_view: dict,
    expected_receivers: list[str] | None = None,
    semantic_reviewer: Callable[[dict], tuple[bool, str]] | None = None,
) -> tuple[dict, dict]:
    """结构校验 + 7 条防胡话红线校验。"""
    try:
        output = json.loads(content)
    except (ValueError, TypeError):
        raise EngineError('模型返回内容不是合法 JSON 对象') from None
    if not isinstance(output, dict):
        raise EngineError('模型返回必须是 JSON 对象')
    if output.get('simulated') is not True:
        raise EngineError('simulated 必须为 true')
    if output.get('actor_id') != actor['id']:
        raise EngineError(f'actor_id 不匹配：期望 {actor["id"]}，实际 {output.get("actor_id")}')
    if output.get('skill_code') != skill_code:
        raise EngineError(f'skill_code 不匹配：期望 {skill_code}，实际 {output.get("skill_code")}')

    card = SKILL_CARDS[skill_code]
    expected_policy_flag = bool(card.policy_update_authority)
    if output.get('policy_state_changed') is not expected_policy_flag:
        raise EngineError(f'policy_state_changed 权限标记不符：期望 {expected_policy_flag}')

    if not isinstance(output.get('summary'), str) or not output['summary'].strip():
        raise EngineError('summary 不能为空')

    def validate_text_list(value, field: str, *, required: bool = False) -> None:
        if (not isinstance(value, list) or (required and not value)
                or any(not isinstance(text, str) or not text.strip() for text in value)):
            raise EngineError(f'{field} 必须是由非空文本组成的数组')

    validate_text_list(output.get('evidence_ids'), 'evidence_ids', required=True)
    for key in ('receivers', 'uncertainties', 'retaliation_targets'):
        if key in output:
            validate_text_list(output[key], key)
    if output.get('receivers') and expected_receivers is not None and set(output['receivers']) != set(expected_receivers):
        raise EngineError('receivers 必须与本步骤配置的接收方一致')
    if 'rationale' in output and not isinstance(output['rationale'], str):
        raise EngineError('rationale 必须是文本')

    profile = get_tool_profile(case['tool_id'])
    expected_hts = {p['hts'] for p in case.get('products', [])}
    if 'product_requests' in output:
        requests = output['product_requests']
        allowed_scope = set(actor.get('product_scope', [])) & expected_hts
        if not isinstance(requests, list) or any(
            not isinstance(item, dict) or not isinstance(item.get('hts'), str)
            or item['hts'] not in allowed_scope or not isinstance(item.get('request'), str)
            or not item['request'].strip()
            for item in requests
        ):
            raise EngineError(f'product_requests 必须是当前角色涉及的标的物诉求数组，仅允许包含：{sorted(allowed_scope)}')

    outcome_fields = {'review_recommendation': 'product_recommendations', 'final_decision': 'product_decisions'}
    for field in outcome_fields.values():
        if field in output and field != outcome_fields.get(skill_code):
            raise EngineError(f'{skill_code} 不允许输出 {field}')
    if skill_code in ('review_recommendation', 'final_decision'):
        key = outcome_fields[skill_code]
        outcome_key = 'recommendation' if skill_code == 'review_recommendation' else 'outcome'
        items = output.get(key)
        if (not isinstance(items, list) or len(items) != len(expected_hts)
                or any(not isinstance(item, dict) or not isinstance(item.get('hts'), str) for item in items)
                or {item['hts'] for item in items} != expected_hts):
            raise EngineError(f'{key} 必须对每个目标标的物给出恰好一项结果：{sorted(expected_hts)}')
        for item in items:
            if item.get(outcome_key) not in profile.allowed_outcomes:
                raise EngineError(f'产品 {item.get("hts")} 的决定 {item.get(outcome_key)} 不在工具允许选项 {profile.allowed_outcomes} 中')
            for field in ('rationale', 'policy_effectiveness', 'domestic_costs'):
                if not isinstance(item.get(field), str) or not item[field].strip():
                    raise EngineError(f'标的物 {item["hts"]} 的 {field} 必须是非空文本')
            validate_text_list(item.get('evidence_ids'), '逐项 evidence_ids', required=True)
            validate_text_list(item.get('remaining_gaps'), 'remaining_gaps')

    if skill_code != 'post_adjustment' and 'product_adjustments' in output:
        raise EngineError(f'{skill_code} 不允许输出 product_adjustments')
    if skill_code == 'post_adjustment':
        action = output.get('adjustment_action')
        if action not in ADJUSTMENT_ACTIONS or output.get('trigger_re_evaluation') is not (action == 'trigger_re_evaluation'):
            raise EngineError('后续调整动作与是否重评的标记不一致')
        adjustments = output.get('product_adjustments')
        if not isinstance(adjustments, list) or bool(adjustments) == (action == 'trigger_re_evaluation'):
            raise EngineError('后续调整须列明涉及的标的物，重新评估时填写空数组')
        seen = set()
        for item in adjustments:
            if (not isinstance(item, dict) or not isinstance(item.get('hts'), str)
                    or item['hts'] not in expected_hts or item['hts'] in seen):
                raise EngineError('后续调整包含未知或重复的标的物')
            seen.add(item['hts'])
            if 'new_additional_rate_pct' in item:
                value = item['new_additional_rate_pct']
                if (action != 'escalate' or profile.tool_id != 'tariff_301'
                        or type(value) not in (int, float) or not 0 <= value < float('inf')):
                    raise EngineError('只有关税加码可指定有效的新税率')

    audit = run_all_guardrails(
        case=case,
        actor=actor,
        skill_code=skill_code,
        drawer_view=drawer_view,
        output=output,
        semantic_reviewer=semantic_reviewer,
    )
    return output, audit


def apply_v2_step_result(
    case: dict,
    state: dict,
    *,
    step_index: int,
    actor: dict,
    skill_code: str,
    step_spec: dict,
    output: dict,
) -> dict:
    """将通过校验的步骤结果写入抽屉、角色个人记忆与模拟状态。"""
    next_state = deepcopy(state)
    step_num = step_index + 1
    entry_id = f'S{step_num:02d}_{actor["id"].upper()}_{skill_code.upper()}'
    receivers = step_spec.get('receivers') or []
    drawer, visibility = step_visibility(case, skill_code)

    is_en = case.get('language') == 'en'
    info_type_map = {
        '01_official_facts': 'Official Notice & Initiation',
        '02_public_record': 'Public Comment & Hearing Record',
        '03_lobby_and_pressure': 'Targeted Lobbying & Political Pressure',
        '04_foreign_signals': 'Foreign Consultation & Retaliation Signal',
        '05_gov_internal': 'Internal Gov Review or Formal Determination',
    } if is_en else {
        '01_official_facts': '官方公告与立项',
        '02_public_record': '公开意见与听证记录',
        '03_lobby_and_pressure': '定向游说与政治施压',
        '04_foreign_signals': '外方磋商与反制信号',
        '05_gov_internal': '政府内部审查或正式决定',
    }
    next_state['drawers'] = append_drawer_entry(
        next_state['drawers'],
        drawer,
        entry_id=entry_id,
        info_type=info_type_map[drawer],
        speaker=actor['id'],
        speaker_camp=actor['camp'],
        step=step_num,
        stage=step_spec['stage'],
        skill_code=skill_code,
        visibility=visibility,
        published=(visibility in ('public', 'published_decision', 'foreign_public')),
        receivers=receivers,
        evidence_ids=output.get('evidence_ids', []),
        summary=output['summary'],
        payload=output,
    )

    # 非拍板角色绝不允许修改 products 状态
    if skill_code == 'review_recommendation':
        for item in output['product_recommendations']:
            if item['hts'] in next_state['products']:
                next_state['products'][item['hts']]['committee_recommendation'] = item['recommendation']
    elif skill_code == 'final_decision' and actor.get('policy_update_authority'):
        for item in output['product_decisions']:
            hts = item['hts']
            if hts in next_state['products']:
                outcome = item['outcome']
                product = next_state['products'][hts]
                if outcome == 'delete':
                    product['additional_rate_pct'] = 0
                elif case['tool_id'] == 'tariff_301' and product['final_decision'] == 'delete':
                    product['additional_rate_pct'] = next(
                        p.get('proposed_additional_rate_pct', 0) for p in case['products'] if p['hts'] == hts
                    )
                product['final_decision'] = outcome
                product['status'] = f'decided_{outcome}'
    elif skill_code == 'post_adjustment' and actor.get('policy_update_authority'):
        if output['trigger_re_evaluation']:
            if next_state.get('re_evaluation_triggered'):
                raise EngineError(
                    'Re-evaluation limit reached (max 1 re-evaluation round per run): choose a concrete terminal '
                    'adjustment_action (approve_exemption / reject_exemption / escalate / negotiate_withdraw) '
                    'with trigger_re_evaluation=false and non-empty product_adjustments.'
                )
            review_steps = sum(step['stage'] in ('02_evaluate', '03_decide', '04_adjust') for step in case['workflow_plan'])
            if not review_steps or step_index + 1 != next_state['total_steps']:
                raise EngineError('只能在本轮末尾开启新一轮评估')
            next_state['re_evaluation_triggered'] = True
            next_state['total_steps'] += review_steps
        for item in output['product_adjustments']:
            product = next_state['products'][item['hts']]
            product['adjustment_action'] = output['adjustment_action']
            if 'new_additional_rate_pct' in item:
                if item['new_additional_rate_pct'] <= product['additional_rate_pct']:
                    raise EngineError('关税加码的新税率必须高于当前税率')
                product['additional_rate_pct'] = item['new_additional_rate_pct']

    next_state['actor_memories'].setdefault(actor['id'], []).append({
        'step': step_num,
        'stage': step_spec['stage'],
        'skill_code': skill_code,
        'entry_id': entry_id,
        'summary': output['summary'],
    })
    next_state['action_log'].append({
        'step': step_num,
        'stage': step_spec['stage'],
        'actor_id': actor['id'],
        'skill_code': skill_code,
        'entry_id': entry_id,
        'drawer': drawer,
        'summary': output['summary'],
    })
    next_state['next_index'] = step_index + 1
    next_state['current_actor'] = None
    if next_state['next_index'] >= next_state['total_steps']:
        unresolved = any(
            p.get('final_decision') in (None, 'needs_more_info')
            for p in next_state['products'].values()
        )
        next_state['runtime_status'] = 'awaiting_evidence' if unresolved else 'completed'
        next_state['stage'] = '04_adjust'
        next_state['stage_label'] = _EN_STAGE_LABELS['04_adjust'] if is_en else STAGE_LABELS['04_adjust']
    else:
        upcoming_stage = resolved_workflow(case, next_state)[next_state['next_index']]['stage']
        next_state['stage'] = upcoming_stage
        next_state['stage_label'] = _EN_STAGE_LABELS.get(upcoming_stage, upcoming_stage) if is_en else STAGE_LABELS[upcoming_stage]
        next_state['runtime_status'] = 'paused'
    return next_state


def _render_readable_md(step_num: int, actor: dict, skill_code: str, drawer: str, output: dict | None, error: str | None) -> str:
    card = SKILL_CARDS[skill_code]
    lines = [
        f'# 第 {step_num} 步 · {actor["label"]}（{card.label}）',
        '',
        f'- 技能卡：`{skill_code}`',
        f'- 目标抽屉：`{drawer}`',
        '',
    ]
    if error:
        lines.extend(['## 校验或调用未通过（已拦截保留原始记录）', '', error])
    elif output:
        lines.extend(['## 核心行动摘要', '', output.get('summary', ''), ''])
        if output.get('rationale'):
            lines.extend(['## 论证与依据', '', output['rationale'], ''])
        if output.get('product_recommendations') or output.get('product_decisions'):
            items = output.get('product_recommendations') or output.get('product_decisions')
            lines.append('## 逐产品结果')
            lines.append('')
            for it in items:
                dec = it.get('recommendation') or it.get('outcome')
                lines.append(f'- **{it["hts"]}**：`{dec}` — {it.get("rationale", "")}')
            lines.append('')
        lines.append(f'引用编号：{", ".join(output.get("evidence_ids", [])) or "无"}')
    return '\n'.join(lines) + '\n'


class GenericSimulationSession:
    """支持 SQLite 断点续跑与同源分叉对照的通用多智能体推演会话。"""

    def __init__(
        self,
        *,
        case: dict,
        config,
        run_dir: Path,
        run_id: str,
        condition: str,
        client=None,
        semantic_reviewer: Callable[[dict], tuple[bool, str]] | None = None,
        is_resume: bool = False,
        custom_variable_note: str = '',
    ) -> None:
        self.case = deepcopy(case)
        self.config = config
        self.run_dir = Path(run_dir)
        self.run_id = run_id
        self.condition = condition
        self.client = client if client is not None else DeepSeekClient(config)
        self.semantic_reviewer = semantic_reviewer
        self.busy = False
        self.closed = False
        self.scenario_timing = 'after_branch'
        seed = None if is_resume else initial_v2_state(
            self.case, run_id=self.run_id, condition=condition, model_name=config.model,
            custom_variable_note=custom_variable_note,
        )
        self.checkpointer = SqliteCheckpointSaver(self.run_dir / 'checkpoint.sqlite')
        self.graph_config = {'configurable': {'thread_id': self.run_id}, 'recursion_limit': 80}

        graph = StateGraph(EngineGraphState)
        graph.add_node('execute_step', self._execute_node)
        graph.add_edge(START, 'execute_step')
        graph.add_conditional_edges(
            'execute_step',
            lambda s: 'next' if s['sim']['next_index'] < s['sim']['total_steps'] else 'end',
            {'next': 'execute_step', 'end': END},
        )
        self.graph = graph.compile(checkpointer=self.checkpointer, interrupt_before=['execute_step'])

        if not is_resume:
            init_run_directory(
                self.run_dir,
                run_id=self.run_id,
                case=self.case,
                condition=condition,
                model_name=config.model,
                state=seed,
                drawers=seed['drawers'],
            )
            self.graph.invoke({'sim': seed}, self.graph_config, durability='sync')
            if self.case.get('branch_after_index') == 0:
                self._sync_run_files(self.state)
        else:
            # 如果是分叉派生或恢复后尚未有 checkpoint，则用 state_latest.json 补种 checkpoint
            existing = self.checkpointer.get_tuple(self.graph_config)
            if existing is None:
                seed = read_json(self.run_dir / 'state_latest.json')
                self.graph.invoke({'sim': seed}, self.graph_config, durability='sync')
            restored = self.state
            self.scenario_timing = restored.get('scenario_timing')
            if self.scenario_timing is None:
                self.scenario_timing = (
                    'from_start' if scenario_started_before_branch(self.run_dir, self.case, restored)
                    else 'after_branch'
                )
            self._sync_run_files(restored)

    @classmethod
    def create(
        cls,
        *,
        case_id: str | None = None,
        case: dict | None = None,
        condition: str = 'baseline',
        custom_variable_note: str = '',
        config,
        runs_root: Path | None = None,
        custom_cases_dir: Path | None = None,
        client=None,
        semantic_reviewer: Callable[[dict], tuple[bool, str]] | None = None,
    ) -> 'GenericSimulationSession':
        loaded_case = load_v2_case(case_id, custom_cases_dir=custom_cases_dir) if case is None else deepcopy(case)
        validate_v2_case(loaded_case)
        now = datetime.now(ZoneInfo('Asia/Shanghai'))
        run_id = 'v2run_' + now.strftime('%Y%m%d_%H%M%S_%f')
        root = Path(runs_root or ROOT / 'runs')
        return cls(
            case=loaded_case,
            config=config,
            run_dir=root / run_id,
            run_id=run_id,
            condition=condition,
            custom_variable_note=custom_variable_note,
            client=client,
            semantic_reviewer=semantic_reviewer,
            is_resume=False,
        )

    @classmethod
    def resume(
        cls,
        run_dir: Path,
        *,
        config,
        client=None,
        semantic_reviewer: Callable[[dict], tuple[bool, str]] | None = None,
    ) -> 'GenericSimulationSession':
        """服务重启后从硬盘 checkpoint.sqlite + case_snapshot.json 无缝恢复推演。"""
        run_dir = Path(run_dir)
        manifest = read_json(run_dir / 'manifest.json')
        case = read_json(run_dir / 'case_snapshot.json')
        validate_v2_case(case)
        return cls(
            case=case,
            config=replace(config, model=manifest.get('model_name') or config.model),
            run_dir=run_dir,
            run_id=manifest['run_id'],
            condition=manifest['condition'],
            client=client,
            semantic_reviewer=semantic_reviewer,
            is_resume=True,
        )

    @property
    def state(self) -> dict:
        snap = self.graph.get_state(self.graph_config)
        if snap and snap.values and 'sim' in snap.values:
            return deepcopy(snap.values['sim'])
        return read_json(self.run_dir / 'state_latest.json')

    def close(self) -> None:
        self.closed = True
        self.checkpointer.close()

    def _sync_run_files(self, state: dict) -> None:
        branch_step = self.case.get('branch_after_index')
        if branch_step == state['next_index']:
            snapshot_file = self.run_dir / 'branch_point_snapshot.json'
            if not snapshot_file.is_file():
                create_branch_point_snapshot(self.run_dir, state, state['drawers'])
            else:
                manifest_file = self.run_dir / 'manifest.json'
                manifest = read_json(manifest_file)
                if not manifest.get('branch_point_sha256'):
                    manifest['branch_point_sha256'] = read_json(snapshot_file)['branch_point_sha256']
                    write_json(manifest_file, manifest)
        if read_json(self.run_dir / 'state_latest.json') != state:
            persist_state_and_drawers(self.run_dir, state, state['drawers'])

    def _execute_node(self, graph_state: EngineGraphState) -> dict:
        state = deepcopy(graph_state['sim'])
        state.setdefault('scenario_timing', self.scenario_timing)
        idx = state['next_index']
        step_spec = resolved_workflow(self.case, state)[idx]
        actor = next(a for a in self.case['actors'] if a['id'] == step_spec['actor_id'])
        attempt = int(state['attempts'].get(str(idx), 0)) + 1
        state['attempts'][str(idx)] = attempt

        condition, _ = step_scenario(self.case, state, idx)
        skill_code = resolve_step_skill(step_spec, condition)
        saved = self.checkpointer.load_step_result(idx, attempt)
        if saved is None:
            saved = self._generate_step(state, idx, actor, skill_code, step_spec)
            self.checkpointer.save_step_result(idx, attempt, saved)
        saved['state'].setdefault('scenario_timing', state['scenario_timing'])
        persist_step_artifacts(
            self.run_dir,
            step_num=idx + 1,
            actor_id=actor['id'],
            skill_code=skill_code,
            attempt=attempt,
            request=saved['request'],
            response=saved['response'],
            validation=saved['validation'],
            readable_md=saved['readable_md'],
        )
        return {'sim': saved['state']}

    def _generate_step(self, state: dict, idx: int, actor: dict, skill_code: str, step_spec: dict) -> dict:
        request, drawer_view, _, _ = build_v2_step_request(self.case, state, idx)
        attempt_num = int(state['attempts'].get(str(idx), 1))
        if attempt_num >= 2:
            prior_errs = [e.get('error', '') for e in state.get('errors', []) if e.get('step') == idx + 1]
            if prior_errs:
                last_err = prior_errs[-1]
                is_en = self.case.get('language') == 'en'
                repair_msg = (
                    f'[Guardrail-Guided Self-Repair — Attempt {attempt_num}] Your previous output failed deterministic validation: "{last_err}". '
                    'Fix strictly this violation while obeying all JSON schema, role stance, product_scope, and guardrail constraints. Return only valid JSON.'
                    if is_en else
                    f'【红线引导自修复·第 {attempt_num} 次尝试】你上一次的输出未通过系统规则校验，失败原因：「{last_err}」。'
                    '请严格修正该项违规（遵守角色立场、product_scope 范围、数字白名单与防剧透红线），重新输出完整合法的 JSON 对象。'
                )
                request = deepcopy(request)
                request['messages'].append({'role': 'user', 'content': repair_msg})
                request['temperature'] = 0.35
        request_with_model = {'model': self.config.model, **request}
        started = time.monotonic()
        response_record: dict = {}
        validation_record: dict = {'passed': False}
        error_msg: str | None = None
        output: dict | None = None

        try:
            state['model_calls'] += 1
            raw = self.client.generate(request_with_model)
            choice = raw['choices'][0]
            content = choice['message']['content']
            response_record = {
                'id': raw.get('id'),
                'model': raw.get('model'),
                'finish_reason': choice.get('finish_reason'),
                'usage': raw.get('usage', {}),
                'content': content,
            }
            if response_record['finish_reason'] != 'stop':
                raise EngineError('模型输出未正常结束')
            output, validation_record = validate_v2_step_output(
                content,
                case=self.case,
                actor=actor,
                skill_code=skill_code,
                drawer_view=drawer_view,
                expected_receivers=step_spec.get('receivers', []),
                semantic_reviewer=self.semantic_reviewer,
            )
            next_state = apply_v2_step_result(
                self.case,
                state,
                step_index=idx,
                actor=actor,
                skill_code=skill_code,
                step_spec=step_spec,
                output=output,
            )
            next_state['attempts'] = deepcopy(state['attempts'])
            next_state['model_calls'] = state['model_calls']
        except (ModelError, EngineError, GuardrailViolation, CabinetError, KeyError, IndexError, TypeError) as exc:
            error_msg = str(exc) or '模型输出校验失败'
            validation_record = {
                'passed': False,
                'error': error_msg,
                'redline': getattr(exc, 'redline', None),
                'details': getattr(exc, 'details', {}),
            }
            next_state = deepcopy(state)
            next_state['runtime_status'] = 'failed'
            next_state['current_actor'] = actor['id']
            next_state['errors'].append({
                'step': idx + 1,
                'actor_id': actor['id'],
                'skill_code': skill_code,
                'attempt': state['attempts'][str(idx)],
                'error': error_msg,
            })

        elapsed = round(time.monotonic() - started, 3)
        response_record['elapsed_seconds'] = elapsed
        drawer, _ = step_visibility(self.case, skill_code)
        return {
            'request': request_with_model,
            'response': response_record,
            'validation': validation_record,
            'readable_md': _render_readable_md(idx + 1, actor, skill_code, drawer, output, error_msg),
            'state': next_state,
        }

    def advance(self, *, retry: bool = False) -> dict:
        if self.busy:
            raise EngineError('当前步骤正在执行中')
        cur = self.state
        self._sync_run_files(cur)
        if cur.get('locked'):
            raise EngineError('本场已锁定存档，禁止继续推进')
        if cur['next_index'] >= cur['total_steps']:
            raise EngineError('本场所有步骤已完成')
        validate_strict_cutoff_text(self.case, str(cur.get('custom_variable_note') or ''), loc='custom_variable_note')
        if cur['runtime_status'] == 'failed':
            if not retry:
                raise EngineError('上一步执行或红线校验失败，请显式点击重试')
            if int(cur['attempts'].get(str(cur['next_index']), 0)) >= 2:
                raise EngineError('同一步骤最多尝试 2 次，请保存审计记录')
        elif retry:
            raise EngineError('当前步骤未失败，无需重试')

        self.busy = True
        try:
            self.graph.invoke(None, self.graph_config, durability='sync')
            state = self.state
            self._sync_run_files(state)
        finally:
            self.busy = False
        return state

    def lock(self) -> dict:
        cur = self.state
        if not run_steps_complete(cur):
            raise EngineError('请先完成本场全部推演步骤，再锁定存档')
        if not cur.get('locked'):
            cur['locked'] = True
            self.graph.update_state(self.graph_config, {'sim': cur})
        self._sync_run_files(cur)
        return read_json(self.run_dir / 'manifest.json')


def fork_paired_run(
    *,
    parent_run_dir: Path,
    new_condition: str,
    custom_variable_note: str = '',
    config,
    runs_root: Path | None = None,
    client=None,
    semantic_reviewer: Callable[[dict], tuple[bool, str]] | None = None,
) -> GenericSimulationSession:
    """从父场次的分叉点一键派生同源子场次，并立即生成可用 SQLite checkpoint。"""
    parent_run_dir = Path(parent_run_dir)
    case = read_json(parent_run_dir / 'case_snapshot.json')
    if new_condition not in case.get('conditions', {}):
        raise EngineError(f'未知对照情景：{new_condition}')
    custom_variable_note = (custom_variable_note or '').strip()
    if new_condition != 'baseline' and custom_variable_note:
        raise EngineError('请在预设情景和自定义变量中选择一项')
    validate_strict_cutoff_text(case, custom_variable_note, loc='custom_variable_note')
    snapshot_path = parent_run_dir / 'branch_point_snapshot.json'
    if snapshot_path.is_file():
        reason = fork_block_reason(parent_run_dir, case, read_json(snapshot_path))
        if reason:
            raise EngineError(reason)
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    child_id = f'v2run_{now.strftime("%Y%m%d_%H%M%S_%f")}_{new_condition}'
    root = Path(runs_root or parent_run_dir.parent)
    child_dir = root / child_id
    fork_run_from_branch(
        parent_run_dir=parent_run_dir,
        child_run_dir=child_dir,
        child_run_id=child_id,
        new_condition=new_condition,
        custom_variable_note=custom_variable_note,
    )
    return GenericSimulationSession.resume(
        child_dir,
        config=config,
        client=client,
        semantic_reviewer=semantic_reviewer,
    )


def scenario_signature(case: dict, state: dict, branch_index: int) -> str:
    """比较分叉后生效的技能、指令和自定义变量。"""
    actors = {actor['id']: actor for actor in case['actors']}
    condition = state['condition']
    steps = []
    for step in case['workflow_plan'][branch_index:]:
        skill = resolve_step_skill(step, condition)
        steps.append((skill, scenario_instruction(case, actors[step['actor_id']], skill, condition)))
    note = ' '.join(state.get('custom_variable_note', '').split())
    return sha256_json({'steps': steps, 'note': note})


def list_sibling_runs(run_dir: Path, runs_root: Path) -> list[dict]:
    """列出与当前场次共享同一分叉点的全部同源路线（含母场与各派生对照线）。"""
    run_dir = Path(run_dir)
    snap_path = run_dir / 'branch_point_snapshot.json'
    if not snap_path.is_file():
        return []
    cur_man = read_json(run_dir / 'manifest.json')
    case = read_json(run_dir / 'case_snapshot.json')
    snap = read_json(snap_path)
    family_root = cur_man.get('parent_run_id') or snap.get('parent_run_id') or cur_man['run_id']
    target_sha = snap.get('branch_point_sha256')
    if not target_sha or not runs_root.is_dir():
        return []

    siblings = []
    for folder in sorted(runs_root.iterdir()):
        man_path = folder / 'manifest.json'
        st_path = folder / 'state_latest.json'
        sp = folder / 'branch_point_snapshot.json'
        if not folder.is_dir() or not man_path.is_file() or not st_path.is_file() or not sp.is_file():
            continue
        try:
            m = read_json(man_path)
            s = read_json(st_path)
            other_snap = read_json(sp)
        except (OSError, ValueError):
            continue
        other_root = m.get('parent_run_id') or other_snap.get('parent_run_id') or m['run_id']
        if other_root == family_root and other_snap.get('branch_point_sha256') == target_sha:
            siblings.append({
                'run_id': m['run_id'],
                'condition': m['condition'],
                'custom_variable_note': s.get('custom_variable_note', ''),
                'scenario_signature': scenario_signature(case, s, snap['next_index']),
                'step_count': s.get('next_index', 0),
                'total_steps': s.get('total_steps', 0),
                'locked': bool(m.get('locked') and s.get('locked')) and run_steps_complete(s),
                'runtime_status': s.get('runtime_status', 'paused'),
                'is_root': m['run_id'] == family_root,
                'created_at': m.get('created_at', ''),
            })
    siblings.sort(key=lambda x: (not x['is_root'], x['created_at']))
    return siblings


def compare_paired_runs(run_a_dir: Path, run_b_dir: Path, *, history_root: Path | None = None) -> dict:
    """情景差异对照 + 留出历史结果解锁（强校验双场均已锁定且共享同一分叉点指纹）。"""
    run_a_dir, run_b_dir = Path(run_a_dir), Path(run_b_dir)
    man_a = read_json(run_a_dir / 'manifest.json')
    man_b = read_json(run_b_dir / 'manifest.json')
    state_a = read_json(run_a_dir / 'state_latest.json')
    state_b = read_json(run_b_dir / 'state_latest.json')
    case = read_json(run_a_dir / 'case_snapshot.json')

    if not all(man.get('locked') and state.get('locked') and run_steps_complete(state)
               for man, state in ((man_a, state_a), (man_b, state_b))):
        raise CabinetError('必须先完成并锁定两场对照实验，才可解锁情景差异与历史对照')
    fam_a = man_a.get('parent_run_id') or man_a.get('run_id')
    fam_b = man_b.get('parent_run_id') or man_b.get('run_id')
    if not fam_a or fam_a != fam_b or man_a.get('run_id') == man_b.get('run_id'):
        raise CabinetError('两场必须属于同一个分叉点的不同对照路线')
    if not man_a.get('branch_point_sha256') or man_a.get('branch_point_sha256') != man_b.get('branch_point_sha256'):
        raise CabinetError('两场的分叉点 SHA-256 指纹不一致，非严格同源实验')

    snap = read_json(run_a_dir / 'branch_point_snapshot.json')
    other_snap = read_json(run_b_dir / 'branch_point_snapshot.json')
    for folder, snapshot in ((run_a_dir, snap), (run_b_dir, other_snap)):
        reason = fork_block_reason(folder, case, snapshot)
        if reason:
            raise CabinetError(reason)
    branch_idx = snap['next_index']
    scenarios_differ = scenario_signature(case, state_a, branch_idx) != scenario_signature(case, state_b, branch_idx)

    product_diffs = []
    fields = ('committee_recommendation', 'final_decision', 'additional_rate_pct', 'adjustment_action')
    for hts, p_a in state_a['products'].items():
        p_b = state_b['products'].get(hts, {})
        differences = [field for field in fields if p_a.get(field) != p_b.get(field)]
        product_diffs.append({
            'hts': hts,
            'label': p_a['label'],
            'run_a': {'condition': man_a['condition'], **{field: p_a.get(field) for field in fields}},
            'run_b': {'condition': man_b['condition'], **{field: p_b.get(field) for field in fields}},
            'differences': differences,
            'diverged': bool(differences),
        })

    history_data = None
    if scenarios_differ and case.get('history_file'):
        hist_path = (history_root or ROOT) / case['history_file']
        if hist_path.is_file():
            history_data = load_held_out_history_for_human(hist_path, man_a, man_b)

    return {
        'parent_run_id': fam_a,
        'branch_point_sha256': man_a['branch_point_sha256'],
        'branch_step_index': branch_idx,
        'scenarios_differ': scenarios_differ,
        'run_a': {
            'run_id': man_a['run_id'],
            'condition': man_a['condition'],
            'post_branch_actions': state_a['action_log'][branch_idx:],
        },
        'run_b': {
            'run_id': man_b['run_id'],
            'condition': man_b['condition'],
            'post_branch_actions': state_b['action_log'][branch_idx:],
        },
        'product_comparison': product_diffs,
        'held_out_history': history_data,
        'disclaimer': (
            'For human evaluation only; Drawer 6 held-out outcomes never entered any agent prompt.'
            if case.get('language') == 'en' else
            '以上仅作人类研究者对比分析；留出历史结果从未进入任何智能体输入。'
        ),
    }


def list_v2_runs(runs_root: Path | None = None) -> list[dict]:
    root = Path(runs_root or ROOT / 'runs')
    if not root.is_dir():
        return []
    items = []
    for folder in sorted(root.iterdir(), reverse=True):
        man_path = folder / 'manifest.json'
        if not folder.is_dir() or not man_path.is_file():
            continue
        try:
            man = read_json(man_path)
            has_branch = (folder / 'branch_point_snapshot.json').is_file()
            items.append({**man, 'has_branch_point': has_branch})
        except (OSError, ValueError):
            continue
    return items
