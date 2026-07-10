#!/usr/bin/env bash
# 闲鱼自动回复系统 - Docker 一键启动脚本
# 用法:
#   bash docker-start.sh start [prod|dev]

set -euo pipefail

WORK_DIR="$(cd "$(dirname "$0")" && pwd)"
COMPOSE_FILE="$WORK_DIR/docker-compose.yml"
DEV_COMPOSE_FILE="$WORK_DIR/docker-compose.dev.yml"
ENV_FILE="$WORK_DIR/.env"
PROJECT_NAME="xianyu-auto-reply"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

usage() {
    cat <<'EOF'
用法:
  ./docker-start.sh start [prod|dev]
  ./docker-start.sh stop [prod|dev]
  ./docker-start.sh restart [prod|dev]
  ./docker-start.sh logs [prod|dev]
  ./docker-start.sh status [prod|dev]
  ./docker-start.sh down [prod|dev]

默认执行: start prod

示例:
  ./docker-start.sh start
  ./docker-start.sh start dev

开发模式使用 docker-compose.yml 与 docker-compose.dev.yml：
  React 修改支持 HMR；Python 修改支持 reload；MySQL、Redis 不会热重载。
EOF
}

if ! command -v docker >/dev/null 2>&1; then
    echo -e "${RED}错误: Docker 未安装${NC}"
    exit 1
fi

if docker compose version >/dev/null 2>&1; then
    DC=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
    DC=(docker-compose)
else
    echo -e "${RED}错误: Docker Compose 未安装${NC}"
    exit 1
fi

DC+=(-f "$COMPOSE_FILE")
if [ -f "$ENV_FILE" ]; then
    DC+=(--env-file "$ENV_FILE")
fi

export COMPOSE_PROJECT_NAME="$PROJECT_NAME"

CMD="${1:-start}"
MODE_RAW="${2:-prod}"

if [ "$#" -gt 2 ]; then
    echo -e "${RED}错误: 参数过多${NC}"
    usage
    exit 1
fi

case "$MODE_RAW" in
    prod|production) MODE="prod" ;;
    dev|development) MODE="dev" ;;
    *)
        echo -e "${RED}未知运行模式: $MODE_RAW${NC}"
        echo "支持: prod、dev"
        exit 1
        ;;
esac

if [ "$MODE" = "dev" ]; then
    if [ ! -f "$DEV_COMPOSE_FILE" ]; then
        echo -e "${RED}错误: 未找到开发 Compose 文件: $DEV_COMPOSE_FILE${NC}"
        exit 1
    fi
    DC+=(-f "$DEV_COMPOSE_FILE")
fi

echo "=========================================="
echo "  闲鱼自动回复系统 - Docker 启动脚本"
echo "=========================================="
echo "[信息] 项目目录: $WORK_DIR"
echo "[信息] 运行模式: $([ "$MODE" = "dev" ] && echo "开发模式" || echo "生产模式")"
echo "[信息] Compose: ${DC[*]}"
echo ""

case "$CMD" in
    start|up)
        echo -e "${YELLOW}启动服务（包含构建）...${NC}"
        "${DC[@]}" up -d --build
        echo ""
        echo -e "${GREEN}服务已启动${NC}"
        if [ "$MODE" = "dev" ]; then
            echo "运行模式：开发模式"
            echo "前端：http://localhost:9000"
            echo "Backend API：http://localhost:8089"
            echo "Backend OpenAPI：http://localhost:8089/openapi.json"
            echo "提示：React 修改支持 HMR；Python 修改支持 reload；MySQL、Redis 不会热重载。"
        else
            echo "前端:        http://localhost:9000"
            echo "Backend-Web:  http://localhost:8089"
        fi
        echo "WebSocket:    http://localhost:8090"
        echo "Scheduler:    http://localhost:8091"
        echo ""
        "${DC[@]}" ps
        ;;
    restart)
        if [ "$MODE" = "dev" ]; then
            echo -e "${YELLOW}以开发 Compose 重建服务...${NC}"
            "${DC[@]}" up -d --build --force-recreate
        else
            echo -e "${YELLOW}重启服务...${NC}"
            "${DC[@]}" restart
        fi
        "${DC[@]}" ps
        ;;
    stop)
        if [ "$MODE" = "dev" ]; then
            echo -e "${YELLOW}停止并移除开发容器（保留 volumes）...${NC}"
            "${DC[@]}" down
        else
            echo -e "${YELLOW}停止服务...${NC}"
            "${DC[@]}" stop
        fi
        ;;
    logs)
        if [ "$MODE" = "dev" ]; then
            "${DC[@]}" logs -f --tail=200 frontend backend-web websocket scheduler
        else
            "${DC[@]}" logs -f --tail=100
        fi
        ;;
    status)
        "${DC[@]}" ps
        ;;
    down)
        echo -e "${YELLOW}停止并删除容器...${NC}"
        "${DC[@]}" down
        ;;
    help|-h|--help)
        usage
        ;;
    *)
        echo -e "${RED}未知命令: $CMD${NC}"
        usage
        exit 1
        ;;
esac
