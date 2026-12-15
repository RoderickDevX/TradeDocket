"""第一阶段文档 01 映射：四大阵营、15 张技能卡、四步通用流程与三类贸易制裁工具配置。"""
from copy import deepcopy
from dataclasses import dataclass

STAGES = (
    '01_initiate',
    '02_evaluate',
    '03_decide',
    '04_adjust',
)

STAGE_LABELS = {
    '01_initiate': '01 发起制裁',
    '02_evaluate': '02 评估与权衡',
    '03_decide': '03 拍板实施',
    '04_adjust': '04 后续调整',
}

CAMPS = {
    'interest_group': '利益集团',
    'congress': '国会两院',
    'gov_decision': '政府决策与执行端',
    'target_gov': '目标国政府',
}

INTEREST_GROUP_TYPES = {
    'domestic_protection': '① 国内生产保护类',
    'import_input': '② 进口投入依赖类',
    'import_sales': '③ 进口销售类',
    'export_dependent': '④ 出口市场依赖类',
    'tech_ip': '⑤ 技术与知识产权权益类',
    'labor_employment': '⑥ 劳动与就业类',
}

CONGRESS_TYPES = {
    'import_competing': '进口竞争型议员团体',
    'export_market': '出口市场型议员团体',
    'supply_chain': '进口供应链型议员团体',
    'import_competing_r': '进口竞争型（共和党）',
    'import_competing_d': '进口竞争型（民主党）',
    'export_market_r': '出口市场型（共和党）',
    'export_market_d': '出口市场型（民主党）',
    'supply_chain_r': '进口供应链型（共和党）',
    'supply_chain_d': '进口供应链型（民主党）',
}


@dataclass(frozen=True)
class SkillCard:
    code: str
    label: str
    camp: str
    sub_role: str | None
    allowed_stages: tuple[str, ...]
    target_drawer: str
    visibility: str
    policy_update_authority: bool = False
    only_tools: tuple[str, ...] | None = None
    description: str = ''


