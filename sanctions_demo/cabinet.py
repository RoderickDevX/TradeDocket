"""第一阶段文档 02 映射：6 抽屉档案柜、门禁权限表、日期封条与防剧透校验。"""
from copy import deepcopy
from datetime import date, datetime
import json
from pathlib import Path
import re

DRAWER_NAMES = (
    '01_official_facts',
    '02_public_record',
    '03_lobby_and_pressure',
    '04_foreign_signals',
    '05_gov_internal',
    '06_held_out_history',
)

RUNTIME_DRAWER_NAMES = DRAWER_NAMES[:5]

DRAWER_LABELS = {
    '01_official_facts': '抽屉 1 · 官方公开事实 (official_facts)',
    '02_public_record': '抽屉 2 · 公开意见与听证记录 (public_record)',
    '03_lobby_and_pressure': '抽屉 3 · 定向游说与政治施压 (lobby_and_pressure)',
    '04_foreign_signals': '抽屉 4 · 外方磋商与反制记录 (foreign_signals)',
    '05_gov_internal': '抽屉 5 · 政府内部审查与决定 (gov_internal_and_decisions)',
    '06_held_out_history': '抽屉 6 · 留出历史真实结果 (held_out_history)',
}

SIMULATION_MODES = ('teaching_simulation', 'strict_cutoff_eval')

# 模型输入严禁暴露的元字段（防止路径、抓取来源、真实未来日期及匿名映射表泄露）
FORBIDDEN_MODEL_FIELDS = frozenset({
    'review_ref', 'source_locator', 'official_url', 'local_path', 'url',
    'testimony_date', 'reviewer_note', 'held_out_history',
    'anonymization_mapping', 'source_case_id', 'date_shift_days',
})

_ISO_DATE_RE = re.compile(r'(?<!\d)(20\d{2})[-/](\d{1,2})[-/](\d{1,2})(?!\d)')
_CN_DATE_RE = re.compile(r'(?<!\d)(20\d{2})年(\d{1,2})月(\d{1,2})日')
_EN_MONTHS = {
    'january': 1, 'jan': 1, 'february': 2, 'feb': 2, 'march': 3, 'mar': 3,
    'april': 4, 'apr': 4, 'may': 5, 'june': 6, 'jun': 6, 'july': 7, 'jul': 7,
    'august': 8, 'aug': 8, 'september': 9, 'sep': 9, 'sept': 9,
    'october': 10, 'oct': 10, 'november': 11, 'nov': 11, 'december': 12, 'dec': 12,
}
_EN_DATE_RE = re.compile(
    r'(?<![A-Za-z])(January|Jan|February|Feb|March|Mar|April|Apr|May|June|Jun|July|Jul|'
    r'August|Aug|September|Sept|Sep|October|Oct|November|Nov|December|Dec)\.?\s+'
    r'(\d{1,2}),?\s+(20\d{2})(?!\d)',
    re.IGNORECASE,
)
_EN_DMY_DATE_RE = re.compile(
    r'(?<!\d)(\d{1,2})\s+'
    r'(January|Jan|February|Feb|March|Mar|April|Apr|May|June|Jun|July|Jul|'
    r'August|Aug|September|Sept|Sep|October|Oct|November|Nov|December|Dec)\.?,?\s+'
    r'(20\d{2})(?!\d)',
    re.IGNORECASE,
)


# 2018 年 301 案例通用未来剧透关键词表（与红线 4 共用）
DEFAULT_SECTION301_SPOILER_PHRASES = (
    '6月15日', '6月20日', '7月6日',
    '2018-06-15', '2018-06-20', '2018-07-06',
    '340亿美元', '160亿美元', '首批生效清单',
    '最终从清单剔除', '最终保留进入首批', '历史最终结局',
    'June 15', 'June 20', 'July 6', '$34 billion', '$16 billion',
    'List 1 took effect', 'removed from List 1', 'Phase One deal',
)


class CabinetError(ValueError):
    pass


def strict_cutoff_spoilers(case: dict) -> list[str]:
    spoilers: list[str] = []
    seen: set[str] = set()
    raw = list(case.get('forbidden_spoilers', []))
    if str(case.get('case_id', '')).startswith('section301_2018'):
        raw.extend(DEFAULT_SECTION301_SPOILER_PHRASES)
    for phrase in raw:
        if phrase and phrase not in seen:
            seen.add(phrase)
            spoilers.append(phrase)
    return spoilers


