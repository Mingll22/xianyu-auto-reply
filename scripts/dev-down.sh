#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

# 不使用 -v，保留 MySQL、Redis、静态文件和前端 node_modules 卷。
docker compose -f docker-compose.yml -f docker-compose.dev.yml down
