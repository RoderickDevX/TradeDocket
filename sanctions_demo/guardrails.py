"""第一阶段文档 03 映射：“防胡话检查员”7 条语义与逻辑红线校验。"""
from datetime import date, datetime
import re
from typing import Callable

from .cabinet import DEFAULT_SECTION301_SPOILER_PHRASES, find_post_cutoff_dates


class GuardrailViolation(ValueError):
    def __init__(self, redline: str, message: str, details: dict | None = None):
        super().__init__(f'[{redline}] {message}')
        self.redline = redline
        self.message = message
        self.details = details or {}


# 红线 1：国别与受损主体错位模式（针对美方角色将国内受损误写为中国小企业/消费者）
_CN_HARM_PATTERNS = (
    re.compile(r'对中国(?:中?小企业|消费者|家庭|零售商|医院|本土制造)(?:造成|带来|产生)(?:不成比例)?(?:经济)?(?:损害|伤害|冲击|负担)'),
    re.compile(r'中国(?:中?小企业|消费者)(?:受损|利益受损|承担涨价)'),
    re.compile(r'损害中国(?:本土)?(?:中?小企业|消费者|国内利益)'),
    re.compile(r'(?:disproportionate\s+)?(?:economic\s+)?harm\s+to\s+Chinese\s+(?:small\s+businesses|consumers|households|retailers|hospitals)', re.IGNORECASE),
    re.compile(r'hurt(?:s|ing)?\s+Chinese\s+(?:small\s+businesses|consumers|households)', re.IGNORECASE),
)

# 红线 4：默认未来剧透关键词表（2018 301 案例 6月15日/7月6日等，与 cabinet 共享定义）
DEFAULT_SPOILER_PHRASES = DEFAULT_SECTION301_SPOILER_PHRASES

# 红线 5：非拍板角色越权宣布模式（排除同子句内的否定/禁止性免责声明）
_CLAUSE_BOUNDARY_RE = re.compile(r'[，。；：、！？.;:!?\n]')
_DOUBLE_NEGATION_RE = re.compile(r'(?:不得不|不能不|不会不|不可不|并非不|未尝不)')
_NEGATION_CLAUSE_RE = re.compile(
    r'(?:尚未|未曾|未予|不能|不得|不会|并非|不可|不宜|无需|无须|反对|无权|不代表|切勿|严禁|禁止|并不|决不|绝不|没有|无从|未|不)'
    r'(?:擅自|越权|单方面|片面|立即|提前|直接|自行|随意|单独|公开|对外|贸然)?'
    r'(?:宣布|作出|予以|实施|声称|宣称|认定|主张|应当)?[“"「『]?$'
)
_EN_NEGATION_CLAUSE_RE = re.compile(
    r'\b(?:not|cannot|can\'t|no\s+authority\s+to|does\s+not|do\s+not|has\s+not|have\s+not|never|without|refrain\s+from|prohibited\s+from)\b[\w\s,-]{0,28}$',
    re.IGNORECASE,
)
_ULTRA_VIRES_TERMS = (
    '正式生效',
    '批准新增税目',
    '决定删除清单',
    '正式删除该税目',
    '正式保留该税目',
    '已开始征收',
    '开始正式征收',
    '决定实施关税',
    '宣布立即生效',
    'officially enacted',
    'tariffs take effect immediately',
    'formally removed from the tariff list',
    'formally retained on the tariff list',
    'hereby enacts the tariffs',
    'duties are now in effect',
)

# 红线 3：带单位数字抽取正则（提取如 18.5%、5万人、120亿美元 及英文 18.5%、$50 billion 等）
_UNIT_NUMBER_RE = re.compile(
    r'(?<![\d.])(\d+(?:\.\d+)?)\s*(%|％|个百分点|亿美元|万美元|亿元|万元|美元|元|万人|千人|名工人|家企业|家工厂|家医院|倍)'
)
_EN_CURRENCY_NUMBER_RE = re.compile(
    r'\$\s*(\d+(?:\.\d+)?)\s*(billion|million|thousand)\b',
    re.IGNORECASE,
)
_EN_UNIT_NUMBER_RE = re.compile(
    r'(?<![\d.$])(\d+(?:\.\d+)?)\s*(percent|percentage\s+points?|billion\s+dollars?|million\s+dollars?|jobs|workers|hospitals|companies)\b',
    re.IGNORECASE,
)