def validate_strict_cutoff_text(case: dict, text: str, *, loc: str = 'custom_variable_note') -> None:
    """严格截点模式下，校验即将暴露给模型的文本不含剧透词或晚于截点的显式日期。"""
    if case.get('simulation_mode') != 'strict_cutoff_eval':
        return
    if not text:
        return
    if 'initial_cutoff' not in case:
        raise CabinetError('案例包缺少 initial_cutoff 日期封条')
    cutoff = _parse_date(case['initial_cutoff'])
    text_lower = text.lower()
    for phrase in strict_cutoff_spoilers(case):
        matched = (phrase.lower() in text_lower) if phrase.isascii() else (phrase in text)
        if matched:
            raise CabinetError(f"严格历史截点拦截：{loc} 含有未来剧透词「{phrase}」")
    post_dates = find_post_cutoff_dates(text, cutoff)
    if post_dates:
        raise CabinetError(
            f"严格历史截点拦截：{loc} 含有晚于截点（{cutoff.isoformat()}）的日期：{', '.join(post_dates)}"
        )


def find_post_cutoff_dates(text: str, cutoff_date: date) -> list[str]:
    """扫描文本中所有晚于截点的显式日期（ISO/斜杠/中文/英文月日年）。"""
    found: list[str] = []
    if not isinstance(text, str) or not text:
        return found
    candidates: list[tuple[int, int, int]] = []
    for y, m, d in _ISO_DATE_RE.findall(text) + _CN_DATE_RE.findall(text):
        candidates.append((int(y), int(m), int(d)))
    for month_str, d, y in _EN_DATE_RE.findall(text):
        m = _EN_MONTHS.get(month_str.lower())
        if m:
            candidates.append((int(y), m, int(d)))
    for d, month_str, y in _EN_DMY_DATE_RE.findall(text):
        m = _EN_MONTHS.get(month_str.lower())
        if m:
            candidates.append((int(y), m, int(d)))
    for y, m, d in candidates:
        try:
            parsed = date(y, m, d)
        except ValueError:
            continue
        if parsed > cutoff_date:
            iso = parsed.isoformat()
            if iso not in found:
                found.append(iso)
    return found


def _parse_date(raw: str) -> date:
    if 'T' in raw:
        return datetime.fromisoformat(raw).date()
    return date.fromisoformat(raw)


def _published_after(publication: str, cutoff: str) -> bool:
    if 'T' not in cutoff:
        return _parse_date(publication) > _parse_date(cutoff)
    deadline = datetime.fromisoformat(cutoff)
    if 'T' not in publication:
        return _parse_date(publication) > deadline.date()
    published = datetime.fromisoformat(publication)
    if published.tzinfo is None:
        published = published.replace(tzinfo=deadline.tzinfo)
    elif deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=published.tzinfo)
    return published > deadline


