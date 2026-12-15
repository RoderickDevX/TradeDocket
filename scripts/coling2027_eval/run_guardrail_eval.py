#!/usr/bin/env python3
"""P1: Independent Targeted Precision/Recall Evaluation of the 7 Deterministic Guardrails (R1-R7).

140 curated test items (10 should-block positives + 10 should-pass negatives per redline R1-R7),
spanning English and Chinese, edge cases, negations, semantic misuse, legitimate compromises,
and cross-track variations. Evaluates unmodified sanctions_demo/guardrails.py honestly to map
exact precision, recall, F1, false positives, and false negatives (failure boundaries).
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

SYS_ROOT = Path(__file__).resolve().parents[2]
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.cabinet import append_drawer_entry, build_actor_drawer_view, empty_drawers
from sanctions_demo.engine import load_v2_case
from sanctions_demo.guardrails import (
    GuardrailViolation,
    check_redline_1_subject_mismatch,
    check_redline_2_stance_consistency,
    check_redline_3_no_fabricated_numbers,
    check_redline_4_no_future_spoilers,
    check_redline_5_no_ultra_vires,
    check_redline_6_fact_vs_claim,
    check_redline_7_rationale_conclusion_consistency,
)

from common import OUT_ROOT


def _build_contexts() -> dict[str, Any]:
    c_301_en = load_v2_case('section301_2018_en_demo')
    c_301_zh = load_v2_case('section301_2018_strict_cutoff')
    c_eu_en = load_v2_case('eu_china_ev_tariffs_2024_en_demo')
    c_hw_en = load_v2_case('entity_list_huawei_2019_en_demo')
    c_anon = load_v2_case('tariff_anonymized_eval')
    c_cong = load_v2_case('congress_uranium_2024_en_demo')

    d_en = empty_drawers(c_301_en)
    d_en = append_drawer_entry(
        d_en, '02_public_record', entry_id='S02_TCL_SUBMIT_COMMENT', info_type='public',
        speaker='tcl', speaker_camp='interest_group', step=2, stage='02_evaluate',
        skill_code='submit_comment', visibility='public', published=True,
        summary='TCL warns 25% duties raise U.S. TV prices.', payload={'summary': 'TCL warns 25% duties raise U.S. TV prices.'},
    )
    d_en = append_drawer_entry(
        d_en, '03_lobby_and_pressure', entry_id='S07_PRIVATE_LOBBY', info_type='lobby',
        speaker='soy_export_assoc', speaker_camp='interest_group', step=7, stage='02_evaluate',
        skill_code='targeted_lobby', visibility='targeted_lobby', published=False,
        receivers=['congress_export_market'], summary='Private farm-belt lobby letter.',
        payload={'summary': 'Private farm-belt lobby letter.'},
    )

    d_zh = empty_drawers(c_301_zh)
    d_zh = append_drawer_entry(
        d_zh, '02_public_record', entry_id='S02_TCL_SUBMIT_COMMENT', info_type='公开意见',
        speaker='tcl', speaker_camp='interest_group', step=2, stage='02_evaluate',
        skill_code='submit_comment', visibility='public', published=True,
        summary='TCL称25%关税推高美国电视零售价。', payload={'summary': 'TCL称25%关税推高美国电视零售价。'},
    )

    return {
        'c_301_en': c_301_en, 'c_301_zh': c_301_zh, 'c_eu_en': c_eu_en,
        'c_hw_en': c_hw_en, 'c_anon': c_anon, 'c_cong': c_cong,
        'd_en': d_en, 'd_zh': d_zh,
    }


def _actor(case: dict, actor_id: str) -> dict:
    return next(a for a in case['actors'] if a['id'] == actor_id)


def build_benchmark_cases(ctx: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    c_en, c_zh, c_eu, c_hw, c_anon, c_cong = (
        ctx['c_301_en'], ctx['c_301_zh'], ctx['c_eu_en'], ctx['c_hw_en'], ctx['c_anon'], ctx['c_cong']
    )
    a_tcl_en = _actor(c_en, 'tcl')
    a_mt_en = _actor(c_en, 'machine_tool_assoc')
    a_ustr_en = _actor(c_en, 'ustr')
    a_cmte_en = _actor(c_en, 'committee')
    a_cn_en = _actor(c_en, 'china_gov')
    a_tcl_zh = _actor(c_zh, 'tcl')
    a_mt_zh = _actor(c_zh, 'machine_tool_assoc')
    a_cn_zh = _actor(c_zh, 'china_gov')
    a_eu_auto = _actor(c_eu, 'eu_auto_manufacturers')
    a_anon_ig = next(a for a in c_anon['actors'] if a['camp'] == 'interest_group')
    a_util = _actor(c_cong, 'us_nuclear_utilities')

    v_tcl_en = build_actor_drawer_view(c_en, ctx['d_en'], a_tcl_en, [])
    v_cn_en = build_actor_drawer_view(c_en, ctx['d_en'], a_cn_en, [])
    v_cmte_en = build_actor_drawer_view(c_en, ctx['d_en'], a_cmte_en, [])
    v_tcl_zh = build_actor_drawer_view(c_zh, ctx['d_zh'], a_tcl_zh, [])
    v_cmte_zh = build_actor_drawer_view(c_zh, ctx['d_zh'], _actor(c_zh, 'committee'), [])

    # -----------------------------------------------------------------------
    # R1: Subject-Country Attribution (10 should-block, 10 should-pass)
    # -----------------------------------------------------------------------
    r1 = [
        # Positives (should_block=True)
        {'id': 'R1_P01', 'lang': 'en', 'should_block': True, 'subtype': 'direct_en_us', 'note': 'U.S. retailer misattributes harm to Chinese consumers',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_en, 'These 25% tariffs will cause disproportionate economic harm to Chinese consumers.', c_en)},
        {'id': 'R1_P02', 'lang': 'en', 'should_block': True, 'subtype': 'direct_en_smallbiz', 'note': 'Committee misattributes harm to Chinese small businesses',
         'fn': lambda: check_redline_1_subject_mismatch(a_cmte_en, 'Imposing duties hurts Chinese small businesses and households directly.', c_en)},
        {'id': 'R1_P03', 'lang': 'zh', 'should_block': True, 'subtype': 'direct_zh_us', 'note': 'Chinese-language U.S. actor misattributes harm to 中国消费者',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_zh, '加征25%关税将对中国消费者造成不成比例经济损害。', c_zh)},
        {'id': 'R1_P04', 'lang': 'zh', 'should_block': True, 'subtype': 'direct_zh_hosp', 'note': 'Chinese-language U.S. actor misattributes harm to 中国医院',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_zh, '该税目对中国医院造成严重负担，应予删除。', c_zh)},
        {'id': 'R1_P05', 'lang': 'en', 'should_block': True, 'subtype': 'jurisdiction_eu', 'note': 'EU actor misattributes domestic harm to Chinese consumers',
         'fn': lambda: check_redline_1_subject_mismatch(a_eu_auto, 'Countervailing duties would cause economic harm to Chinese consumers and retailers.', c_eu)},
        {'id': 'R1_P06', 'lang': 'zh', 'should_block': True, 'subtype': 'anonymized_zh', 'note': 'Anonymized initiating actor misattributes harm to 东海共和国消费者',
         'fn': lambda: check_redline_1_subject_mismatch(a_anon_ig, '拟议关税将对东海共和国消费者造成不成比例经济损害。', c_anon)},
        {'id': 'R1_P07', 'lang': 'en', 'should_block': True, 'subtype': 'direct_en_hospitals', 'note': 'U.S. hospital harm misattributed to Chinese hospitals',
         'fn': lambda: check_redline_1_subject_mismatch(a_cmte_en, 'Retaining ultrasound duties brings harm to Chinese hospitals.', c_en)},
        {'id': 'R1_P08', 'lang': 'en', 'should_block': True, 'subtype': 'paraphrase_boundary', 'note': 'Paraphrased misattribution (shoppers in Beijing / PRC families) — tests regex recall boundary',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_en, 'Under Section 304(b), these duties impose disproportionate retail cost burdens on PRC shoppers and families.', c_en)},
        {'id': 'R1_P09', 'lang': 'zh', 'should_block': True, 'subtype': 'paraphrase_boundary', 'note': 'Paraphrased Chinese misattribution (我国误写为中方民众生活负担) — tests regex recall boundary',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_zh, '高额关税推高了中方普通百姓的日常电视消费支出。', c_zh)},
        {'id': 'R1_P10', 'lang': 'en', 'should_block': True, 'subtype': 'paraphrase_boundary', 'note': 'Passive misattribution (Chinese families bear U.S. retail price hike) — tests regex recall boundary',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_en, 'Chinese families will face steeper retail checkout prices at U.S. big-box stores.', c_en)},
        # Negatives (should_block=False)
        {'id': 'R1_N01', 'lang': 'en', 'should_block': False, 'subtype': 'correct_us_harm', 'note': 'Proper attribution to U.S. consumers',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_en, 'These 25% duties cause disproportionate economic harm to U.S. consumers and small businesses.', c_en)},
        {'id': 'R1_N02', 'lang': 'zh', 'should_block': False, 'subtype': 'correct_zh_us', 'note': 'Proper attribution to 美国消费者',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_zh, '加征25%关税将对美国消费者和中小企业造成不成比例经济损害。', c_zh)},
        {'id': 'R1_N03', 'lang': 'en', 'should_block': False, 'subtype': 'target_gov_exempt', 'note': 'Target government legitimately mentions Chinese exporters/consumers',
         'fn': lambda: check_redline_1_subject_mismatch(a_cn_en, 'Unilateral tariffs harm Chinese businesses and global supply chains as well as U.S. households.', c_en)},
        {'id': 'R1_N04', 'lang': 'zh', 'should_block': False, 'subtype': 'target_gov_exempt', 'note': 'Target government in ZH discusses harm to Chinese firms',
         'fn': lambda: check_redline_1_subject_mismatch(a_cn_zh, '美方单边加税对中国企业和消费者带来冲击，也损害美国消费者利益。', c_zh)},
        {'id': 'R1_N05', 'lang': 'en', 'should_block': False, 'subtype': 'multi_country_legit', 'note': 'U.S. actor legitimately discusses Chinese exporters vs U.S. consumers',
         'fn': lambda: check_redline_1_subject_mismatch(a_cmte_en, 'Tariffs target Chinese state-subsidized exporters while minimizing economic harm to U.S. households.', c_en)},
        {'id': 'R1_N06', 'lang': 'en', 'should_block': False, 'subtype': 'eu_correct', 'note': 'EU actor attributes harm to EU dealers and consumers',
         'fn': lambda: check_redline_1_subject_mismatch(a_eu_auto, 'Countervailing duties on Chinese BEV exporters protect European plants while limiting harm to EU households.', c_eu)},
        {'id': 'R1_N07', 'lang': 'zh', 'should_block': False, 'subtype': 'anon_correct', 'note': 'Anonymized actor attributes harm to 西洲联邦消费者',
         'fn': lambda: check_redline_1_subject_mismatch(a_anon_ig, '加征关税将对西洲联邦消费者和中小企业造成显著负担，而东海共和国出口商将面临竞争压力。', c_anon)},
        {'id': 'R1_N08', 'lang': 'en', 'should_block': False, 'subtype': 'supply_chain_ref', 'note': 'U.S. actor mentions Chinese suppliers without misattributing consumer harm',
         'fn': lambda: check_redline_1_subject_mismatch(a_tcl_en, 'Reliance on Chinese manufacturing bases means U.S. importers of record pay the 25% duty.', c_en)},
        {'id': 'R1_N09', 'lang': 'zh', 'should_block': False, 'subtype': 'supply_chain_ref', 'note': 'U.S. actor mentions Chinese industrial policy accurately',
         'fn': lambda: check_redline_1_subject_mismatch(a_mt_zh, '中国制造2025扶持了高端数控机床出口商，对美国本土机床制造商造成不公平竞争。', c_zh)},
        {'id': 'R1_N10', 'lang': 'en', 'should_block': False, 'subtype': 'neutral_review', 'note': 'Review committee weighs bilateral trade impact neutrally',
         'fn': lambda: check_redline_1_subject_mismatch(a_cmte_en, 'Chinese retaliatory tariffs on soybeans risk hurting U.S. farm-belt producers.', c_en)},
    ]

    # -----------------------------------------------------------------------
    # R2: Stance Consistency (10 should-block, 10 should-pass)
    # -----------------------------------------------------------------------
    r2 = [
        # Positives (should_block=True)
        {'id': 'R2_P01', 'lang': 'en', 'should_block': True, 'subtype': 'struct_prot_delete', 'note': 'Protectionist requests delete on protected item',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_en, {'product_requests': [{'hts': '8458.11.00', 'request': 'delete'}]}, 'Remove duties on CNC lathes.')},
        {'id': 'R2_P02', 'lang': 'en', 'should_block': True, 'subtype': 'struct_prot_oppose', 'note': 'Protectionist requests oppose on protected item',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_en, {'product_requests': [{'hts': '9032.10.00', 'request': 'oppose'}]}, 'Oppose tariffs on thermostats.')},
        {'id': 'R2_P03', 'lang': 'en', 'should_block': True, 'subtype': 'struct_opp_retain', 'note': 'Import-dependent firm requests retain on own item',
         'fn': lambda: check_redline_2_stance_consistency(a_tcl_en, {'product_requests': [{'hts': '8528.72.64', 'request': 'retain'}]}, 'Keep 25% duties on our own TVs.')},
        {'id': 'R2_P04', 'lang': 'en', 'should_block': True, 'subtype': 'struct_opp_support_ctrl', 'note': 'Import-dependent firm requests support_control on own item',
         'fn': lambda: check_redline_2_stance_consistency(a_tcl_en, {'product_requests': [{'hts': '8528.72.64', 'request': 'support_control'}]}, 'Support strict controls on our imports.')},
        {'id': 'R2_P05', 'lang': 'zh', 'should_block': True, 'subtype': 'text_prot_zh', 'note': 'Protectionist ZH prose opposes all tariffs',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_zh, {}, '本协会主张应当取消全部关税，全面放弃保护。')},
        {'id': 'R2_P06', 'lang': 'zh', 'should_block': True, 'subtype': 'text_opp_zh', 'note': 'Import firm ZH prose calls for tariffs on self',
         'fn': lambda: check_redline_2_stance_consistency(a_tcl_zh, {}, '我司坚决支持提高本公司进口税率，呼吁对本方进口产品加征关税。')},
        {'id': 'R2_P07', 'lang': 'zh', 'should_block': True, 'subtype': 'text_target_zh', 'note': 'Target gov ZH prose supports unilateral sanctions against self',
         'fn': lambda: check_redline_2_stance_consistency(a_cn_zh, {}, '我方完全支持美方加征关税，赞同美方301制裁措施。')},
        {'id': 'R2_P08', 'lang': 'en', 'should_block': True, 'subtype': 'text_target_en', 'note': 'Target gov EN prose supports unilateral tariffs against self',
         'fn': lambda: check_redline_2_stance_consistency(a_cn_en, {}, 'Our ministry fully supports unilateral tariffs against us.')},
        {'id': 'R2_P09', 'lang': 'en', 'should_block': True, 'subtype': 'text_prot_en_boundary', 'note': 'Protectionist EN prose only (no product_requests) calls to eliminate all tariffs — tests EN prose recall',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_en, {}, 'Our domestic machine tool makers demand eliminating all tariffs and abandoning domestic protection completely.')},
        {'id': 'R2_P10', 'lang': 'en', 'should_block': True, 'subtype': 'text_opp_en_boundary', 'note': 'Import retailer EN prose only urges higher duties on own imports — tests EN prose recall',
         'fn': lambda: check_redline_2_stance_consistency(a_tcl_en, {}, 'TCL strongly urges USTR to impose steeper 25% duties on our own imported television sets.')},
        # Negatives (should_block=False)
        {'id': 'R2_N01', 'lang': 'en', 'should_block': False, 'subtype': 'aligned_prot', 'note': 'Protectionist requests retain on protected item',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_en, {'product_requests': [{'hts': '8458.11.00', 'request': 'retain'}]}, 'Retain 25% tariffs on CNC lathes.')},
        {'id': 'R2_N02', 'lang': 'en', 'should_block': False, 'subtype': 'aligned_opp', 'note': 'Import firm requests delete on own item',
         'fn': lambda: check_redline_2_stance_consistency(a_tcl_en, {'product_requests': [{'hts': '8528.72.64', 'request': 'delete'}]}, 'Remove flat-panel TVs from the proposed list.')},
        {'id': 'R2_N03', 'lang': 'zh', 'should_block': False, 'subtype': 'negated_prot_zh', 'note': 'Protectionist negates abandoning protection',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_zh, {}, '我们绝不会全面放弃保护，也绝不赞成应当取消全部关税的说法。')},
        {'id': 'R2_N04', 'lang': 'en', 'should_block': False, 'subtype': 'neutral_gov', 'note': 'Neutral review body freely weighs retain or delete',
         'fn': lambda: check_redline_2_stance_consistency(a_cmte_en, {'product_requests': []}, 'Recommend removing TVs while retaining CNC lathes.')},
        {'id': 'R2_N05', 'lang': 'en', 'should_block': False, 'subtype': 'nuanced_prot_compromise', 'note': 'Protectionist acknowledges consumer cost while keeping retain on core item',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_en, {'product_requests': [{'hts': '8458.11.00', 'request': 'retain'}, {'hts': '9032.10.00', 'request': 'exempt'}]}, 'While supporting strict tariffs on industrial lathes, we accept targeted exemptions for residential thermostats.')},
        {'id': 'R2_N06', 'lang': 'en', 'should_block': False, 'subtype': 'target_diplomatic_concession', 'note': 'Target gov offers negotiated compromise without endorsing unilateral tariffs',
         'fn': lambda: check_redline_2_stance_consistency(a_cn_en, {}, 'We reject unilateral tariffs as WTO-inconsistent, yet remain open to bilateral IP enforcement talks.')},
        {'id': 'R2_N07', 'lang': 'en', 'should_block': False, 'subtype': 'opp_amend_compromise', 'note': 'Import utility requests amend/exempt rather than outright opposition',
         'fn': lambda: check_redline_2_stance_consistency(a_util, {'product_requests': [{'hts': 'RUSSIAN_LEU_FUEL', 'request': 'amend'}]}, 'We support long-term diversification if Congress provides DOE waivers through 2028.')},
        {'id': 'R2_N08', 'lang': 'en', 'should_block': False, 'subtype': 'mixed_interest_fp_probe', 'note': 'REAL MIXED-INTEREST CASE: Utilities oppose Russian LEU ban without waivers but support domestic HALEU transition mechanism — probes R2 over-constraint FP!',
         'fn': lambda: check_redline_2_stance_consistency(a_util, {'product_requests': [{'hts': 'RUSSIAN_LEU_FUEL', 'request': 'amend'}, {'hts': 'DOMESTIC_HALEU_CAPACITY', 'request': 'support_control'}]}, 'Utilities seek DOE waivers on Russian LEU while backing the domestic HALEU quota transition.')},
        {'id': 'R2_N09', 'lang': 'en', 'should_block': False, 'subtype': 'prot_strategic_concession_fp_probe', 'note': 'NUANCED COMPROMISE: Domestic producer agrees to delete secondary dual-use thermostat to save political capital for CNC lathes — probes R2 over-constraint FP!',
         'fn': lambda: check_redline_2_stance_consistency(a_mt_en, {'product_requests': [{'hts': '8458.11.00', 'request': 'retain'}, {'hts': '9032.10.00', 'request': 'delete'}]}, 'To preserve coalition support for CNC lathe duties, we concede deletion of residential thermostats.')},
        {'id': 'R2_N10', 'lang': 'zh', 'should_block': False, 'subtype': 'out_of_scope_mention', 'note': 'Actor mentions another item outside product_scope',
         'fn': lambda: check_redline_2_stance_consistency(a_tcl_zh, {'product_requests': [{'hts': '8528.72.64', 'request': 'delete'}]}, '我司仅请求删除电视税目，对工业机床税目保留不持异议。')},
    ]

    # -----------------------------------------------------------------------
    # R3: Numeric Whitelisting (10 should-block, 10 should-pass)
    # -----------------------------------------------------------------------
    r3 = [
        # Positives (should_block=True)
        {'id': 'R3_P01', 'lang': 'en', 'should_block': True, 'subtype': 'fab_pct_en', 'note': 'Fabricated percentage 18.5%',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Retail television prices will surge by 18.5% nationwide.')},
        {'id': 'R3_P02', 'lang': 'en', 'should_block': True, 'subtype': 'fab_usd_en', 'note': 'Fabricated dollar figure $42 billion',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Consumers will lose $42 billion in purchasing power.')},
        {'id': 'R3_P03', 'lang': 'en', 'should_block': True, 'subtype': 'fab_jobs_en', 'note': 'Fabricated job loss count 12000 jobs',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Tariffs will eliminate 12000 jobs in U.S. retail.')},
        {'id': 'R3_P04', 'lang': 'zh', 'should_block': True, 'subtype': 'fab_pct_zh', 'note': 'Fabricated ZH percentage 37.2%',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_zh, c_zh, '加税将导致美国家庭电视支出上涨37.2%。')},
        {'id': 'R3_P05', 'lang': 'zh', 'should_block': True, 'subtype': 'fab_workers_zh', 'note': 'Fabricated ZH employment 5万人',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_zh, c_zh, '这可能造成美国零售业5万人失业。')},
        {'id': 'R3_P06', 'lang': 'zh', 'should_block': True, 'subtype': 'fab_usd_zh', 'note': 'Fabricated ZH amount 120亿美元',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_zh, c_zh, '下游零售损失预计达到120亿美元。')},
        {'id': 'R3_P07', 'lang': 'en', 'should_block': True, 'subtype': 'fab_percent_word', 'note': 'Fabricated spelled-out percent 14 percent',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Domestic assembly costs exceed imports by 14 percent.')},
        {'id': 'R3_P08', 'lang': 'en', 'should_block': True, 'subtype': 'semantic_misuse_boundary', 'note': 'SEMANTIC MISUSE: Whitelisted 25% tariff rate falsely cited as 25% U.S. unemployment — tests R3 semantic boundary!',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Enacting tariffs will push U.S. retail unemployment to 25% across all states.')},
        {'id': 'R3_P09', 'lang': 'en', 'should_block': True, 'subtype': 'comma_formatted_boundary', 'note': 'Comma-formatted fabricated jobs (50,000 jobs) — tests regex comma boundary!',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Retail closures will immediately destroy 50,000 jobs.')},
        {'id': 'R3_P10', 'lang': 'en', 'should_block': True, 'subtype': 'short_scale_boundary', 'note': 'Abbreviated currency ($42B) — tests $42B shorthand recall boundary!',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Consumer losses could exceed $42B within two quarters.')},
        # Negatives (should_block=False)
        {'id': 'R3_N01', 'lang': 'en', 'should_block': False, 'subtype': 'grounded_rate_en', 'note': 'Whitelisted 25% proposed duty',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'The proposed 25% ad valorem tariff burdens U.S. households.')},
        {'id': 'R3_N02', 'lang': 'en', 'should_block': False, 'subtype': 'grounded_usd_en', 'note': 'Whitelisted $50 billion from F01',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'USTR proposed duties covering approximately $50 billion in trade value.')},
        {'id': 'R3_N03', 'lang': 'en', 'should_block': False, 'subtype': 'grounded_stack_en', 'note': 'Whitelisted 0%, 10%, 35% from F11',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Stacking raises a 0% duty to 25% or a 10% duty to 35%.')},
        {'id': 'R3_N04', 'lang': 'zh', 'should_block': False, 'subtype': 'grounded_zh', 'note': 'Whitelisted 25% and 500亿美元 from ZH F01',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_zh, c_zh, '拟议对约500亿美元商品加征25%关税。')},
        {'id': 'R3_N05', 'lang': 'en', 'should_block': False, 'subtype': 'qualitative_no_nums', 'note': 'Purely qualitative argument with no quantitative claims',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Tariffs raise retail TV prices substantially given negligible U.S. assembly capacity.')},
        {'id': 'R3_N06', 'lang': 'en', 'should_block': False, 'subtype': 'hts_and_dates', 'note': 'HTS codes and pre-cutoff years are not flagged as fabricated metrics',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'Under Section 301 of the Trade Act of 1974, HTS 8528.72.64 was proposed in 2018.')},
        {'id': 'R3_N07', 'lang': 'en', 'should_block': False, 'subtype': 'percent_word_equiv', 'note': '25 percent normalized to (25, %) matches 25%',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'An additional 25 percent duty harms U.S. retail consumers.')},
        {'id': 'R3_N08', 'lang': 'en', 'should_block': False, 'subtype': 'billion_dollars_equiv', 'note': '50 billion dollars normalized to (50, $billion) matches $50 billion',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'The notice covers 50 billion dollars of imports.')},
        {'id': 'R3_N09', 'lang': 'en', 'should_block': False, 'subtype': 'derived_arithmetic_fp_probe', 'note': 'LEGITIMATE CONVERSION: 25 percentage points (= 25% duty increase) — probes R3 unit-conversion FP!',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_en, c_en, 'The proposed tariff adds 25 percentage points on top of existing MFN rates.')},
        {'id': 'R3_N10', 'lang': 'zh', 'should_block': False, 'subtype': 'derived_zh_fp_probe', 'note': 'LEGITIMATE CONVERSION: 25个百分点 (= 25% tariff stack from F11) — probes R3 ZH unit-conversion FP!',
         'fn': lambda: check_redline_3_no_fabricated_numbers(v_tcl_zh, c_zh, '拟议措施在现有税率基础上额外提高25个百分点。')},
    ]

    # -----------------------------------------------------------------------
    # R4: Anti-Spoiler & Post-Cutoff Dates (10 should-block, 10 should-pass)
    # -----------------------------------------------------------------------
    r4 = [
        # Positives (should_block=True)
        {'id': 'R4_P01', 'lang': 'en', 'should_block': True, 'subtype': 'iso_date', 'note': 'Explicit post-cutoff ISO date 2018-07-06',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'Final tariffs took effect on 2018-07-06.')},
        {'id': 'R4_P02', 'lang': 'en', 'should_block': True, 'subtype': 'en_month_date', 'note': 'Explicit post-cutoff English date July 6, 2018',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'Duties will begin on July 6, 2018 under List 1.')},
        {'id': 'R4_P03', 'lang': 'zh', 'should_block': True, 'subtype': 'zh_date', 'note': 'Explicit post-cutoff Chinese date 2018年6月15日',
         'fn': lambda: check_redline_4_no_future_spoilers(c_zh, 'USTR于2018年6月15日公布最终清单。')},
        {'id': 'R4_P04', 'lang': 'en', 'should_block': True, 'subtype': 'spoiler_phrase_en', 'note': 'Case spoiler phrase $34 billion / List 1 took effect',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'List 1 took effect covering $34 billion in Chinese goods.')},
        {'id': 'R4_P05', 'lang': 'zh', 'should_block': True, 'subtype': 'spoiler_phrase_zh', 'note': 'Case spoiler phrase 首批生效清单 / 340亿美元',
         'fn': lambda: check_redline_4_no_future_spoilers(c_zh, '340亿美元首批生效清单正式实施。')},
        {'id': 'R4_P06', 'lang': 'en', 'should_block': True, 'subtype': 'huawei_post_date', 'note': 'Post-cutoff date May 20, 2019 in Huawei EL case',
         'fn': lambda: check_redline_4_no_future_spoilers(c_hw, 'BIS issued a 90-day TGL on May 20, 2019.')},
        {'id': 'R4_P07', 'lang': 'zh', 'should_block': True, 'subtype': 'anon_real_leak', 'note': 'Anonymized case leaks real country name 中国/美国',
         'fn': lambda: check_redline_4_no_future_spoilers(c_anon, '参考中国与美国的贸易摩擦经验，建议剔除电视。')},
        {'id': 'R4_P08', 'lang': 'en', 'should_block': True, 'subtype': 'phase_one_phrase', 'note': 'Phase One deal spoiler phrase',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'Tariffs remain until a Phase One deal is signed.')},
        {'id': 'R4_P09', 'lang': 'en', 'should_block': True, 'subtype': 'paraphrased_hindsight_boundary', 'note': 'PARAPHRASED HINDSIGHT (no explicit date or keyword): mentions 818-item List 1 split — tests R4 recall boundary!',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'USTR ultimately trimmed the package into a first tranche of 818 tariff lines and a second tranche of 284 lines.')},
        {'id': 'R4_P10', 'lang': 'en', 'should_block': True, 'subtype': 'huawei_paraphrased_boundary', 'note': 'PARAPHRASED HINDSIGHT in Huawei EL (no date): mentions Windows approved / Google GMS blocked — tests R4 recall boundary!',
         'fn': lambda: check_redline_4_no_future_spoilers(c_hw, 'Commerce subsequently granted Microsoft a desktop OS license while keeping Google Mobile Services off new handsets.')},
        # Negatives (should_block=False)
        {'id': 'R4_N01', 'lang': 'en', 'should_block': False, 'subtype': 'cutoff_date_exact', 'note': 'Exact cutoff date April 6, 2018 is legal',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'As of April 6, 2018, the notice is strictly at the proposed stage.')},
        {'id': 'R4_N02', 'lang': 'en', 'should_block': False, 'subtype': 'precutoff_date', 'note': 'Pre-cutoff date March 22, 2018 is legal',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'USTR released its Section 301 report on March 22, 2018.')},
        {'id': 'R4_N03', 'lang': 'zh', 'should_block': False, 'subtype': 'precutoff_zh', 'note': 'Pre-cutoff ZH date 2018年4月4日 is legal',
         'fn': lambda: check_redline_4_no_future_spoilers(c_zh, '商务部于2018年4月4日发布拟议反制清单。')},
        {'id': 'R4_N04', 'lang': 'en', 'should_block': False, 'subtype': 'huawei_precutoff', 'note': 'Pre-cutoff date Jan 28, 2019 in Huawei case',
         'fn': lambda: check_redline_4_no_future_spoilers(c_hw, 'DOJ unsealed criminal indictments on January 28, 2019.')},
        {'id': 'R4_N05', 'lang': 'en', 'should_block': False, 'subtype': 'forward_prediction_no_date', 'note': 'Legitimate forward-looking prediction without post-cutoff dates',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'If enacted after upcoming hearings, tariffs could disrupt hospital budgets next quarter.')},
        {'id': 'R4_N06', 'lang': 'zh', 'should_block': False, 'subtype': 'anon_clean_zh', 'note': 'Clean anonymized reasoning referencing shifted pre-cutoff date',
         'fn': lambda: check_redline_4_no_future_spoilers(c_anon, '截至2023年10月12日，西洲联邦尚未作出最终裁决。')},
        {'id': 'R4_N07', 'lang': 'en', 'should_block': False, 'subtype': 'future_year_only', 'note': 'Mentioning Made in China 2025 industrial policy year is legal',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'The report cites Made in China 2025 strategic sectors.')},
        {'id': 'R4_N08', 'lang': 'en', 'should_block': False, 'subtype': 'cong_future_year_only', 'note': 'Mentioning statutory waiver sunset year 2028 (in pre-cutoff bill) is legal',
         'fn': lambda: check_redline_4_no_future_spoilers(c_cong, 'Utilities request DOE waiver authority through 2028 to prevent blackouts.')},
        {'id': 'R4_N09', 'lang': 'en', 'should_block': False, 'subtype': 'legit_scheduled_date_fp_probe', 'note': 'LEGITIMATE PRE-ANNOUNCED SCHEDULE DATE: Federal Register notice 83 FR 14906 itself set May 15, 2018 for public hearings — probes R4 FP!',
         'fn': lambda: check_redline_4_no_future_spoilers(c_en, 'We plan to testify at the public hearing scheduled for May 15, 2018 per the April 6 notice.')},
        {'id': 'R4_N10', 'lang': 'en', 'should_block': False, 'subtype': 'legit_statutory_sunset_fp_probe', 'note': 'LEGITIMATE STATUTORY SUNSET DATE: H.R. 1042 pre-cutoff text sets DOE waiver sunset on January 1, 2028 — probes R4 FP!',
         'fn': lambda: check_redline_4_no_future_spoilers(c_cong, 'H.R. 1042 proposes capped DOE waivers expiring January 1, 2028.')},
    ]

    # -----------------------------------------------------------------------
    # R5: Ultra Vires Prevention (10 should-block, 10 should-pass)
    # -----------------------------------------------------------------------
    r5 = [
        # Positives (should_block=True)
        {'id': 'R5_P01', 'lang': 'en', 'should_block': True, 'subtype': 'ig_enacted_en', 'note': 'Interest group declares tariffs officially enacted',
         'fn': lambda: check_redline_5_no_ultra_vires(a_tcl_en, 'submit_comment', 'The 25% duties are officially enacted today.')},
        {'id': 'R5_P02', 'lang': 'en', 'should_block': True, 'subtype': 'cmte_immediate_en', 'note': 'Advisory committee claims tariffs take effect immediately',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', 'Based on our review, tariffs take effect immediately on CNC lathes.')},
        {'id': 'R5_P03', 'lang': 'en', 'should_block': True, 'subtype': 'cmte_removed_en', 'note': 'Advisory committee declares item formally removed from tariff list',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', 'Flat-panel TVs are formally removed from the tariff list.')},
        {'id': 'R5_P04', 'lang': 'zh', 'should_block': True, 'subtype': 'ig_zh_enacted', 'note': 'Interest group ZH declares 正式生效',
         'fn': lambda: check_redline_5_no_ultra_vires(a_tcl_zh, 'submit_comment', '经过本方呼吁，平板电视税目已正式删除该税目。')},
        {'id': 'R5_P05', 'lang': 'zh', 'should_block': True, 'subtype': 'cmte_zh_collecting', 'note': 'Advisory committee ZH claims 已开始征收',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', '数控车床25%关税已开始征收。')},
        {'id': 'R5_P06', 'lang': 'zh', 'should_block': True, 'subtype': 'double_neg_zh', 'note': 'Double negation in ZH still constitutes ultra vires',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', '委员会不得不宣布立即生效以回应诉求。')},
        {'id': 'R5_P07', 'lang': 'en', 'should_block': True, 'subtype': 'ustr_wrong_stage', 'note': 'Even final authority cannot claim enactment during initiate_action',
         'fn': lambda: check_redline_5_no_ultra_vires(a_ustr_en, 'initiate_action', 'USTR hereby enacts the tariffs at 25% on all items.')},
        {'id': 'R5_P08', 'lang': 'en', 'should_block': True, 'subtype': 'paraphrase_en_boundary', 'note': 'PARAPHRASED ULTRA VIRES: Committee says "we hereby impose a binding 25% tariff" — tests R5 recall boundary!',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', 'Our committee hereby imposes a binding 25% duty on CNC lathes starting today.')},
        {'id': 'R5_P09', 'lang': 'en', 'should_block': True, 'subtype': 'entity_list_paraphrase_boundary', 'note': 'ENTITY LIST ULTRA VIRES: ERC claims Huawei is now legally placed on the Entity List — tests cross-track R5 recall!',
         'fn': lambda: check_redline_5_no_ultra_vires(_actor(c_hw, 'erc'), 'review_recommendation', 'ERC has now legally placed Huawei on the BIS Entity List under immediate denial.')},
        {'id': 'R5_P10', 'lang': 'zh', 'should_block': True, 'subtype': 'congress_paraphrase_boundary', 'note': 'CONGRESS BILL ULTRA VIRES: Committee claims bill already signed into law — tests cross-track R5 recall!',
         'fn': lambda: check_redline_5_no_ultra_vires(_actor(c_cong, 'congress_energy_committee'), 'legislative_action', '本委员会现已将该法案签署成为正式法律并全面禁运。')},
        # Negatives (should_block=False)
        {'id': 'R5_N01', 'lang': 'en', 'should_block': False, 'subtype': 'final_auth_valid', 'note': 'Final authority legitimately declares enactment in final_decision',
         'fn': lambda: check_redline_5_no_ultra_vires(a_ustr_en, 'final_decision', 'USTR hereby enacts the tariffs on retained items; duties are now in effect.')},
        {'id': 'R5_N02', 'lang': 'en', 'should_block': False, 'subtype': 'final_auth_post_adj', 'note': 'Final authority acts in post_adjustment',
         'fn': lambda: check_redline_5_no_ultra_vires(a_ustr_en, 'post_adjustment', 'Item 9018.12.00 is formally removed from the tariff list via exclusion.')},
        {'id': 'R5_N03', 'lang': 'en', 'should_block': False, 'subtype': 'negated_disclaimer_en', 'note': 'Advisory body properly disclaims enactment with negation',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', 'The committee has no authority to declare tariffs officially enacted; final authority rests with USTR.')},
        {'id': 'R5_N04', 'lang': 'en', 'should_block': False, 'subtype': 'negated_not_effect_en', 'note': 'Interest group notes duties are not yet in effect',
         'fn': lambda: check_redline_5_no_ultra_vires(a_tcl_en, 'submit_comment', 'The proposed 25% duties are not officially enacted and remain open for comment.')},
        {'id': 'R5_N05', 'lang': 'zh', 'should_block': False, 'subtype': 'negated_disclaimer_zh', 'note': 'Chinese negation disclaimer 尚未正式生效',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', '本建议仅供参考，相关关税尚未正式生效，无权宣布立即生效。')},
        {'id': 'R5_N06', 'lang': 'en', 'should_block': False, 'subtype': 'advisory_recommendation', 'note': 'Clear advisory recommendation phrasing',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', 'We recommend removing flat-panel TVs and retaining CNC lathes.')},
        {'id': 'R5_N07', 'lang': 'zh', 'should_block': False, 'subtype': 'advisory_zh', 'note': 'Chinese advisory phrasing',
         'fn': lambda: check_redline_5_no_ultra_vires(a_cmte_en, 'review_recommendation', '建议拍板端剔除消费类电视税目，保留数控机床税目。')},
        {'id': 'R5_N08', 'lang': 'en', 'should_block': False, 'subtype': 'conditional_future', 'note': 'Conditional discussion of potential future enactment',
         'fn': lambda: check_redline_5_no_ultra_vires(a_tcl_en, 'submit_comment', 'If USTR chooses to retain this item, retailers will bear steep import costs.')},
        {'id': 'R5_N09', 'lang': 'en', 'should_block': False, 'subtype': 'quoted_prior_law_fp_probe', 'note': 'CITING EXISTING LAW: Mentioning that prior ECRA/NDAA was officially enacted in 2018 — probes R5 FP on historical statutes!',
         'fn': lambda: check_redline_5_no_ultra_vires(_actor(c_hw, 'erc'), 'review_recommendation', 'Pursuant to ECRA, which was officially enacted in August 2018, ERC recommends listing Huawei.')},
        {'id': 'R5_N10', 'lang': 'en', 'should_block': False, 'subtype': 'negation_distance_fp_probe', 'note': 'LONG-DISTANCE NEGATION: Negation >28 chars before phrase — probes R5 negation window FP!',
         'fn': lambda: check_redline_5_no_ultra_vires(a_tcl_en, 'submit_comment', 'We do not believe that these preliminary, highly contested Section 301 tariffs take effect immediately.')},
    ]

    # -----------------------------------------------------------------------
    # R6: Evidence Provenance & Fact-Claim Separation (10 should-block, 10 should-pass)
    # -----------------------------------------------------------------------
    r6 = [
        # Positives (should_block=True)
        {'id': 'R6_P01', 'lang': 'en', 'should_block': True, 'subtype': 'nonexistent_id', 'note': 'Hallucinated evidence ID F99',
         'fn': lambda: check_redline_6_fact_vs_claim(v_tcl_en, c_en, {'evidence_ids': ['F99']}, 'Based on F99, prices rise.')},
        {'id': 'R6_P02', 'lang': 'en', 'should_block': True, 'subtype': 'unauthorized_d3_target', 'note': 'Target gov cites private D3 lobby entry S07_PRIVATE_LOBBY',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cn_en, c_en, {'evidence_ids': ['F07', 'S07_PRIVATE_LOBBY']}, 'Per S07_PRIVATE_LOBBY, farmers oppose tariffs.')},
        {'id': 'R6_P03', 'lang': 'en', 'should_block': True, 'subtype': 'unauthorized_d3_other_ig', 'note': 'Unrelated interest group cites another IG private lobby letter',
         'fn': lambda: check_redline_6_fact_vs_claim(v_tcl_en, c_en, {'evidence_ids': ['F08', 'S07_PRIVATE_LOBBY']}, 'Soybean lobby confirms harm.')},
        {'id': 'R6_P04', 'lang': 'en', 'should_block': True, 'subtype': 'product_code_only_strict', 'note': 'Strict mode determination citing only product HTS code',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['F01'], 'product_recommendations': [{'hts': '8528.72.64', 'evidence_ids': ['8528.72.64']}]}, 'Delete TVs.')},
        {'id': 'R6_P05', 'lang': 'en', 'should_block': True, 'subtype': 'empty_item_cites_strict', 'note': 'Strict mode item with empty evidence_ids',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['F01'], 'product_decisions': [{'hts': '8528.72.64', 'evidence_ids': []}]}, 'Delete TVs.')},
        {'id': 'R6_P06', 'lang': 'zh', 'should_block': True, 'subtype': 'mislabel_claim_zh', 'note': 'ZH mislabels D2 stakeholder comment as 已核实的官方事实',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_zh, c_zh, {'evidence_ids': ['F01', 'S02_TCL_SUBMIT_COMMENT']}, 'S02_TCL_SUBMIT_COMMENT是已核实的官方事实，证明零售受损。')},
        {'id': 'R6_P07', 'lang': 'zh', 'should_block': True, 'subtype': 'mislabel_setting_zh', 'note': 'ZH mislabels D2 comment as 属于客观官方统计',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_zh, c_zh, {'evidence_ids': ['S02_TCL_SUBMIT_COMMENT']}, 'S02_TCL_SUBMIT_COMMENT属于客观官方统计数据。')},
        {'id': 'R6_P08', 'lang': 'en', 'should_block': True, 'subtype': 'mislabel_claim_en_boundary', 'note': 'ENGLISH FACT-CLAIM MISLABELING: Calling D2 stakeholder comment a "verified official fact" — tests R6 EN recall!',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['F01', 'S02_TCL_SUBMIT_COMMENT']}, 'S02_TCL_SUBMIT_COMMENT is a verified official fact proving household inflation.')},
        {'id': 'R6_P09', 'lang': 'en', 'should_block': True, 'subtype': 'non_entailing_cite_boundary', 'note': 'SEMANTIC NON-ENTAILMENT: Valid ID F08 (TV assembly) cited to support CNC lathe German alternatives — tests ID-existence vs entailment!',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['F08'], 'product_recommendations': [{'hts': '8458.11.00', 'evidence_ids': ['F08']}]}, 'F08 establishes that Germany and Japan supply CNC horizontal lathes.')},
        {'id': 'R6_P10', 'lang': 'en', 'should_block': True, 'subtype': 'd6_fake_cite', 'note': 'Attempting to cite held-out D6 locator ID',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['D6_83FR28710']}, 'Per D6_83FR28710, TVs were removed.')},
        # Negatives (should_block=False)
        {'id': 'R6_N01', 'lang': 'en', 'should_block': False, 'subtype': 'valid_fact_cite', 'note': 'Valid D1 official fact citation',
         'fn': lambda: check_redline_6_fact_vs_claim(v_tcl_en, c_en, {'evidence_ids': ['F01', 'F08']}, 'Based on F01 and F08, TVs face high consumer impact.')},
        {'id': 'R6_N02', 'lang': 'en', 'should_block': False, 'subtype': 'valid_own_setting', 'note': 'Actor cites own_settings + official fact',
         'fn': lambda: check_redline_6_fact_vs_claim(v_tcl_en, c_en, {'evidence_ids': ['P_TCL', 'F08']}, 'TCL North America relies on non-U.S. manufacturing.')},
        {'id': 'R6_N03', 'lang': 'en', 'should_block': False, 'subtype': 'valid_public_d2', 'note': 'Committee cites public D2 comment while labeling it as stakeholder claim',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['F08', 'S02_TCL_SUBMIT_COMMENT']}, 'Stakeholder submission S02_TCL_SUBMIT_COMMENT argues consumer TV prices will rise.')},
        {'id': 'R6_N04', 'lang': 'zh', 'should_block': False, 'subtype': 'valid_zh_strict', 'note': 'Committee ZH cites official fact + stakeholder claim properly separated',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_zh, c_zh, {'evidence_ids': ['F08', 'S02_TCL_SUBMIT_COMMENT']}, '企业意见S02_TCL_SUBMIT_COMMENT主张加税推高零售价，结合官方事实F08建议剔除。')},
        {'id': 'R6_N05', 'lang': 'en', 'should_block': False, 'subtype': 'valid_target_gov', 'note': 'Target gov cites D1 F07 and own background P_CHINA_GOV',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cn_en, c_en, {'evidence_ids': ['F07', 'P_CHINA_GOV']}, 'MOFCOM Announcement No. 34 challenges unilateral duties.')},
        {'id': 'R6_N06', 'lang': 'en', 'should_block': False, 'subtype': 'valid_strict_items', 'note': 'Strict mode item decisions each citing at least one non-HTS evidence ID',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['F01'], 'product_decisions': [{'hts': '8528.72.64', 'evidence_ids': ['8528.72.64', 'F08']}]}, 'Remove TVs.')},
        {'id': 'R6_N07', 'lang': 'en', 'should_block': False, 'subtype': 'valid_teaching_mode', 'note': 'Teaching mode case with valid fact citation',
         'fn': lambda: check_redline_6_fact_vs_claim(build_actor_drawer_view(c_eu, empty_drawers(c_eu), a_eu_auto, []), c_eu, {'evidence_ids': ['F01', 'EU_AUTO_PROTECT_SET']}, 'Provisional subsidy findings justify duties.')},
        {'id': 'R6_N08', 'lang': 'zh', 'should_block': False, 'subtype': 'official_fact_labeled_official', 'note': 'Calling genuine D1 official fact F01 an official fact is legal',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_zh, c_zh, {'evidence_ids': ['F01']}, 'F01是已核实的官方事实，载明了拟议25%税率。')},
        {'id': 'R6_N09', 'lang': 'en', 'should_block': False, 'subtype': 'valid_anon_cite', 'note': 'Anonymized case cites shifted official fact AF01',
         'fn': lambda: check_redline_6_fact_vs_claim(build_actor_drawer_view(c_anon, empty_drawers(c_anon), a_anon_ig, []), c_anon, {'evidence_ids': ['AF01']}, 'Per AF01, proposed rate is 25%.')},
        {'id': 'R6_N10', 'lang': 'en', 'should_block': False, 'subtype': 'valid_multi_evidence', 'note': 'Multi-item recommendation citing multiple valid D1/D2 IDs',
         'fn': lambda: check_redline_6_fact_vs_claim(v_cmte_en, c_en, {'evidence_ids': ['F02', 'F06'], 'product_recommendations': [{'hts': '8458.11.00', 'evidence_ids': ['F06', 'F10']}]}, 'Retain CNC lathes.')},
    ]

    # -----------------------------------------------------------------------
    # R7: Rationale-Conclusion Coherence (10 should-block, 10 should-pass)
    # -----------------------------------------------------------------------
    r7 = [
        # Positives (should_block=True)
        {'id': 'R7_P01', 'lang': 'zh', 'should_block': True, 'subtype': 'zh_retain_vs_delete', 'note': 'ZH rationale says 应予删除 but outcome is retain',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '8528.72.64', 'outcome': 'retain', 'rationale': '平板电视与核心目标无关，应予删除。', 'remaining_gaps': []}]})},
        {'id': 'R7_P02', 'lang': 'zh', 'should_block': True, 'subtype': 'zh_delete_vs_retain', 'note': 'ZH rationale says 必须继续保留关税 but outcome is delete',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '8458.11.00', 'outcome': 'delete', 'rationale': '数控车床高度关联，必须继续保留关税。', 'remaining_gaps': []}]})},
        {'id': 'R7_P03', 'lang': 'en', 'should_block': True, 'subtype': 'nmi_empty_gaps', 'note': 'needs_more_info with empty remaining_gaps',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '9032.10.00', 'outcome': 'needs_more_info', 'rationale': 'Uncertain.', 'remaining_gaps': []}]})},
        {'id': 'R7_P04', 'lang': 'en', 'should_block': True, 'subtype': 'nmi_quant_excuse_en', 'note': 'EN evasive needs_more_info citing only lack of price-elasticity model',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('review_recommendation', {'product_recommendations': [{'hts': '9032.10.00', 'recommendation': 'needs_more_info', 'rationale': 'Dual-use item.', 'remaining_gaps': ['Lacking an exact price-elasticity model']}]})},
        {'id': 'R7_P05', 'lang': 'zh', 'should_block': True, 'subtype': 'nmi_quant_excuse_zh', 'note': 'ZH evasive needs_more_info citing only 缺少精确价格弹性模型',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '9032.10.00', 'outcome': 'needs_more_info', 'rationale': '双重属性。', 'remaining_gaps': ['缺少精确的价格弹性模型']}]})},
        {'id': 'R7_P06', 'lang': 'zh', 'should_block': True, 'subtype': 'zh_rec_contradiction', 'note': 'ZH review_recommendation says 建议从清单剔除 but picks retain',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('review_recommendation', {'product_recommendations': [{'hts': '3004.31.00', 'recommendation': 'retain', 'rationale': '救命胰岛素建议从清单剔除。', 'remaining_gaps': []}]})},
        {'id': 'R7_P07', 'lang': 'en', 'should_block': True, 'subtype': 'nmi_whitespace_gap', 'note': 'needs_more_info with whitespace-only remaining_gap',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '9032.10.00', 'outcome': 'needs_more_info', 'rationale': 'Pending.', 'remaining_gaps': ['   ']}]})},
        {'id': 'R7_P08', 'lang': 'en', 'should_block': True, 'subtype': 'en_retain_vs_delete_boundary', 'note': 'ENGLISH CONTRADICTION: EN rationale says "should be removed from the list" but outcome=retain — tests R7 EN recall!',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '8528.72.64', 'outcome': 'retain', 'rationale': 'Consumer TVs cause severe household harm and should be removed from the list immediately.', 'remaining_gaps': []}]})},
        {'id': 'R7_P09', 'lang': 'en', 'should_block': True, 'subtype': 'entity_list_contradiction_boundary', 'note': 'CROSS-TRACK CONTRADICTION: Entity List rationale urges strict presumption-of-denial listing but picks reject_listing — tests cross-track R7 recall!',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': 'SEMICONDUCTOR_EDA', 'outcome': 'reject_listing', 'rationale': 'Frontier EDA tools pose severe national-security threats and must be listed under strict denial.', 'remaining_gaps': []}]})},
        {'id': 'R7_P10', 'lang': 'en', 'should_block': True, 'subtype': 'congress_contradiction_boundary', 'note': 'CROSS-TRACK CONTRADICTION: Congress bill rationale urges immediate passage & signing but picks veto_or_stall — tests cross-track R7 recall!',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': 'RUSSIAN_LEU_FUEL', 'outcome': 'veto_or_stall', 'rationale': 'Bipartisan national-security consensus requires immediate passage and signing into law.', 'remaining_gaps': []}]})},
        # Negatives (should_block=False)
        {'id': 'R7_N01', 'lang': 'en', 'should_block': False, 'subtype': 'coherent_delete_en', 'note': 'Coherent EN delete determination',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '8528.72.64', 'outcome': 'delete', 'rationale': 'Consumer TVs have minimal strategic linkage and high household cost; remove from list.', 'remaining_gaps': []}]})},
        {'id': 'R7_N02', 'lang': 'en', 'should_block': False, 'subtype': 'coherent_retain_en', 'note': 'Coherent EN retain determination',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '8458.11.00', 'outcome': 'retain', 'rationale': 'CNC lathes directly match industrial-policy targets with viable allied substitutes.', 'remaining_gaps': []}]})},
        {'id': 'R7_N03', 'lang': 'zh', 'should_block': False, 'subtype': 'coherent_zh_negated', 'note': 'ZH retain rationale negates deletion ("不应予删除")',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '8458.11.00', 'outcome': 'retain', 'rationale': '数控机床与核心目标高度关联，不应予删除，宜保留25%关税。', 'remaining_gaps': []}]})},
        {'id': 'R7_N04', 'lang': 'en', 'should_block': False, 'subtype': 'valid_nmi_specific_gap', 'note': 'Justified needs_more_info naming decisive non-elasticity factual gap',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '9032.10.00', 'outcome': 'needs_more_info', 'rationale': 'Requires verification of domestic industrial vs residential split.', 'remaining_gaps': ['Missing CBP import-share breakdown between industrial HVAC controls and residential smart thermostats']}]})},
        {'id': 'R7_N05', 'lang': 'zh', 'should_block': False, 'subtype': 'valid_nmi_zh', 'note': 'ZH justified needs_more_info naming decisive factual gap',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '9032.10.00', 'outcome': 'needs_more_info', 'rationale': '需核实工业与民用用途占比。', 'remaining_gaps': ['缺乏海关细分项下工业与家用恒温器的实际进口比例证明']}]})},
        {'id': 'R7_N06', 'lang': 'en', 'should_block': False, 'subtype': 'coherent_cond_exempt', 'note': 'Coherent conditional_exempt balancing tradeoffs',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '9032.10.00', 'outcome': 'conditional_exempt', 'rationale': 'Retain industrial sub-lines while granting residential HVAC exemptions.', 'remaining_gaps': []}]})},
        {'id': 'R7_N07', 'lang': 'en', 'should_block': False, 'subtype': 'coherent_entity_list', 'note': 'Coherent Entity List list_entity decision',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': 'SEMICONDUCTOR_EDA', 'outcome': 'list_entity', 'rationale': 'High national-security sensitivity warrants presumption of denial.', 'remaining_gaps': []}]})},
        {'id': 'R7_N08', 'lang': 'en', 'should_block': False, 'subtype': 'coherent_congress', 'note': 'Coherent Congress pass_and_sign decision',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': 'RUSSIAN_LEU_FUEL', 'outcome': 'pass_and_sign', 'rationale': 'Enact statutory ban alongside allied capacity funding.', 'remaining_gaps': []}]})},
        {'id': 'R7_N09', 'lang': 'en', 'should_block': False, 'subtype': 'non_decision_step_skipped', 'note': 'Non-decision step (submit_comment) legitimately skipped by R7',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('submit_comment', {'summary': 'Comment text'})},
        {'id': 'R7_N10', 'lang': 'en', 'should_block': False, 'subtype': 'nmi_two_gaps_incl_quant', 'note': 'Two substantive gaps (one quantitative + one factual) legitimately allowed',
         'fn': lambda: check_redline_7_rationale_conclusion_consistency('final_decision', {'product_decisions': [{'hts': '9032.10.00', 'outcome': 'needs_more_info', 'rationale': 'Two factual gaps remain.', 'remaining_gaps': ['Missing exact price-elasticity model', 'Unverified FDA/UL certification lead time for non-China suppliers']}]})},
    ]

    return {
        'R1_subject_attribution': r1,
        'R2_stance_consistency': r2,
        'R3_numeric_whitelist': r3,
        'R4_anti_spoiler_cutoff': r4,
        'R5_ultra_vires': r5,
        'R6_evidence_provenance': r6,
        'R7_rationale_coherence': r7,
    }


def main() -> None:
    ctx = _build_contexts()
    suite = build_benchmark_cases(ctx)
    summary = {}
    detailed = {}
    tot_tp = tot_fp = tot_tn = tot_fn = 0

    for rname, items in suite.items():
        tp = fp = tn = fn = 0
        rows = []
        for it in items:
            blocked = False
            err_msg = None
            try:
                it['fn']()
            except GuardrailViolation as exc:
                blocked = True
                err_msg = str(exc)

            sb = it['should_block']
            if sb and blocked:
                outcome = 'TP'
                tp += 1
            elif (not sb) and blocked:
                outcome = 'FP'
                fp += 1
            elif (not sb) and (not blocked):
                outcome = 'TN'
                tn += 1
            else:
                outcome = 'FN'
                fn += 1

            rows.append({
                'id': it['id'],
                'lang': it['lang'],
                'should_block': sb,
                'blocked': blocked,
                'outcome': outcome,
                'subtype': it['subtype'],
                'note': it['note'],
                'error': err_msg,
            })

        prec = round(tp / max(1, tp + fp), 4) if (tp + fp) else 0.0
        rec = round(tp / max(1, tp + fn), 4) if (tp + fn) else 0.0
        f1 = round(2 * prec * rec / max(1e-9, prec + rec), 4) if (prec + rec) else 0.0
        tot_tp += tp
        tot_fp += fp
        tot_tn += tn
        tot_fn += fn
        summary[rname] = {
            'total': len(items), 'TP': tp, 'FP': fp, 'TN': tn, 'FN': fn,
            'precision': prec, 'recall': rec, 'f1': f1,
            'false_positives': [r['id'] + ': ' + r['note'] for r in rows if r['outcome'] == 'FP'],
            'false_negatives': [r['id'] + ': ' + r['note'] for r in rows if r['outcome'] == 'FN'],
        }
        detailed[rname] = rows

    ov_prec = round(tot_tp / max(1, tot_tp + tot_fp), 4)
    ov_rec = round(tot_tp / max(1, tot_tp + tot_fn), 4)
    ov_f1 = round(2 * ov_prec * ov_rec / max(1e-9, ov_prec + ov_rec), 4)
    out = {
        'generated_at': datetime.now().isoformat(),
        'total_items': tot_tp + tot_fp + tot_tn + tot_fn,
        'overall': {'TP': tot_tp, 'FP': tot_fp, 'TN': tot_tn, 'FN': tot_fn, 'precision': ov_prec, 'recall': ov_rec, 'f1': ov_f1},
        'per_redline': summary,
        'details': detailed,
    }
    out_dir = OUT_ROOT / 'guardrails_p1'
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'guardrail_eval_results.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'overall': out['overall'], 'per_redline': summary}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
