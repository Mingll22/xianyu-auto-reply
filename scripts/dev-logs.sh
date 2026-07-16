#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

if [ "$#" -eq 0 ]; then
  set -- frontend backend-web websocket scheduler
fi

for service in "$@"; do
  case "$service" in
    frontend|backend-web|websocket|scheduler) ;;
    *)
      echo "不支持的服务：$service" >&2
      echo "可选：frontend backend-web websocket scheduler" >&2
      exit 2
      ;;
  esac
done

exec docker compose -f docker-compose.yml -f docker-compose.dev.yml logs -f --tail=200 "$@"
