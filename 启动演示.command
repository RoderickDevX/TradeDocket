#!/bin/zsh
cd -- "${0:A:h}" || exit 1
if [[ ! -x .venv/bin/python ]]; then
  print '演示环境尚未安装，请查看中文演示界面使用说明。'
  read '?按回车关闭'
  exit 1
fi

# 只查找真正监听 8765 端口的服务进程（不误杀浏览器客户端连接），并按行拆成 zsh 数组
typeset -a listen_pids
listen_pids=(${(f)"$(lsof -tiTCP:8765 -sTCP:LISTEN 2>/dev/null)"})
if (( ${#listen_pids} > 0 )); then
  print "正在关闭占用 8765 端口的旧服务 (PID: ${listen_pids[*]})..."
  kill "${listen_pids[@]}" 2>/dev/null || true
  for _ in {1..10}; do
    sleep 0.3
    listen_pids=(${(f)"$(lsof -tiTCP:8765 -sTCP:LISTEN 2>/dev/null)"})
    (( ${#listen_pids} == 0 )) && break
  done
  if (( ${#listen_pids} > 0 )); then
    kill -9 "${listen_pids[@]}" 2>/dev/null || true
    sleep 0.5
  fi
fi

typeset -a config_args
config_args=()
if [[ -f ".env" ]]; then
  config_args=(--config-file ".env")
fi

print '正在启动新版贸易制裁推演沙盘 (http://127.0.0.1:8765)...'
(sleep 1.8 && open 'http://127.0.0.1:8765') &

if command -v rtk >/dev/null 2>&1; then
  rtk proxy .venv/bin/python -m sanctions_demo web "${config_args[@]}"
else
  .venv/bin/python -m sanctions_demo web "${config_args[@]}"
fi
