#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"
. "$ROOT_DIR/scripts/lib/frontend-network.sh"

export COMPOSE_PROJECT_NAME=xianyu-auto-reply
export APP_GIT_SHA=$(git rev-parse --short=12 HEAD 2>/dev/null || printf unknown)

compose() {
  docker compose -f docker-compose.yml -f docker-compose.dev.yml "$@"
}

for image in xianyu-auto-reply-backend-web:latest xianyu-auto-reply-websocket:latest xianyu-auto-reply-scheduler:latest; do
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    echo "缺少本地基础镜像：$image" >&2
    echo "请先执行一次生产构建：docker compose up -d --build" >&2
    exit 1
  fi
done

compose up -d --build

frontend_port=$(compose port frontend 9000 | sed -n '1s/.*://p')
frontend_port=${frontend_port:-${FRONTEND_PORT:-9000}}

wait_for_http() {
  name=$1
  url=$2
  attempts=0
  while [ "$attempts" -lt 40 ]; do
    if curl -fsS "$url" >/dev/null 2>&1; then
      echo "$name 已就绪：$url"
      return 0
    fi
    attempts=$((attempts + 1))
    sleep 2
  done
  echo "$name 未在预期时间内就绪：$url" >&2
  return 1
}

wait_for_http "backend-web" "http://127.0.0.1:8089/health"
wait_for_http "frontend (Vite)" "http://127.0.0.1:$frontend_port/"

frontend_print_access_urls "$frontend_port"
if ! frontend_lan_self_probe_supported; then
  if frontend_wsl_firewall_rule_ready "$frontend_port"; then
    echo "局域网发布条件：frontend 全网卡监听和 WSL Hyper-V 防火墙规则已就绪"
  else
    echo "局域网发布条件：缺少 WSL Hyper-V 防火墙规则，请执行 ./docker-start.sh allow-lan $frontend_port" >&2
  fi
  echo "外部设备 HTTP 验证：NOT RUN；请使用同一局域网的另一台设备访问上方地址"
elif frontend_lan_http_ready "$frontend_port"; then
  echo "局域网状态：当前主机访问验证通过"
else
  echo "局域网状态：当前主机访问验证未通过；请检查宿主机防火墙" >&2
fi
echo "查看日志：./scripts/dev-logs.sh"
