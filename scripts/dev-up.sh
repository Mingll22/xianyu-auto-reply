#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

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
wait_for_http "frontend (Vite)" "http://127.0.0.1:${FRONTEND_PORT:-9000}/"

echo "开发前端：http://localhost:${FRONTEND_PORT:-9000}"
echo "查看日志：./scripts/dev-logs.sh"