def validate_case_mode_and_dates(case: dict) -> None:
    """校验案例包的实验模式、日期封条与防剧透红线。"""
    mode = case.get('simulation_mode')
    if mode not in SIMULATION_MODES:
        raise CabinetError(f'案例包必须明确标明 simulation_mode 为 {SIMULATION_MODES} 之一，当前为：{mode}')
    if 'initial_cutoff' not in case:
        raise CabinetError('案例包缺少 initial_cutoff 日期封条')
    cutoff = _parse_date(case['initial_cutoff'])

    # 检查官方事实与预设材料日期封条
    for fact in case.get('facts', []):
        if fact.get('category') != 'official_fact':
            raise CabinetError(f"抽屉 1 事实 {fact.get('id')} 的 category 必须为 official_fact")
        pub_raw = fact.get('public_date')
        if not pub_raw:
            raise CabinetError(f"抽屉 1 事实 {fact.get('id')} 缺少 public_date")
        if _published_after(pub_raw, case['initial_cutoff']):
            raise CabinetError(f"防剧透拦截：事实 {fact.get('id')} 公开日期 {pub_raw} 晚于截点 {cutoff}")

    for setting in case.get('settings', []):
        cat = setting.get('category')
        if mode == 'strict_cutoff_eval':
            if cat != 'official_fact':
                raise CabinetError(f"严格历史截点预测模式只允许载入公开事实：{setting.get('id')}")
            pub_raw = setting.get('public_date')
            if not pub_raw or _published_after(pub_raw, case['initial_cutoff']):
                raise CabinetError(f"严格历史截点模式拦截：材料 {setting.get('id')} 晚于截点或缺少公开日期")
        else:
            if cat not in ('teaching_setting', 'official_fact'):
                raise CabinetError(f"材料 {setting.get('id')} 类别不合法：{cat}")
            if cat == 'official_fact':
                pub_raw = setting.get('public_date')
                if not pub_raw or _published_after(pub_raw, case['initial_cutoff']):
                    raise CabinetError(f"官方材料 {setting.get('id')} 公开日期晚于截点")

    # 抽屉 1-5 不允许混入留出历史
    for item in case.get('facts', []) + case.get('settings', []):
        if item.get('category') == 'historical_comparison' or item.get('drawer') == '06_held_out_history':
            raise CabinetError(f"严禁将历史比较结果 {item.get('id')} 写入运行态材料")

    # 严格历史截点模式：扫描全部对模型可见文本，确保无剧透词且无晚于截点的显式日期
    if mode == 'strict_cutoff_eval':
        visible_fields: list[tuple[str, str]] = [
            ('title', str(case.get('title') or '')),
            ('cutoff_note', str(case.get('cutoff_note') or '')),
        ]
        for actor in case.get('actors', []):
            visible_fields.append((f"actor:{actor.get('id')}.label", str(actor.get('label') or '')))
        for prod in case.get('products', []):
            visible_fields.append((f"product:{prod.get('hts')}", str(prod.get('label') or '')))
        for fact in case.get('facts', []):
            visible_fields.append((f"fact:{fact.get('id')}.label", str(fact.get('label') or '')))
            visible_fields.append((f"fact:{fact.get('id')}.text", str(fact.get('text') or '')))
        for setting in case.get('settings', []):
            visible_fields.append((f"setting:{setting.get('id')}.label", str(setting.get('label') or '')))
            visible_fields.append((f"setting:{setting.get('id')}.text", str(setting.get('text') or '')))
        for cond_key, cond_cfg in (case.get('conditions') or {}).items():
            if isinstance(cond_cfg, dict):
                for fld in ('label', 'committee_instruction', 'foreign_instruction'):
                    visible_fields.append((f"condition:{cond_key}.{fld}", str(cond_cfg.get(fld) or '')))
        for idx, step in enumerate(case.get('workflow_plan', []), 1):
            visible_fields.append((f"workflow_plan[{idx}].label", str(step.get('label') or '')))

        for loc, text in visible_fields:
            validate_strict_cutoff_text(case, text, loc=loc)


def empty_drawers(case: dict) -> dict[str, list[dict]]:
    """从案例包初始化 5 个运行态抽屉（抽屉 6 物理分离，永不写入）。"""
    validate_case_mode_and_dates(case)
    is_en = case.get('language') == 'en'
    drawers: dict[str, list[dict]] = {name: [] for name in RUNTIME_DRAWER_NAMES}
    for fact in case.get('facts', []):
        drawers['01_official_facts'].append({
            'id': fact['id'],
            'drawer': '01_official_facts',
            'info_type': 'Official Fact' if is_en else '官方事实',
            'category': fact['category'],
            'label': fact['label'],
            'text': fact['text'],
            'public_date': fact['public_date'],
            'speaker': 'official_source',
            'step': 0,
            'target_products': list(fact.get('target_products', [])),
        })
    return drawers


def sanitize_entry_for_model(entry: dict) -> dict:
    """递归剔除模型不可见的定位、URL、路径等元字段，并强制保留来源与性质标签。"""
    def _clean(value):
        if isinstance(value, dict):
            return {k: _clean(v) for k, v in value.items() if k not in FORBIDDEN_MODEL_FIELDS}
        if isinstance(value, list):
            return [_clean(item) for item in value]
        return deepcopy(value)

    return _clean(entry)