SKILL_CARDS: dict[str, SkillCard] = {
    # 1. 利益集团技能卡
    'submit_comment': SkillCard(
        code='submit_comment', label='正式提意见卡', camp='interest_group', sub_role=None,
        allowed_stages=('02_evaluate',), target_drawer='02_public_record', visibility='public',
        description='提交书面意见，请求保留、删除、新增或反对/支持管制，并附事实依据。',
    ),
    'hearing_response': SkillCard(
        code='hearing_response', label='听证答复卡', camp='interest_group', sub_role=None,
        allowed_stages=('02_evaluate',), target_drawer='02_public_record', visibility='public',
        description='针对审查委员会或议员质疑作补充解释或回应。',
    ),
    'targeted_lobby': SkillCard(
        code='targeted_lobby', label='找议员游说卡', camp='interest_group', sub_role=None,
        allowed_stages=('01_initiate', '02_evaluate', '04_adjust'),
        target_drawer='03_lobby_and_pressure', visibility='targeted_lobby',
        description='定向找立场相近的两院议员团体诉求，请其出面施压。',
    ),
    'request_exemption': SkillCard(
        code='request_exemption', label='申请豁免/许可卡', camp='interest_group', sub_role=None,
        allowed_stages=('04_adjust',), target_drawer='02_public_record', visibility='exemption_request',
        description='制裁落地后以缺乏替代或伤害民生/业务为由申请个案豁免或出口许可证。',
    ),
    # 2. 国会两院技能卡
    'congressional_letter': SkillCard(
        code='congressional_letter', label='发声与联名信卡', camp='congress', sub_role=None,
        allowed_stages=('01_initiate', '02_evaluate', '04_adjust'),
        target_drawer='03_lobby_and_pressure', visibility='congress_pressure',
        description='汇总本地利益集团诉求，向政府决策端发联名信施压或呼吁克制/豁免。',
    ),
    'congressional_inquiry': SkillCard(
        code='congressional_inquiry', label='听证质询卡', camp='congress', sub_role=None,
        allowed_stages=('02_evaluate',), target_drawer='02_public_record', visibility='public',
        description='公开质询行政部门对国内消费者/农民伤害及替代评估。',
    ),
    'legislative_action': SkillCard(
        code='legislative_action', label='立法提案/审议/表决卡', camp='congress', sub_role=None,
        allowed_stages=('01_initiate', '02_evaluate', '03_decide'),
        target_drawer='02_public_record', visibility='public',
        only_tools=('congress_bill',),
        description='仅限国会贸易制裁法案类：提案、委员会修改、两院表决或立法牵制。',
    ),
    # 3. 政府决策与执行端技能卡
    'initiate_action': SkillCard(
        code='initiate_action', label='发起立案/评估卡', camp='gov_decision', sub_role='initiator',
        allowed_stages=('01_initiate',), target_drawer='01_official_facts', visibility='public',
        description='公布调查公告、启动内部安全评估或发布拟议初步方案。',
    ),
    'review_question': SkillCard(
        code='review_question', label='审查提问卡', camp='gov_decision', sub_role='review_committee',
        allowed_stages=('02_evaluate',), target_drawer='02_public_record', visibility='public',
        description='挑出各方证据漏洞与矛盾，追问替代来源、真实成本与政策有效性。',
    ),
    'review_recommendation': SkillCard(
        code='review_recommendation', label='综合建议卡', camp='gov_decision', sub_role='review_committee',
        allowed_stages=('02_evaluate',), target_drawer='05_gov_internal', visibility='gov_internal',
        description='综合各方意见、两院施压与外方反制风险，向拍板端提交逐项建议（无修改权）。',
    ),
    'final_decision': SkillCard(
        code='final_decision', label='最终拍板卡', camp='gov_decision', sub_role='final_authority',
        allowed_stages=('03_decide',), target_drawer='05_gov_internal', visibility='published_decision',
        policy_update_authority=True,
        description='正式决定通过/保留、剔除/否决、附条件豁免、延缓实施或因证据重大缺口暂缓。',
    ),
    'post_adjustment': SkillCard(
        code='post_adjustment', label='后续调整卡', camp='gov_decision', sub_role='final_authority',
        allowed_stages=('04_adjust',), target_drawer='05_gov_internal', visibility='published_decision',
        policy_update_authority=True,
        description='批复或驳回豁免/许可证申请，或根据局势启动加码/谈判撤回/回跳重评。',
    ),
    # 4. 目标国政府技能卡
    'bilateral_consult': SkillCard(
        code='bilateral_consult', label='双边磋商卡', camp='target_gov', sub_role=None,
        allowed_stages=('01_initiate', '02_evaluate', '03_decide', '04_adjust'),
        target_drawer='04_foreign_signals', visibility='foreign_bilateral',
        description='提出谈判条件、局部让步或沟通诉求，尝试缓和或避免升级。',
    ),
    'public_rebuttal': SkillCard(
        code='public_rebuttal', label='公开反驳卡', camp='target_gov', sub_role=None,
        allowed_stages=('01_initiate', '02_evaluate', '03_decide'),
        target_drawer='04_foreign_signals', visibility='foreign_public',
        description='发表官方声明反驳美方指控依据或指出违背多边规则。',
    ),
    'targeted_retaliation': SkillCard(
        code='targeted_retaliation', label='精准反制卡', camp='target_gov', sub_role=None,
        allowed_stages=('02_evaluate', '03_decide', '04_adjust'),
        target_drawer='04_foreign_signals', visibility='foreign_public',
        description='公布或实施针对美方敏感产业的对等反制清单，刺激美方出口派施压。',
    ),
}


