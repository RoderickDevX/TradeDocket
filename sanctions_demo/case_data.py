"""第二阶段资料和初始状态准备；不生成行为，不推进程序，不调用模型。"""
from copy import deepcopy
from datetime import date, datetime
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
CASE_PATH = ROOT / 'data' / '301_2018' / 'runtime_case.json'
CATALOG_PATH = ROOT / 'data' / '301_2018' / 'source_catalog.json'
ACTORS = {'tcl', 'best_buy', 'mindray', 'solarworld', 'committee', 'ustr'}
PRODUCTS = {'8528.72.64', '9018.12.00', '8458.11.00'}
TOP_FIELDS = {'schema_version', 'case_id', 'title', 'mode', 'initial_cutoff', 'cutoff_note',
              'products', 'facts', 'settings', 'actors', 'demo_rules', 'conditions'}


class CaseDataError(ValueError):
    pass


def require(ok, text):
    if not ok:
        raise CaseDataError(text)


def validate_case(case):
    require(isinstance(case, dict) and set(case) == TOP_FIELDS, '运行资料出现未知或缺失的顶层字段')
    try:
        cutoff = datetime.fromisoformat(case['initial_cutoff']).date()
        require(len(case['actors']) == 6 and {a['id'] for a in case['actors']} == ACTORS, '主体须为确认的六角色')
        require(len(case['products']) == 3 and {p['hts'] for p in case['products']} == PRODUCTS, '产品须为确认的三个税目')
        require(all(p['category'] == 'official_fact' and p['proposed_additional_rate_pct'] == 25 for p in case['products']), '提案样例或税率有误')
        ids = [item['id'] for item in case['facts'] + case['settings']]
        require(len(ids) == len(set(ids)), '资料编号重复')
        require(all(f['category'] == 'official_fact' and date.fromisoformat(f['public_date']) <= cutoff for f in case['facts']), '官方事实类别或公开日期不符合起点')
        require(all(s['category'] == 'teaching_setting' and s['owner'] in ACTORS - {'committee', 'ustr'} for s in case['settings']), '企业设定类别或归属有误')
        settings = {s['id']: s for s in case['settings']}
        for a in case['actors']:
            require(set(a['setting_ids']) <= set(settings), '主体引用了不存在的设定')
            require(set(a['product_scope']) <= PRODUCTS, '主体产品范围包含未核对税目')
            require(a['policy_update_authority'] is (a['id'] == 'ustr'), '政策更新权限分配有误')
            if a['id'] not in {'committee', 'ustr'}:
                require(len(a['setting_ids']) == 1 and all(settings[s]['owner'] == a['id'] for s in a['setting_ids']), '企业首次输入不能包含其他企业设定')
        require(set(case['conditions']) == {'baseline', 'domestic_cost_review'}, '审查条件有误')
    except (KeyError, TypeError, ValueError) as e:
        if isinstance(e, CaseDataError):
            raise
        raise CaseDataError('资料结构或日期格式不完整') from None


def load_case():
    # 固定读取经过整理的运行正文，不遍历资料目录或读取整份案例文案。
    with CASE_PATH.open(encoding='utf-8') as f:
        case = json.load(f)
    validate_case(case)
    return case


def fingerprint(case):
    return hashlib.sha256(json.dumps(case, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def initial_state(case, condition='baseline'):
    validate_case(case)
    require(condition in case['conditions'], '未知审查条件')
    return {
        'schema_version': '1.0', 'case_id': case['case_id'], 'case_fingerprint': fingerprint(case),
        'condition': condition, 'stage': 'proposal_ready', 'stage_label': '拟议措施 已载入 尚未推演',
        'run_id': None, 'started_at': None, 'model_configuration': None,
        'run_started': False, 'current_actor': None, 'runtime_status': 'ready',
        'products': {p['hts']: {'label': p['label'], 'status': 'proposed',
                              'additional_rate_pct': p['proposed_additional_rate_pct'],
                              'committee_recommendation': None, 'ustr_decision': None,
                              'effective_date': None, 'collecting_duty': False} for p in case['products']},
        'opinions': [], 'questions': [], 'responses': [], 'rebuttals': [],
        'reviews': [], 'decisions': [], 'out_of_scope_requests': [], 'action_log': [], 'errors': [],
        'actor_memories': {a['id']: [] for a in case['actors']},
        'common_opinion_snapshot': None, 'locked': False, 'history_opened': False, 'model_calls': 0,
    }


def actor_packet(case, actor_id, condition='baseline'):
    validate_case(case)
    require(actor_id in ACTORS, '未知主体')
    require(condition in case['conditions'], '未知审查条件')
    actor = next(a for a in case['actors'] if a['id'] == actor_id)
    # 显式选择模型可见字段；整理者定位、原文URL、证词日期和文件路径不带入。
    material_fields = ('id', 'category', 'label', 'text')
    material = [{k: item[k] for k in material_fields} for item in case['facts']]
    material.extend({k: s[k] for k in material_fields} for s in case['settings'] if s['id'] in actor['setting_ids'])
    packet = {
        'case': {k: case[k] for k in ('case_id', 'title', 'mode', 'initial_cutoff', 'cutoff_note')},
        'actor': {k: deepcopy(actor[k]) for k in ('id', 'label', 'function', 'concerns', 'allowed_actions', 'policy_update_authority', 'product_scope')},
        'proposal_products': [{k: p[k] for k in ('hts', 'label', 'origin', 'proposed_additional_rate_pct')} for p in case['products']],
        'materials': material, 'demo_rules': deepcopy(case['demo_rules']),
        'public_actions': [], 'own_memory': [], 'stage': 'proposal_ready',
        'task_status': '尚未分配生成任务，本文件仅为初始资料预览',
    }
    if actor_id == 'committee':
        packet['committee_review_instruction'] = case['conditions'][condition]['committee_instruction']
    if 'out_of_scope_request' in actor:
        packet['actor']['out_of_scope_request'] = actor['out_of_scope_request']
    return packet


def prepare():
    case = load_case()
    with CATALOG_PATH.open(encoding='utf-8') as f:
        catalog = json.load(f)
    for item in case['facts'] + case['settings'] + case['products']:
        require(item['review_ref'] in catalog['locators'], '资料缺少审阅定位')
    project = ROOT.parent
    for source in catalog['sources'].values():
        require((project / source['local_path']).is_file(), '原始证据文件不存在')
    out = ROOT / 'records' / 'preparation_301_2018'
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    def save(name, value):
        (out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        files[name] = hashlib.sha256((out / name).read_bytes()).hexdigest()
    save('initial_state.json', initial_state(case))
    for actor in case['actors']:
        save(actor['id'] + '_input.json', actor_packet(case, actor['id']))
    save('committee_cost_review_input.json', actor_packet(case, 'committee', 'domestic_cost_review'))
    # 审阅manifest与主体资料分离，既不读取历史答案，也不纳入未来主体输入。
    manifest = dict(date='2026-10-09', case_fingerprint=fingerprint(case), actors=6,
                    products=3, initial_state_only=True, model_calls=0, files=files,
                    boundary='主体资料不含整理者原文定位或历史答案；尚无Agent生成或状态推进',
                    source_locations_checked=True)
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return out