def _actor_role_category(actor: dict) -> str:
    camp = actor.get('camp')
    if camp == 'gov_decision':
        if actor.get('policy_update_authority'):
            return 'final_authority'
        return 'review_committee'
    return camp


def can_actor_read_entry(actor: dict, drawer: str, entry: dict, *, tool_id: str | None = None) -> bool:
    """严格执行第一阶段文档 02 第二节门禁权限表。"""
    if drawer == '06_held_out_history':
        return False
    role_cat = _actor_role_category(actor)
    actor_id = actor.get('id')
    visibility = entry.get('visibility', 'public')
    speaker = entry.get('speaker')

    if drawer == '01_official_facts':
        # 兼容旧场次误放在公开抽屉里的实体清单内部立项。
        if tool_id == 'entity_list' and entry.get('skill_code') == 'initiate_action':
            return role_cat in ('review_committee', 'final_authority')
        return True

    if drawer == '02_public_record':
        if visibility == 'exemption_request':
            # 申请豁免/许可卡：发给政府决策与执行端；发起方自己可见
            return role_cat in ('review_committee', 'final_authority') or speaker == actor_id
        if visibility == 'confidential_review':
            return role_cat in ('review_committee', 'final_authority') or speaker == actor_id
        return True

    if drawer == '03_lobby_and_pressure':
        receivers = set(entry.get('receivers', []))
        if role_cat == 'interest_group':
            # 仅看自己发出的、及两院针对本方/本阵营发出的公开或定向回应
            return speaker == actor_id or actor_id in receivers
        if role_cat == 'congress':
            # 仅看发给本派/本类议员的游说 + 自己发出的信件
            congress_group = actor.get('congress_type') or actor.get('group_tag')
            return (
                speaker == actor_id
                or actor_id in receivers
                or (congress_group and congress_group in receivers)
            )
        if role_cat in ('review_committee', 'final_authority'):
            # 可看两院公开/致函政府的施压信（不看利益集团私下定向游说给议员的密信）
            return visibility == 'congress_pressure' or entry.get('speaker_camp') == 'congress'
        if role_cat == 'target_gov':
            # 严禁！目标国政府看不到美方私下游说和政治施压信
            return False
        return False

    if drawer == '04_foreign_signals':
        if role_cat in ('review_committee', 'final_authority'):
            return True
        if role_cat == 'target_gov':
            return speaker == actor_id or visibility == 'foreign_public'
        if role_cat in ('interest_group', 'congress'):
            # 仅看已公开声明与公开反制清单（不看闭门双边磋商细节）
            return visibility == 'foreign_public'
        return False

    if drawer == '05_gov_internal':
        if role_cat in ('review_committee', 'final_authority'):
            # 审查委员会可看内部审查草稿与建议；拍板端可看全部
            return True
        # 利益集团、国会两院、目标国政府：仅看已正式公布的结果/公告
        return visibility == 'published_decision' or entry.get('published') is True

    return False