@dataclass(frozen=True)
class ToolProfile:
    tool_id: str
    label: str
    lead_branch: str
    review_body_label: str
    decision_authority_label: str
    public_hearing_in_eval: bool
    pre_announce_in_init: bool
    confidential_eval: bool
    adjustment_focus: str
    allowed_outcomes: tuple[str, ...]
    stage_notes: dict[str, str]


TOOL_PROFILES: dict[str, ToolProfile] = {
    'tariff_301': ToolProfile(
        tool_id='tariff_301',
        label='工具 1：关税类（301/232 关税）',
        lead_branch='行政主导（USTR / 商务部 / 总统）',
        review_body_label='跨部门 301 委员会',
        decision_authority_label='USTR / 总统',
        public_hearing_in_eval=True,
        pre_announce_in_init=True,
        confidential_eval=False,
        adjustment_focus='关税排除/豁免申请、双边磋商与新一轮清单调整',
        allowed_outcomes=('retain', 'delete', 'conditional_exempt', 'defer', 'needs_more_info'),
        stage_notes={
            '01_initiate': 'USTR 或商务部公告立案调查并公布拟议清单。',
            '02_evaluate': '两阶段公开听证：企业提意见、定向游说、外方反制信号、两院联名信、委员会提问与答复、综合建议。',
            '03_decide': 'USTR 审阅委员会建议、两院施压与外方反制评估，逐项作出正式保留/删除/附条件豁免等决定。',
            '04_adjust': '落地后处理关税排除申请、目标国对等反制、谈判撤回或局势大变时跳回 02 重评。',
        },
    ),
    'entity_list': ToolProfile(
        tool_id='entity_list',
        label='工具 2：实体清单 / 出口管制类（BIS + ERC）',
        lead_branch='行政保密主导（商务部 BIS + 跨部门委员会 ERC）',
        review_body_label='跨部门最终用户审查委员会（ERC）',
        decision_authority_label='美国商务部工业与安全局（BIS）',
        public_hearing_in_eval=False,
        pre_announce_in_init=False,
        confidential_eval=True,
        adjustment_focus='临时通用许可（TGL）与个案出口许可证审批、强硬派补漏加码',
        allowed_outcomes=('list_entity', 'reject_listing', 'conditional_license', 'defer', 'needs_more_info'),
        stage_notes={
            '01_initiate': '基于国家安全与外交情报内部立项，事前不公开预告。',
            '02_evaluate': '无事前公开听证；由商务/国防/国务院/能源部等 ERC 内部保密审查，企业仅可私下沟通或游说议员。',
            '03_decide': '突然公告将目标企业列入实体清单或发布出口管制规则，立即生效。',
            '04_adjust': '主战场在落地后：美方供应链企业密集申请临时通用许可/个案许可，强硬派议员施压堵漏洞。',
        },
    ),
    'congress_bill': ToolProfile(
        tool_id='congress_bill',
        label='工具 3：国会贸易制裁法案类',
        lead_branch='国会两院主导立法 + 总统签署/否决',
        review_body_label='国会相关委员会（如参院财政委员会/众院筹款委员会）',
        decision_authority_label='国会两院表决 + 总统签署（或推翻否决）',
        public_hearing_in_eval=True,
        pre_announce_in_init=True,
        confidential_eval=False,
        adjustment_focus='行政执法豁免/宽限期审批与国会后续修正案牵制',
        allowed_outcomes=('pass_and_sign', 'amend_exemptions', 'veto_or_stall', 'needs_more_info'),
        stage_notes={
            '01_initiate': '两院议员直接起草并提出贸易制裁法案。',
            '02_evaluate': '国会委员会审议、公开听证与各派利益集团游说修改法案豁免条款。',
            '03_decide': '两院表决通过并由总统签署生效（或行使否决权），行政部门制定细则。',
            '04_adjust': '行政部门审批执法豁免/宽限期，或国会后续提修正案/立法牵制。',
        },
    ),
}


