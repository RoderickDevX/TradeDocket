import argparse
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo
from . import __version__
from .config import load_config, ConfigError
from .model import DeepSeekClient, ModelError


ROOT = Path(__file__).resolve().parent.parent


def stamp():
    return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')


def main():
    parser = argparse.ArgumentParser(description='经济制裁演示项目 模型连接与案例资料准备')
    parser.add_argument('command', choices=['web', 'status', 'check', 'prepare-case', 'tcl-trial', 'enterprise-trial', 'committee-trial', 'ustr-trial', 'response-trial', 'recommendation-trial', 'decision-trial', 'workflow-demo', 'workflow-console', 'save-run', 'saved-runs', 'replay-run', 'v2-cases', 'v2-runs', 'v2-start', 'v2-step', 'v2-fork', 'v2-lock', 'v2-compare'])
    parser.add_argument('--actor', choices=['tcl', 'best_buy', 'mindray', 'solarworld'], help='企业独立试跑的角色')
    parser.add_argument('--config-file', type=Path)
    parser.add_argument('--model', help='仅覆盖本项目本次运行的型号，不改写来源配置文件')
    parser.add_argument('--run-id', help='保存或回放的完整运行编号')
    parser.add_argument('--case-id', default='section301_2018_v2', help='通用 v2 案例包编号')
    parser.add_argument('--condition', default='baseline', help='通用 v2 情景条件')
    parser.add_argument('--run-b', help='同源对照第二场运行编号')
    parser.add_argument('--retry', action='store_true', help='显式重试失败步骤')
    parser.add_argument('--step', type=int, help='回放位置，0为起点')
    parser.add_argument('--host', default='127.0.0.1', help='演示页面监听地址')
    parser.add_argument('--port', type=int, default=8765, help='本地演示页面端口')
    parser.add_argument('--allowed-hosts', default='', help='允许访问的公网域名列表（逗号分隔）')
    args = parser.parse_args()
    if args.command in ('v2-cases', 'v2-runs', 'v2-compare'):
        from .engine import list_v2_cases, list_v2_runs, compare_paired_runs
        try:
            if args.command == 'v2-cases':
                print(json.dumps({'cases': list_v2_cases()}, ensure_ascii=False, indent=2)); return 0
            if args.command == 'v2-runs':
                print(json.dumps({'runs': list_v2_runs()}, ensure_ascii=False, indent=2)); return 0
            if not args.run_id or not args.run_b:
                parser.error('v2-compare 须同时指定 --run-id 与 --run-b')
            out = compare_paired_runs(ROOT / 'runs' / args.run_id, ROOT / 'runs' / args.run_b)
            print(json.dumps(out, ensure_ascii=False, indent=2)); return 0
        except (OSError, ValueError) as error:
            print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False)); return 1
    if args.command in ('v2-start', 'v2-step', 'v2-fork', 'v2-lock'):
        from .engine import GenericSimulationSession, fork_paired_run
        config_path = args.config_file or (ROOT / '.env' if (ROOT / '.env').is_file() else None)
        try:
            config = load_config(config_path)
            if args.model: config = replace(config, model=args.model.strip())
            if args.command == 'v2-start':
                s = GenericSimulationSession.create(case_id=args.case_id, condition=args.condition, config=config)
                print(json.dumps({'run_id': s.run_id, 'state': s.state}, ensure_ascii=False, indent=2)); s.close(); return 0
            if not args.run_id: parser.error(args.command + ' 须指定 --run-id')
            run_dir = ROOT / 'runs' / args.run_id
            if args.command == 'v2-fork':
                child = fork_paired_run(parent_run_dir=run_dir, new_condition=args.condition, config=config)
                print(json.dumps({'run_id': child.run_id, 'parent_run_id': args.run_id, 'condition': args.condition}, ensure_ascii=False, indent=2)); child.close(); return 0
            s = GenericSimulationSession.resume(run_dir, config=config)
            if args.command == 'v2-lock':
                man = s.lock(); print(json.dumps(man, ensure_ascii=False, indent=2)); s.close(); return 0
            st = s.advance(retry=args.retry); s.close()
            print(json.dumps({'run_id': args.run_id, 'next_index': st['next_index'], 'runtime_status': st['runtime_status']}, ensure_ascii=False, indent=2)); return 0
        except (ConfigError, OSError, ValueError) as error:
            print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False)); return 1
    if args.command == 'web':
        import uvicorn
        from .web import create_app
        cfg_file = args.config_file if (args.config_file and args.config_file.is_file()) else None
        app = create_app(cfg_file, args.model, allowed_hosts=args.allowed_hosts)
        uvicorn.run(app, host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips='127.0.0.1')
        return 0
    if args.command in ('save-run', 'saved-runs', 'replay-run'):
        try:
            from .replay import save_run, list_saved_runs, export_replay
            if args.command == 'saved-runs':
                print(json.dumps({'model_calls': 0, 'runs': list_saved_runs()}, ensure_ascii=False, indent=2)); return 0
            if not args.run_id: parser.error('保存或回放须指定--run-id')
            if args.command == 'save-run':
                path = save_run(args.run_id)
                result = {'status': 'saved', 'run_id': args.run_id, 'archive': str(path), 'model_calls': 0}
            else:
                path, result = export_replay(args.run_id, position=args.step); result['output'] = str(path/'回放入口.md')
        except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
            print(json.dumps({'status': 'failed', 'model_calls': 0, 'error': str(error)}, ensure_ascii=False)); return 1
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0
    if args.command == 'prepare-case':
        from .case_data import prepare, CaseDataError
        try:
            out = prepare()
        except (CaseDataError, OSError, ValueError) as e:
            print(json.dumps({'status': 'failed', 'stage': '运行资料和初始状态准备', 'error': str(e)}, ensure_ascii=False))
            return 1
        print(json.dumps({'status': 'success', 'stage': '运行资料和初始状态准备',
                          'output': str(out), 'model_calls': 0, 'agents_running': False}, ensure_ascii=False, indent=2))
        return 0
    config_path = args.config_file or (ROOT / '.env' if (ROOT / '.env').is_file() else None)
    if args.command in ('workflow-demo', 'workflow-console'):
        try:
            from .workflow import run_workflow, workflow_console
            config = load_config(config_path)
            if args.model: config = replace(config, model=args.model.strip())
            out, state = (run_workflow if args.command == 'workflow-demo' else workflow_console)(config)
        except (ConfigError, OSError, ValueError, ImportError) as error:
            print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False)); return 1
        print(json.dumps({'status': state['runtime_status'], 'record_directory': str(out),
                          'accepted_actions': state['next_index'], 'model_calls': state['model_calls']}, ensure_ascii=False, indent=2))
        return 1 if state['runtime_status'] == 'failed' else 0
    if args.command in ('tcl-trial', 'enterprise-trial', 'committee-trial', 'ustr-trial', 'response-trial', 'recommendation-trial', 'decision-trial'):
        from .agents import run_enterprise
        if args.command in ('enterprise-trial', 'response-trial') and args.actor is None:
            parser.error(args.command+'须指定--actor')
        if args.command == 'tcl-trial' and args.actor not in (None, 'tcl'):
            parser.error('tcl-trial不能指定其他角色')
        try:
            config = load_config(config_path)
            if args.model:
                config = replace(config, model=args.model.strip())
            if args.command == 'decision-trial':
                from .decisions import run_decision
                out, result = run_decision(config)
            elif args.command == 'recommendation-trial':
                from .recommendations import run_recommendation
                out, result = run_recommendation(config)
            elif args.command == 'response-trial':
                from .responses import run_response
                out, result = run_response(config, args.actor)
            elif args.command == 'ustr-trial':
                from .ustr import run_ustr
                out, result = run_ustr(config)
            elif args.command == 'committee-trial':
                from .committee import run_committee
                out, result = run_committee(config)
            else:
                out, result = run_enterprise(config, 'tcl' if args.command == 'tcl-trial' else args.actor)
        except (ConfigError, OSError, ValueError) as e:
            print(json.dumps({'status': 'failed', 'error': str(e)}, ensure_ascii=False))
            return 1
        print(json.dumps({'status': result['status'], 'record_directory': str(out),
                          'error': result.get('error'), 'policy_state_changed': False}, ensure_ascii=False, indent=2))
        return 0 if result['status'] == 'validated' else 1
    started = time.monotonic()
    record = dict(stage='第一阶段 建立项目与模型连接', time=stamp(),
                  version=__version__, real_model_call=False)
    try:
        config = load_config(config_path)
        if args.model:
            config = replace(config, model=args.model.strip())
        record['configuration'] = config.public()
        if args.command == 'status':
            print(json.dumps(dict(**record, ready=config.ready,
                                 next='第二阶段通用系统（工具切换/6抽屉门禁/7红线/SQLite断点续跑/同源分叉与历史对照）已就绪；可用 web 访问 /v2 或使用 v2-* 命令'), ensure_ascii=False, indent=2))
            return 0
        client = DeepSeekClient(config)
        models = client.available_models()
        record['configured_model_available'] = config.model in models
        if config.model not in models:
            raise ModelError('已配置型号不在服务提供的可用模型列表中；未切换型号或发起生成')
        record['real_model_call'] = True  # 表示已尝试生成；成功另由status说明。
        record.update(client.connection_check())
        record['status'] = 'success'
    except (ConfigError, ModelError) as e:
        record['status'] = 'failed'
        record['error'] = str(e)
    record['elapsed_seconds'] = round(time.monotonic() - started, 3)
    # 仅持久保存白名单字段。配置对象与认证头不参与序列化。
    directory = ROOT / 'records'
    directory.mkdir(exist_ok=True)
    path = directory / ('connection_' + datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S_%f') + '.json')
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(status=record['status'], model=record.get('configuration', {}).get('model'),
                         record=str(path), error=record.get('error'),
                         elapsed_seconds=record['elapsed_seconds']), ensure_ascii=False, indent=2))
    return 0 if record['status'] == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