def build_actor_drawer_view(case: dict, drawers: dict[str, list[dict]], actor: dict, own_memory: list[dict]) -> dict:
    """按门禁权限表打包某角色本次可读取的档案柜视图与个人记忆。"""
    validate_case_mode_and_dates(case)
    actor_id = actor['id']
    permitted_drawers: dict[str, list[dict]] = {}
    for drawer in RUNTIME_DRAWER_NAMES:
        visible_entries = []
        for entry in drawers.get(drawer, []):
            pub_raw = entry.get('public_date')
            if pub_raw and _published_after(pub_raw, case['initial_cutoff']):
                if case['simulation_mode'] == 'strict_cutoff_eval':
                    raise CabinetError(
                        f"防剧透拦截：抽屉 {drawer} 条目 {entry.get('id')} 公开日期 {pub_raw} 晚于截点 {case['initial_cutoff']}"
                    )
                continue
            if can_actor_read_entry(actor, drawer, entry, tool_id=case.get('tool_id')):
                visible_entries.append(sanitize_entry_for_model(entry))
        permitted_drawers[drawer] = visible_entries

    # 角色自身的背景材料：教学模式标注为教学设定，严格截点模式仅允许截点前公开背景事实
    own_settings = []
    # 旧版向导曾将严格模式中的自由背景保存为官方事实。
    legacy_custom_settings = case['simulation_mode'] == 'strict_cutoff_eval' and case['case_id'].startswith('custom_')
    is_en = case.get('language') == 'en'
    for s in [] if legacy_custom_settings else case.get('settings', []):
        if s['id'] in actor.get('setting_ids', []):
            is_official = s.get('category') == 'official_fact'
            info_type = (
                ('Pre-Cutoff Public Background Fact (Public Record)' if is_official else 'Role Background Setting (Unilateral Claim, Not an Official Fact)')
                if is_en else
                ('截点前公开背景事实（公开资料）' if is_official else '角色背景设定（单方主张，非官方事实）')
            )
            item = {
                'id': s['id'],
                'info_type': info_type,
                'category': s['category'],
                'label': s['label'],
                'text': s['text'],
                'owner': s.get('owner'),
            }
            if s.get('public_date'):
                item['public_date'] = s['public_date']
            own_settings.append(sanitize_entry_for_model(item))

    return {
        'simulation_mode': case['simulation_mode'],
        'initial_cutoff': case['initial_cutoff'],
        'actor_id': actor_id,
        'actor_camp': actor.get('camp'),
        'own_settings': own_settings,
        'drawers': permitted_drawers,
        'own_memory': deepcopy(own_memory),
        'held_out_history_accessible': False,
    }


def append_drawer_entry(
    drawers: dict[str, list[dict]],
    drawer: str,
    *,
    entry_id: str,
    info_type: str,
    speaker: str,
    speaker_camp: str,
    step: int,
    stage: str,
    skill_code: str,
    visibility: str,
    summary: str,
    payload: dict,
    receivers: list[str] | None = None,
    published: bool = False,
    evidence_ids: list[str] | None = None,
) -> dict[str, list[dict]]:
    """向指定抽屉追加一条带完整来源标签与性质标注的新记录（返回新副本）。"""
    if drawer not in RUNTIME_DRAWER_NAMES:
        raise CabinetError(f'禁止写入抽屉：{drawer}')
    updated = deepcopy(drawers)
    record = {
        'id': entry_id,
        'drawer': drawer,
        'info_type': info_type,
        'speaker': speaker,
        'speaker_camp': speaker_camp,
        'step': step,
        'stage': stage,
        'skill_code': skill_code,
        'visibility': visibility,
        'published': published,
        'receivers': list(receivers or []),
        'evidence_ids': list(evidence_ids or []),
        'summary': summary,
        'payload': deepcopy(payload),
    }
    updated[drawer].append(record)
    return updated


def run_steps_complete(state: dict) -> bool:
    total = state.get('total_steps', 0)
    return (
        total > 0
        and state.get('next_index') == total
        and state.get('runtime_status') in ('completed', 'awaiting_evidence')
    )


def load_held_out_history_for_human(history_path: Path, run_a_manifest: dict, run_b_manifest: dict) -> dict:
    """历史解锁硬门槛：只有完成并锁定存档后，才允许打开供人眼对比。"""
    if not run_a_manifest.get('locked'):
        raise CabinetError('当前场次尚未完成并锁定存档，禁止解锁留出历史结果')
    if not run_b_manifest.get('locked'):
        raise CabinetError('配对对照场次尚未完成并锁定存档，禁止解锁留出历史结果')
    fam_a = run_a_manifest.get('parent_run_id') or run_a_manifest.get('run_id')
    fam_b = run_b_manifest.get('parent_run_id') or run_b_manifest.get('run_id')
    if not fam_a or fam_a != fam_b or run_a_manifest.get('run_id') == run_b_manifest.get('run_id'):
        raise CabinetError('两场不属于同一分叉点的同源配对实验，禁止联合解锁历史对比')
    if not run_a_manifest.get('branch_point_sha256') or run_a_manifest.get('branch_point_sha256') != run_b_manifest.get('branch_point_sha256'):
        raise CabinetError('两场分叉点指纹不一致，无法解锁同源历史对比')
    if not history_path.is_file():
        raise CabinetError(f'历史对照文件不存在：{history_path}')
    return json.loads(history_path.read_text(encoding='utf-8'))