def get_tool_profile(tool_id: str) -> ToolProfile:
    if tool_id not in TOOL_PROFILES:
        raise ValueError(f'未知贸易制裁工具类型：{tool_id}')
    return TOOL_PROFILES[tool_id]


def validate_skill_card_usage(tool_id: str, actor: dict, skill_code: str, stage: str) -> SkillCard:
    """校验角色是否具备使用某技能卡的阵营、阶段、工具与权限资格。"""
    profile = get_tool_profile(tool_id)
    if skill_code not in SKILL_CARDS:
        raise ValueError(f'未知技能卡：{skill_code}')
    card = SKILL_CARDS[skill_code]
    if actor.get('camp') != card.camp:
        raise ValueError(f"角色 {actor.get('id')} 所属阵营（{actor.get('camp')}）无权使用技能卡 {skill_code}")
    if card.sub_role and actor.get('sub_role') != card.sub_role:
        # 兼容 initiator 与 review_committee/final_authority 兼任声明
        allowed_subs = set(actor.get('sub_roles', [])) | ({actor.get('sub_role')} if actor.get('sub_role') else set())
        if card.sub_role not in allowed_subs:
            raise ValueError(f"角色 {actor.get('id')} 子角色不匹配技能卡 {skill_code}")
    if stage not in card.allowed_stages:
        raise ValueError(f"技能卡 {skill_code} 不允许在阶段 {stage} 使用")
    if card.only_tools and tool_id not in card.only_tools:
        raise ValueError(f"技能卡 {skill_code} 仅适用于工具 {card.only_tools}，当前工具为 {tool_id}")
    if not profile.public_hearing_in_eval and stage == '02_evaluate' and card.target_drawer == '02_public_record':
        # 实体清单等保密审查工具在 02 评估与权衡阶段无事前公开听证或公开记录质询
        raise ValueError(f'{tool_id} 在 02 评估与权衡阶段为内部保密审查，无事前公开听证，不能使用 {skill_code}')
    if card.policy_update_authority and not actor.get('policy_update_authority', False):
        raise ValueError(f"角色 {actor.get('id')} 不具备最终拍板权，禁止执行 {skill_code}")
    if 'allowed_skills' in actor and skill_code not in actor['allowed_skills']:
        raise ValueError(f"角色 {actor.get('id')} 未被配置允许使用技能卡 {skill_code}")
    _ = profile
    return card


def export_tools_catalog() -> dict:
    """供前端与文档核对的结构化工具与技能卡目录。"""
    return {
        'stages': [{'id': s, 'label': STAGE_LABELS[s]} for s in STAGES],
        'camps': deepcopy(CAMPS),
        'interest_group_types': deepcopy(INTEREST_GROUP_TYPES),
        'congress_types': deepcopy(CONGRESS_TYPES),
        'tools': {
            tid: {
                'tool_id': p.tool_id,
                'label': p.label,
                'lead_branch': p.lead_branch,
                'review_body_label': p.review_body_label,
                'decision_authority_label': p.decision_authority_label,
                'public_hearing_in_eval': p.public_hearing_in_eval,
                'pre_announce_in_init': p.pre_announce_in_init,
                'confidential_eval': p.confidential_eval,
                'adjustment_focus': p.adjustment_focus,
                'allowed_outcomes': list(p.allowed_outcomes),
                'stage_notes': deepcopy(p.stage_notes),
            }
            for tid, p in TOOL_PROFILES.items()
        },
        'skill_cards': {
            code: {
                'code': c.code,
                'label': c.label,
                'camp': c.camp,
                'sub_role': c.sub_role,
                'allowed_stages': list(c.allowed_stages),
                'target_drawer': c.target_drawer,
                'visibility': c.visibility,
                'policy_update_authority': c.policy_update_authority,
                'only_tools': list(c.only_tools) if c.only_tools else None,
                'description': c.description,
            }
            for code, c in SKILL_CARDS.items()
        },
    }
