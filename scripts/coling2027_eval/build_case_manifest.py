#!/usr/bin/env python3
"""Generate CASE_MANIFEST.csv auditing all 51 built-in catalog entries with strict deduplication."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import sys

SYS_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = SYS_ROOT.parent
if str(SYS_ROOT) not in sys.path:
    sys.path.insert(0, str(SYS_ROOT))

from sanctions_demo.engine import list_v2_cases, load_v2_case

# Explicit mapping from each catalog case_id to its canonical independent historical event_id
# and variant classification so translations, anonymized twins, and superseded versions are never double-counted.
EVENT_MAP: dict[str, tuple[str, str, str, str]] = {
    # case_id: (event_id, variant_type, initiating_jurisdiction, institutional_mapping_note)
    'section301_2018_strict_cutoff': ('EVT_US_301_2018', 'primary_zh', 'United States', 'Direct match: U.S. Trade Act Sec. 301 administrative notice-and-comment tariff review'),
    'section301_2018_v2': ('EVT_US_301_2018', 'superseded_teaching_zh', 'United States', 'Legacy 3-item teaching version superseded by section301_2018_strict_cutoff'),
    'tariff_anonymized_eval': ('EVT_US_301_2018', 'anonymized_twin_zh', 'United States (Anonymized)', 'Entity-replaced (+2,015d shifted) twin of EVT_US_301_2018'),
    'section301_2018_en_demo': ('EVT_US_301_2018', 'english_twin', 'United States', 'Full English twin of EVT_US_301_2018 (strict_cutoff_eval)'),

    'entity_list_huawei_2019_strict_cutoff': ('EVT_US_BIS_HUAWEI_2019', 'primary_zh', 'United States', 'Direct match: U.S. BIS/ERC confidential Entity List designation (15 CFR 744)'),
    'entity_list_export_control_demo': ('EVT_US_BIS_HUAWEI_2019', 'superseded_teaching_zh', 'United States', 'Legacy 2-item teaching version superseded by entity_list_huawei_2019_strict_cutoff'),
    'entity_list_anonymized_eval': ('EVT_US_BIS_HUAWEI_2019', 'anonymized_twin_zh', 'United States (Anonymized)', 'Entity-replaced (+1,740d shifted) twin of EVT_US_BIS_HUAWEI_2019'),
    'entity_list_huawei_2019_en_demo': ('EVT_US_BIS_HUAWEI_2019', 'english_twin', 'United States', 'Full English twin of EVT_US_BIS_HUAWEI_2019 (strict_cutoff_eval)'),

    'russia_uranium_ban_act_2024': ('EVT_US_HR1042_URANIUM_2024', 'primary_zh', 'United States', 'Direct match: U.S. bicameral Congress bill (H.R. 1042 / Pub. L. 118-62)'),
    'congress_uranium_2024_en_demo': ('EVT_US_HR1042_URANIUM_2024', 'english_twin', 'United States', 'Full English twin of EVT_US_HR1042_URANIUM_2024'),

    'eu_china_ev_countervailing_2024': ('EVT_EU_EV_CVD_2024', 'primary_zh', 'European Union', 'Abstraction: EU Basic Anti-Subsidy Regulation (Commission + Trade Defense Committee QMV) mapped onto administrative tariff track'),
    'eu_china_ev_tariffs_2024_en_demo': ('EVT_EU_EV_CVD_2024', 'english_twin', 'European Union', 'Full English twin of EVT_EU_EV_CVD_2024'),

    'canada_china_ev_steel_surtax_2024': ('EVT_CA_SURTAX_2024', 'primary_zh', 'Canada', 'Abstraction: Canada Customs Tariff Sec. 53 Finance consultation & Order-in-Council surtax mapped onto administrative tariff track'),
    'canada_china_ev_surtax_2024_en_demo': ('EVT_CA_SURTAX_2024', 'english_twin', 'Canada', 'Full English twin of EVT_CA_SURTAX_2024'),

    'mexico_non_fta_industrial_tariffs_2024': ('EVT_MX_NONFTA_2024', 'primary_zh', 'Mexico', 'Abstraction: Mexico Presidential Decree temporary MFN tariff modification mapped onto administrative tariff track'),
    'mexico_non_fta_tariffs_2024_en_demo': ('EVT_MX_NONFTA_2024', 'english_twin', 'Mexico', 'Full English twin of EVT_MX_NONFTA_2024'),

    'china_gallium_germanium_controls_2023': ('EVT_CN_MINERALS_2023', 'primary_zh', 'China', 'Abstraction: China Export Control Law MOFCOM/GAC dual-use licensing mapped onto confidential export-control track'),
    'china_critical_minerals_2023_en_demo': ('EVT_CN_MINERALS_2023', 'english_twin', 'China', 'Full English twin of EVT_CN_MINERALS_2023'),

    'eu_anti_coercion_instrument_2023': ('EVT_EU_ACI_2023', 'primary_zh', 'European Union', 'Abstraction: EU ordinary legislative procedure (Parliament INTA + Council QMV + Commission) mapped onto legislative track (not U.S. Congress)'),
    'eu_anti_coercion_bill_2023_en_demo': ('EVT_EU_ACI_2023', 'english_twin', 'European Union', 'Full English twin of EVT_EU_ACI_2023 (EU ordinary legislative procedure abstraction)'),

    'eu_cbam_carbon_tariff_2023': ('EVT_EU_CBAM_2023', 'primary_zh', 'European Union', 'Abstraction: EU ordinary legislative procedure (Parliament ENVI + Council + Commission) mapped onto legislative track (not U.S. Congress)'),
    'eu_cbam_regulation_2023_en_demo': ('EVT_EU_CBAM_2023', 'english_twin', 'European Union', 'Full English twin of EVT_EU_CBAM_2023 (EU ordinary legislative procedure abstraction)'),

    'uk_steel_safeguard_postbrexit_2021': ('EVT_UK_STEEL_2021', 'primary_zh', 'United Kingdom', 'Abstraction: UK Trade Remedies Authority (TRA) safeguard & Secretary of State Economic Interest Test mapped onto administrative tariff track'),
    'uk_steel_safeguard_2021_en_demo': ('EVT_UK_STEEL_2021', 'english_twin', 'United Kingdom', 'Full English twin of EVT_UK_STEEL_2021'),

    'china_australia_barley_wine_2020': ('EVT_CN_AU_TARIFF_2020', 'primary_zh', 'China', 'Abstraction: China MOFCOM Trade Remedy Bureau AD/CVD investigation mapped onto administrative tariff track'),
    'china_australia_tariffs_2020_en_demo': ('EVT_CN_AU_TARIFF_2020', 'english_twin', 'China', 'Full English twin of EVT_CN_AU_TARIFF_2020'),

    'indonesia_nickel_export_ban_2020': ('EVT_ID_NICKEL_2020', 'primary_zh', 'Indonesia', 'Abstraction: Indonesia Ministry of Energy & Mineral Resources (ESDM) raw-ore export ban mapped onto confidential export-control track'),
    'indonesia_nickel_ban_2020_en_demo': ('EVT_ID_NICKEL_2020', 'english_twin', 'Indonesia', 'Full English twin of EVT_ID_NICKEL_2020'),

    'japan_korea_semiconductor_export_2019': ('EVT_JP_KR_SEMI_2019', 'primary_zh', 'Japan', 'Abstraction: Japan METI Foreign Exchange and Foreign Trade Act export licensing revision mapped onto confidential export-control track'),
    'japan_korea_semi_controls_2019_en_demo': ('EVT_JP_KR_SEMI_2019', 'english_twin', 'Japan', 'Full English twin of EVT_JP_KR_SEMI_2019'),

    'india_solar_safeguard_duty_2018': ('EVT_IN_SOLAR_2018', 'primary_zh', 'India', 'Abstraction: India DGTR safeguard investigation & Ministry of Finance duty notification mapped onto administrative tariff track'),
    'india_solar_safeguard_2018_en_demo': ('EVT_IN_SOLAR_2018', 'english_twin', 'India', 'Full English twin of EVT_IN_SOLAR_2018'),

    'eu_us_rebalancing_tariffs_2018': ('EVT_EU_US_REBAL_2018', 'primary_zh', 'European Union', 'Abstraction: EU Implementing Regulation rebalancing tariffs mapped onto administrative tariff track'),
    'eu_us_rebalancing_2018_en_demo': ('EVT_EU_US_REBAL_2018', 'english_twin', 'European Union', 'Full English twin of EVT_EU_US_REBAL_2018'),

    # ZH-only historical events
    'section301_2024_ev_battery': ('EVT_US_301_2024', 'primary_zh', 'United States', 'Direct match: U.S. USTR Section 301 four-year statutory review'),
    'semiconductor_export_control_2022': ('EVT_US_BIS_OCT7_2022', 'primary_zh', 'United States', 'Direct match: U.S. BIS Oct. 2022 semiconductor export control interim final rule'),
    'russia_pntr_revocation_2022': ('EVT_US_HR7108_PNTR_2022', 'primary_zh', 'United States', 'Direct match: U.S. bicameral Congress bill (H.R. 7108 / Pub. L. 117-110)'),
    'russia_export_control_2022': ('EVT_US_BIS_RUSSIA_2022', 'primary_zh', 'United States', 'Direct match: U.S. BIS Russia/Belarus export control rule'),
    'congress_trade_bill_demo': ('EVT_US_PL11778_UFLPA_2021', 'primary_zh', 'United States', 'Simplified 5-step teaching demo based on U.S. Congress bill (Pub. L. 117-78)'),
    'smic_entity_list_2020': ('EVT_US_BIS_SMIC_2020', 'primary_zh', 'United States', 'Direct match: U.S. BIS/ERC Entity List addition of SMIC'),
    'huawei_fdpr_2020': ('EVT_US_BIS_FDPR_2020', 'primary_zh', 'United States', 'Direct match: U.S. BIS Foreign Direct Product Rule amendment'),
    'section301_france_dst_2019': ('EVT_US_301_FR_DST_2019', 'primary_zh', 'United States', 'Direct match: U.S. USTR Section 301 investigation on France Digital Services Tax'),
    'section301_eu_airbus_2019': ('EVT_US_301_EU_AIRBUS_2019', 'primary_zh', 'United States', 'Direct match: U.S. USTR Section 301 WTO-authorized large civil aircraft tariffs'),
    'gsp_revocation_india_2019': ('EVT_US_GSP_INDIA_2019', 'primary_zh', 'United States', 'Abstraction: U.S. USTR GSP eligibility review & Presidential Proclamation mapped onto administrative tariff track'),
    'section232_autos_2019': ('EVT_US_232_AUTOS_2019', 'primary_zh', 'United States', 'Abstraction: U.S. Commerce Section 232 national-security auto investigation mapped onto administrative tariff track'),
    'zte_denial_order_2018': ('EVT_US_BIS_ZTE_2018', 'primary_zh', 'United States', 'Abstraction: U.S. BIS Export Privileges Denial Order activation & settlement mapped onto export-control track'),
    'section232_steel_aluminum_2018': ('EVT_US_232_STEEL_2018', 'primary_zh', 'United States', 'Abstraction: U.S. Commerce Section 232 steel/aluminum investigation mapped onto administrative tariff track'),
    'section201_solar_washers_2018': ('EVT_US_201_SOLAR_2018', 'primary_zh', 'United States', 'Abstraction: U.S. USITC Section 201 global safeguard investigation mapped onto administrative tariff track'),
    'caatsa_sanctions_bill_2017': ('EVT_US_CAATSA_2017', 'primary_zh', 'United States', 'Direct match: U.S. bicameral Congress bill (CAATSA / Pub. L. 115-44)'),
    'magnitsky_pntr_act_2012': ('EVT_US_MAGNITSKY_2012', 'primary_zh', 'United States', 'Direct match: U.S. bicameral Congress bill (Pub. L. 112-208)'),
    'section421_china_tires_2009': ('EVT_US_421_TIRES_2009', 'primary_zh', 'United States', 'Abstraction: U.S. USITC Section 421 China-specific safeguard mapped onto administrative tariff track'),
}

# Frozen 9-case empirical evaluation panel (3 per statutory track, 5 initiating jurisdictions)
CORE_EVAL_CASES = {
    'section301_2018_en_demo',
    'eu_china_ev_tariffs_2024_en_demo',
    'canada_china_ev_surtax_2024_en_demo',
    'entity_list_huawei_2019_en_demo',
    'japan_korea_semi_controls_2019_en_demo',
    'china_critical_minerals_2023_en_demo',
    'congress_uranium_2024_en_demo',
    'eu_anti_coercion_bill_2023_en_demo',
    'russia_pntr_revocation_2022',
}
TWIN_EVAL_CASES = {
    'section301_2018_strict_cutoff',
    'tariff_anonymized_eval',
    'entity_list_huawei_2019_strict_cutoff',
    'entity_list_anonymized_eval',
}


def main() -> None:
    metas = list_v2_cases()
    rows = []
    seen_events: set[str] = set()
    unique_by_track: dict[str, set[str]] = {}
    unique_d6_by_event: dict[str, int] = {}
    unique_jurisdictions: set[str] = set()
    variant_counts: dict[str, int] = {}

    for meta in metas:
        cid = meta['case_id']
        if cid not in EVENT_MAP:
            raise KeyError(f'Missing EVENT_MAP entry for {cid}')
        event_id, variant_type, jurisdiction, inst_note = EVENT_MAP[cid]
        case = load_v2_case(cid)
        hf = case.get('history_file') or ''
        hdata = json.loads((SYS_ROOT / hf).read_text(encoding='utf-8')) if (hf and (SYS_ROOT / hf).is_file()) else {}
        d6_prods = hdata.get('products') or {}
        d6_source = hdata.get('source') or ''
        d6_locators = '; '.join(sorted({str(v.get('source_locator', '')) for v in d6_prods.values() if v.get('source_locator')}))
        fact_sources = '; '.join(f"{f['id']}({f.get('public_date','')})" for f in case.get('facts', []))
        eval_role = 'core_9_panel' if cid in CORE_EVAL_CASES else ('twin_probe_expD' if cid in TWIN_EVAL_CASES else 'catalog_only')

        seen_events.add(event_id)
        unique_by_track.setdefault(case['tool_id'], set()).add(event_id)
        if variant_type == 'primary_zh':
            unique_d6_by_event[event_id] = len(d6_prods)
            unique_jurisdictions.add(jurisdiction)
        variant_counts[variant_type] = variant_counts.get(variant_type, 0) + 1

        rows.append({
            'case_id': cid,
            'event_id': event_id,
            'variant_type': variant_type,
            'language': case.get('language', 'zh'),
            'anonymized': bool(case.get('anonymized', False)),
            'tool_id': case['tool_id'],
            'simulation_mode': case['simulation_mode'],
            'initiating_jurisdiction': jurisdiction,
            'initial_cutoff': str(case.get('initial_cutoff', ''))[:10],
            'actors': len(case.get('actors', [])),
            'steps': len(case.get('workflow_plan', [])),
            'branch_after_index': case.get('branch_after_index', 0),
            'items': len(case.get('products', [])),
            'facts_count': len(case.get('facts', [])),
            'settings_count': len(case.get('settings', [])),
            'd6_items': len(d6_prods),
            'd6_source': d6_source,
            'd6_locators': d6_locators,
            'fact_dates': fact_sources,
            'institutional_mapping_note': inst_note,
            'eval_role': eval_role,
        })

    parent_sub = PROJECT_ROOT / '论文投稿_COLING2027_Demo'
    env_out = os.environ.get('TRADEWARSIM_MANIFEST_OUT')
    if env_out:
        out_targets = [Path(env_out).expanduser().resolve()]
    elif parent_sub.is_dir():
        out_targets = [parent_sub / 'CASE_MANIFEST.csv', SYS_ROOT / 'eval_artifacts' / 'CASE_MANIFEST.csv']
    else:
        out_targets = [SYS_ROOT / 'eval_artifacts' / 'CASE_MANIFEST.csv']

    fieldnames = list(rows[0].keys())
    for out_csv in out_targets:
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        with out_csv.open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        print(f'Wrote {len(rows)} rows to {out_csv}')
    print(f'Total catalog entries: {len(rows)}')
    print(f'Variant breakdown: {variant_counts}')
    print(f'Unique historical events: {len(seen_events)}')
    print(f'Unique events by track: { {k: len(v) for k, v in unique_by_track.items()} }')
    print(f'Unique initiating jurisdictions ({len(unique_jurisdictions)}): {sorted(unique_jurisdictions)}')
    print(f'Deduplicated D6 item records (across {len(unique_d6_by_event)} unique events): {sum(unique_d6_by_event.values())}')
    for track, evts in unique_by_track.items():
        d6_sum = sum(unique_d6_by_event[e] for e in evts)
        en_cnt = sum(1 for r in rows if r['tool_id'] == track and r['language'] == 'en')
        print(f'  Track {track}: {len(evts)} unique events, {en_cnt} EN twins, {d6_sum} unique D6 items')


if __name__ == '__main__':
    main()