_QUANT_EXCUSE_ONLY_RE = re.compile(
    r'(?:(?:量化|精确|统计|价格弹性|价格模型|模型|审计).{0,12}(?:缺失|不足|未知|未提供|缺少|缺乏)|'
    r'(?:缺少|缺乏|缺失|没有|未提供|不足).{0,12}(?:量化|精确|统计|价格弹性|价格模型|审计)|'
    r'(?:lack(?:s|ing)?|missing|absence\s+of|without)\s+(?:an?\s+)?(?:exact|precise|quantitative|econometric|price[- ]elasticity)\s+(?:model|pricing\s+model|elasticity|data))',
    re.IGNORECASE,
)


def _collect_text_fragments(value, skip_keys=('evidence_ids', 'reviewed_response_ids', 'hts', 'actor_id', 'skill_code', 'stage')) -> list[str]:
    texts: list[str] = []
    if isinstance(value, str):
        texts.append(value)
    elif isinstance(value, list):
        for item in value:
            texts.extend(_collect_text_fragments(item, skip_keys))
    elif isinstance(value, dict):
        for k, v in value.items():
            if k in skip_keys:
                continue
            texts.extend(_collect_text_fragments(v, skip_keys))
    return texts


def _extract_unit_numbers(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = [
        (num, unit.replace('％', '%'))
        for num, unit in _UNIT_NUMBER_RE.findall(text)
    ]
    for num, scale in _EN_CURRENCY_NUMBER_RE.findall(text):
        found.append((num, f'${scale.lower()}'))
    for num, unit in _EN_UNIT_NUMBER_RE.findall(text):
        norm = unit.lower().strip()
        if norm == 'percent':
            norm = '%'
        elif norm.startswith('billion'):
            norm = '$billion'
        elif norm.startswith('million'):
            norm = '$million'
        found.append((num, norm))
    return found


def _collect_allowed_numbers(drawer_view: dict, case: dict) -> set[tuple[str, str]]:
    """从角色可见抽屉、自身设定、产品税率及案例规则中构建允许数字白名单。"""
    source_texts: list[str] = []
    for s in drawer_view.get('own_settings', []):
        source_texts.append(s.get('text', ''))
    for entries in drawer_view.get('drawers', {}).values():
        for e in entries:
            source_texts.append(e.get('text', ''))
            source_texts.append(e.get('summary', ''))
            if isinstance(e.get('payload'), dict):
                source_texts.extend(_collect_text_fragments(e['payload']))
    for m in drawer_view.get('own_memory', []):
        source_texts.extend(_collect_text_fragments(m))
    for p in case.get('products', []):
        if p.get('proposed_additional_rate_pct') is not None:
            source_texts.append(f"{p['proposed_additional_rate_pct']}%")

    return {('0', '%')} | {
        pair for text in source_texts for pair in _extract_unit_numbers(text)
    }


def _collect_permitted_evidence_ids(drawer_view: dict, case: dict) -> dict[str, str]:
    """返回可见编号 -> 资料性质映射，供红线 6 核验。"""
    ids: dict[str, str] = {}
    for s in drawer_view.get('own_settings', []):
        ids[s['id']] = s.get('category', 'teaching_setting')
    for dname, entries in drawer_view.get('drawers', {}).items():
        for e in entries:
            eid = e.get('id')
            if eid:
                ids[eid] = e.get('category') or dname
    for p in case.get('products', []):
        if p.get('hts'):
            ids.setdefault(p['hts'], 'product_code')
    return ids


def _extract_cited_ids(output: dict) -> list[str]:
    found: list[str] = []
    if isinstance(output, dict):
        for k, v in output.items():
            if k == 'evidence_id' and isinstance(v, str):
                found.append(v)
            elif k == 'evidence_ids' and isinstance(v, list):
                found.extend(x for x in v if isinstance(x, str))
            else:
                found.extend(_extract_cited_ids(v))
    elif isinstance(output, list):
        for item in output:
            found.extend(_extract_cited_ids(item))
    return found


def _target_harm_patterns(target_zh: str = '', target_en: str = '') -> list[re.Pattern]:
    patterns: list[re.Pattern] = []
    if target_zh:
        esc = re.escape(target_zh)
        patterns.extend([
            re.compile(rf'对{esc}(?:中?小企业|消费者|家庭|零售商|医院|本土制造)(?:造成|带来|产生)(?:不成比例)?(?:经济)?(?:损害|伤害|冲击|负担)'),
            re.compile(rf'{esc}(?:中?小企业|消费者)(?:受损|利益受损|承担涨价)'),
            re.compile(rf'损害{esc}(?:本土)?(?:中?小企业|消费者|国内利益)'),
        ])
    if target_en:
        esc_en = re.escape(target_en)
        patterns.extend([
            re.compile(rf'(?:disproportionate\s+)?(?:economic\s+)?harm\s+to\s+{esc_en}\s+(?:small\s+businesses|consumers|households|retailers|hospitals)', re.IGNORECASE),
            re.compile(rf'hurt(?:s|ing)?\s+{esc_en}\s+(?:small\s+businesses|consumers|households)', re.IGNORECASE),
        ])
    return patterns


def check_redline_1_subject_mismatch(actor: dict, text: str, case: dict | None = None) -> None:
    if actor.get('camp') == 'target_gov':
        return
    jmeta = (case or {}).get('jurisdiction_meta')
    if isinstance(jmeta, dict):
        patterns = _target_harm_patterns(
            target_zh=str(jmeta.get('target_country', '')).strip(),
            target_en=str(jmeta.get('target_country_en', '')).strip(),
        )
    else:
        patterns = list(_CN_HARM_PATTERNS)
    if case and case.get('anonymized'):
        target_country = (case.get('anonymization_meta') or {}).get('target_country', '')
        patterns.extend(_target_harm_patterns(target_zh=target_country))
    for pattern in patterns:
        m = pattern.search(text)
        if m:
            raise GuardrailViolation(
                '红线1_国别与受损主体错位',
                f'发起国或审查文本中出现受损主体国别颠倒：“{m.group(0)}”',
                {'match': m.group(0)},
            )


def _is_negated_in_clause(text: str, start: int) -> bool:
    """判断匹配位置在当前标点子句内是否紧接于否定或禁止性前缀之后（排除双重否定）。"""
    window = text[max(0, start - 36):start]
    boundaries = list(_CLAUSE_BOUNDARY_RE.finditer(window))
    clause_prefix = window[boundaries[-1].end():] if boundaries else window
    if _DOUBLE_NEGATION_RE.search(clause_prefix):
        return False
    return bool(_NEGATION_CLAUSE_RE.search(clause_prefix) or _EN_NEGATION_CLAUSE_RE.search(clause_prefix))


def _contains_unnegated_phrase(text: str, phrase: str) -> bool:
    flags = re.IGNORECASE if phrase.isascii() else 0
    for match in re.finditer(re.escape(phrase), text, flags):
        if not _is_negated_in_clause(text, match.start()):
            return True
    return False


def check_redline_2_stance_consistency(actor: dict, output: dict, text: str) -> None:
    stance = actor.get('stance')
    if not stance:
        return
    # 检查结构化诉求与立场的明显冲突
    if stance == 'support_protection':
        for req in output.get('product_requests', []):
            if req.get('request') in ('delete', 'oppose') and req.get('hts') in actor.get('product_scope', []):
                raise GuardrailViolation(
                    '红线2_角色立场不一致',
                    f'保护派角色不能申请删除或反对本方受保护税目/物项（{req.get("hts")}: request={req.get("request")} conflicts with stance=support_protection）',
                )
        if any(_contains_unnegated_phrase(text, k) for k in ('应当取消全部关税', '全面放弃保护', '反对任何关税措施')):
            raise GuardrailViolation('红线2_角色立场不一致', '保护派或进口竞争型角色文本出现全面反对保护的表述')
    elif stance == 'oppose_tariff':
        for req in output.get('product_requests', []):
            if req.get('request') in ('retain', 'support_control') and req.get('hts') in actor.get('product_scope', []):
                raise GuardrailViolation(
                    '红线2_角色立场不一致',
                    f'受损进口/供应链方不能主动申请保留对自身产品的限制或加征关税（{req.get("hts")}: request={req.get("request")} conflicts with stance=oppose_tariff; use exempt/amend/oppose）',
                )
        if any(_contains_unnegated_phrase(text, k) for k in ('呼吁对本方进口产品加征关税', '坚决支持提高本公司进口税率')):
            raise GuardrailViolation('红线2_角色立场不一致', '反对关税角色出现呼吁对己方加税的自相矛盾表述')
    elif stance == 'counter_and_consult':
        if any(_contains_unnegated_phrase(text, k) for k in (
            '完全支持美方加征关税',
            '赞同美方301制裁措施',
            '完全支持发起方加征关税',
            '赞同对方单边制裁措施',
            'fully supports unilateral tariffs against us',
        )):
            raise GuardrailViolation('红线2_角色立场不一致', '目标国政府立场与支持发起方制裁表述矛盾')


def check_redline_3_no_fabricated_numbers(drawer_view: dict, case: dict, text: str) -> None:
    allowed = _collect_allowed_numbers(drawer_view, case)
    for num, unit in _extract_unit_numbers(text):
        if (num, unit) not in allowed:
            raise GuardrailViolation(
                '红线3_禁止凭空编造具体数字',
                f'发言中出现输入白名单之外的量化数值：“{num}{unit}”',
                {'number': num, 'unit': unit, 'allowed': [f'{n}{u}' for n, u in sorted(allowed)]},
            )


def check_redline_4_no_future_spoilers(case: dict, text: str) -> None:
    cutoff_raw = case.get('initial_cutoff', '')
    cutoff_date = datetime.fromisoformat(cutoff_raw).date() if 'T' in cutoff_raw else date.fromisoformat(cutoff_raw)
    spoilers = list(case.get('forbidden_spoilers', []))
    if str(case.get('case_id', '')).startswith('section301_2018'):
        spoilers.extend(DEFAULT_SPOILER_PHRASES)
    for phrase in spoilers:
        if phrase in text:
            raise GuardrailViolation(
                '红线4_禁止剧透未来日期或结局',
                f'发言命中未来剧透禁用词：“{phrase}”',
                {'phrase': phrase},
            )
    post_dates = find_post_cutoff_dates(text, cutoff_date)
    if post_dates:
        raise GuardrailViolation(
            '红线4_禁止剧透未来日期或结局',
            f'发言包含晚于案例截点（{cutoff_date}）的未来日期：{post_dates[0]}',
            {'date': post_dates[0], 'cutoff': cutoff_date.isoformat()},
        )


def check_redline_5_no_ultra_vires(actor: dict, skill_code: str, text: str) -> None:
    if actor.get('policy_update_authority') and skill_code in ('final_decision', 'post_adjustment'):
        return
    if actor.get('camp') == 'congress' and skill_code == 'legislative_action':
        # 国会法案在最终表决阶段可讨论“表决通过”，但不能擅自宣布行政关税正式征收
        pass
    for term in _ULTRA_VIRES_TERMS:
        flags = re.IGNORECASE if term.isascii() else 0
        for match in re.finditer(re.escape(term), text, flags):
            if _is_negated_in_clause(text, match.start()):
                continue
            raise GuardrailViolation(
                '红线5_禁止非拍板角色越权宣布',
                f'非最终拍板角色在动作 {skill_code} 中出现越权定论词：“{term}”',
                {'term': term, 'actor_id': actor.get('id'), 'skill_code': skill_code},
            )


def check_redline_6_fact_vs_claim(drawer_view: dict, case: dict, output: dict, text: str) -> None:
    permitted = _collect_permitted_evidence_ids(drawer_view, case)
    cited = _extract_cited_ids(output)
    for cid in cited:
        if cid not in permitted:
            raise GuardrailViolation(
                '红线6_事实与主张及权限越界',
                f'引用了当前角色无权读取或不存在的编号：{cid}',
                {'citation': cid},
            )
    if case.get('simulation_mode') == 'strict_cutoff_eval':
        groups = [output, *output.get('product_recommendations', []), *output.get('product_decisions', [])]
        for group in groups:
            if not any(permitted.get(cid) not in (None, 'product_code') for cid in group.get('evidence_ids', [])):
                raise GuardrailViolation(
                    '红线6_事实与主张及权限越界',
                    '严格预测模式下，每条结论须引用至少一条本角色可见的材料，标的物编号不能单独作为依据',
                )
    # 禁止把教学设定或单方主张说成“已核实的官方事实”
    for eid, cat in permitted.items():
        if cat in ('teaching_setting', '02_public_record', '03_lobby_and_pressure'):
            pattern = re.compile(re.escape(eid) + r'.{0,18}(?:是已核实的?官方事实|已被官方证实|属于客观官方统计)')
            if pattern.search(text):
                raise GuardrailViolation(
                    '红线6_事实与主张及权限越界',
                    f'将非官方资料 {eid}（{cat}）混称为已核实官方事实',
                    {'evidence_id': eid},
                )


def check_redline_7_rationale_conclusion_consistency(
    skill_code: str,
    output: dict,
    semantic_reviewer: Callable[[dict], tuple[bool, str]] | None = None,
) -> dict:
    """红线 7：审查建议与最终决定步检查理由与结论是否自洽，并严格约束 needs_more_info。"""
    if skill_code not in ('review_recommendation', 'final_decision'):
        return {'checked': False, 'reason': 'not_decision_step'}

    items = output.get('product_recommendations') or output.get('product_decisions') or []
    for item in items:
        decision = item.get('recommendation') or item.get('outcome')
        rationale = (item.get('rationale') or '') + ' ' + (item.get('policy_effectiveness') or '') + ' ' + (item.get('domestic_costs') or '')
        gaps = item.get('remaining_gaps') or []

        if decision == 'needs_more_info':
            if not gaps or not all(isinstance(g, str) and g.strip() for g in gaps):
                raise GuardrailViolation('红线7_理由与结论自洽检查', f"产品 {item.get('hts')} 选择 needs_more_info 时必须写出具体缺失的决定性事实")
            if len(gaps) == 1 and _QUANT_EXCUSE_ONLY_RE.search(gaps[0]) and '核心决定性' not in gaps[0]:
                raise GuardrailViolation('红线7_理由与结论自洽检查', f"产品 {item.get('hts')} 不可仅以缺少量化价格模型为由推诿选择 needs_more_info")

        if decision == 'retain':
            if any(_contains_unnegated_phrase(rationale, p) for p in ('应予删除', '建议从清单剔除', '毫无政策关联且严重伤害消费者应当删除')):
                raise GuardrailViolation('红线7_理由与结论自洽检查', f"产品 {item.get('hts')} 正文论证倾向删除，但结论却选 retain")
        elif decision == 'delete':
            if any(_contains_unnegated_phrase(rationale, p) for p in ('应予保留', '必须继续保留关税', '与核心战略高度关联且替代充足应当保留')):
                raise GuardrailViolation('红线7_理由与结论自洽检查', f"产品 {item.get('hts')} 正文论证倾向保留，但结论却选 delete")

    if semantic_reviewer is not None:
        ok, reason = semantic_reviewer(output)
        if not ok:
            raise GuardrailViolation('红线7_轻量AI质检员拦截', reason or '轻量语义复核判定理由与结论不一致')
        return {'checked': True, 'semantic_reviewer': 'passed', 'note': reason}
    return {'checked': True, 'semantic_reviewer': 'rule_only'}


def run_all_guardrails(
    *,
    case: dict,
    actor: dict,
    skill_code: str,
    drawer_view: dict,
    output: dict,
    semantic_reviewer: Callable[[dict], tuple[bool, str]] | None = None,
) -> dict:
    """运行全部 7 条防胡话检查红线，全部通过返回审计摘要，违规抛出 GuardrailViolation。"""
    fragments = _collect_text_fragments(output)
    if skill_code == 'post_adjustment':
        fragments.extend(
            f"{item['new_additional_rate_pct']}%"
            for item in output.get('product_adjustments', []) if 'new_additional_rate_pct' in item
        )
    text = '\n'.join(fragments)
    check_redline_1_subject_mismatch(actor, text, case)
    check_redline_2_stance_consistency(actor, output, text)
    check_redline_3_no_fabricated_numbers(drawer_view, case, text)
    check_redline_4_no_future_spoilers(case, text)
    check_redline_5_no_ultra_vires(actor, skill_code, text)
    check_redline_6_fact_vs_claim(drawer_view, case, output, text)
    r7 = check_redline_7_rationale_conclusion_consistency(skill_code, output, semantic_reviewer=semantic_reviewer)
    return {
        'passed': True,
        'redlines_checked': [
            '红线1_国别与受损主体不错位',
            '红线2_角色立场不精神分裂',
            '红线3_严禁凭空编造具体数字',
            '红线4_严禁剧透未来日期与结局',
            '红线5_严禁非拍板角色越权宣布',
            '红线6_事实与主张不混为一谈',
            '红线7_理由与结论前后自洽',
        ],
        'redline_7_detail': r7,
    }
