#!/usr/bin/env bash
# Docker runtime controller. It verifies containers before declaring a mode.
set -euo pipefail

WORK_DIR="$(cd "$(dirname "$0")" && pwd)"
BASE_COMPOSE_FILE="$WORK_DIR/docker-compose.yml"
DEV_COMPOSE_FILE="$WORK_DIR/docker-compose.dev.yml"
PROD_COMPOSE_FILE="$WORK_DIR/docker-compose.prod.yml"
ENV_FILE="$WORK_DIR/.env"
RUNTIME_DIR="$WORK_DIR/.runtime"
RUNTIME_MODE_FILE="$RUNTIME_DIR/docker-mode"
PROJECT_NAME="xianyu-auto-reply"
CORE_SERVICES=(backend-web frontend)
DEV_FULL_SERVICES=(inventory-reverse backend-web frontend websocket scheduler)
PROD_FULL_SERVICES=(backend-web frontend websocket scheduler)
. "$WORK_DIR/scripts/lib/frontend-network.sh"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

usage() {
    cat <<'EOF'
用法:
  ./docker-start.sh start [dev|prod] [core|full]
  ./docker-start.sh stop [dev|prod]
  ./docker-start.sh restart [dev|prod] <服务>
  ./docker-start.sh rebuild [dev|prod] <服务>
  ./docker-start.sh logs <服务>
  ./docker-start.sh status
  ./docker-start.sh config [dev|prod]
  ./docker-start.sh doctor [dev|prod] [core|full]
  ./docker-start.sh allow-lan [前端端口]

服务分组:
  core = mysql, redis, backend-web, frontend
  full = core + websocket, scheduler；dev 额外包含 inventory-reverse

默认值:
  start 默认 prod full；start dev 默认 dev full；doctor 默认 full。
  start 仅在镜像缺失时构建；rebuild 显式重建一个应用服务。

模式说明:
  dev 使用 Vite、源码 bind mount 与 Python reload。
  prod 使用镜像内源码、Nginx 与无 reload 的 Python 进程。
  status/doctor 根据标签、环境、进程、Mount 与端口验证实际模式；
  请求参数本身不等于验证结果。禁止使用 down -v。
  allow-lan 仅用于 WSL mirrored 网络，按 LocalSubnet 放行指定前端 TCP 端口。
EOF
}

fail() {
    echo -e "${RED}错误：$*${NC}" >&2
    exit 1
}

info() {
    echo "[信息] $*"
}

warn() {
    echo -e "${YELLOW}[警告] $*${NC}"
}

require_docker() {
    command -v docker >/dev/null 2>&1 || fail "Docker 未安装"
    if docker compose version >/dev/null 2>&1; then
        DC=(docker compose)
    elif command -v docker-compose >/dev/null 2>&1; then
        DC=(docker-compose)
    else
        fail "Docker Compose 未安装"
    fi
}

normalize_mode() {
    case "$1" in
        dev|development) printf 'dev' ;;
        prod|production) printf 'prod' ;;
        *) fail "未知运行模式: $1（支持 dev、prod）" ;;
    esac
}

validate_group() {
    case "$1" in
        core|full) ;;
        *) fail "未知服务分组: $1（支持 core、full）" ;;
    esac
}

load_compose() {
    local mode="$1"
    local overlay
    case "$mode" in
        dev) overlay="$DEV_COMPOSE_FILE" ;;
        prod) overlay="$PROD_COMPOSE_FILE" ;;
        *) fail "内部错误：无效模式 $mode" ;;
    esac
    [ -f "$BASE_COMPOSE_FILE" ] || fail "缺少基础 Compose 文件: $BASE_COMPOSE_FILE"
    [ -f "$overlay" ] || fail "缺少 Compose 覆盖文件: $overlay"

    export COMPOSE_PROJECT_NAME="$PROJECT_NAME"
    export APP_GIT_SHA="$(git -C "$WORK_DIR" rev-parse --short=12 HEAD 2>/dev/null || printf unknown)"
    DC+=(--project-name "$PROJECT_NAME" -f "$BASE_COMPOSE_FILE" -f "$overlay")
    if [ -f "$ENV_FILE" ]; then
        DC+=(--env-file "$ENV_FILE")
    fi
    ACTIVE_COMPOSE_FILES=("$BASE_COMPOSE_FILE" "$overlay")
}

last_mode() {
    if [ -r "$RUNTIME_MODE_FILE" ]; then
        case "$(<"$RUNTIME_MODE_FILE")" in
            dev|prod) cat "$RUNTIME_MODE_FILE"; return ;;
        esac
    fi
    printf 'prod'
}

print_platform() {
    local host_kind="$(uname -s)"
    local host_arch="$(uname -m)"
    local distro="$host_kind"
    local wsl=""
    if [ -r /etc/os-release ]; then
        distro="$(. /etc/os-release; printf '%s' "${PRETTY_NAME:-$host_kind}")"
    fi
    if grep -qi microsoft /proc/version 2>/dev/null; then
        if grep -qi 'wsl2\|microsoft-standard' /proc/version 2>/dev/null; then
            wsl="WSL2 / "
        else
            wsl="WSL1 / "
        fi
    fi

    echo "宿主平台：${wsl}${distro} / ${host_arch}"
    echo "Docker Context：$(docker context show 2>/dev/null || printf unknown)"
    echo "Docker Engine：$(docker version --format '{{.Server.Os}} / {{.Server.Arch}}' 2>/dev/null || printf unavailable)"
    echo "Docker 版本：$(docker version --format '{{.Server.Version}}' 2>/dev/null || printf unavailable)"
    echo "Compose 版本：$(${DC[0]} ${DC[1]:-} version 2>/dev/null || docker-compose version 2>/dev/null || printf unavailable)"
    echo "项目目录：$WORK_DIR"
    echo "Git branch：$(git -C "$WORK_DIR" branch --show-current 2>/dev/null || printf detached)"
    echo "Git HEAD：$(git -C "$WORK_DIR" rev-parse --short=12 HEAD 2>/dev/null || printf unknown)"
    echo "Compose project name：$PROJECT_NAME"
}

services_for_group() {
    local mode="$1"
    local group="$2"
    case "$group" in
        core) printf '%s\n' "${CORE_SERVICES[@]}" ;;
        full)
            if [ "$mode" = dev ]; then
                printf '%s\n' "${DEV_FULL_SERVICES[@]}"
            else
                printf '%s\n' "${PROD_FULL_SERVICES[@]}"
            fi
            ;;
    esac
}

container_for() {
    docker ps -aq \
        --filter "label=com.docker.compose.project=$PROJECT_NAME" \
        --filter "label=com.docker.compose.service=$1" | head -n 1
}

image_for() {
    local mode="$1"
    local service="$2"
    case "$mode:$service" in
        dev:backend-web) printf 'xianyu-auto-reply-backend-web:dev' ;;
        dev:websocket) printf 'xianyu-auto-reply-websocket:dev' ;;
        dev:scheduler) printf 'xianyu-auto-reply-scheduler:dev' ;;
        dev:frontend) printf 'xianyu-auto-reply-frontend:dev' ;;
        dev:inventory-reverse) printf 'xianyu-inventory-reverse:dev' ;;
        prod:backend-web) printf 'xianyu-auto-reply-backend-web:latest' ;;
        prod:websocket) printf 'xianyu-auto-reply-websocket:latest' ;;
        prod:scheduler) printf 'xianyu-auto-reply-scheduler:latest' ;;
        prod:frontend) printf 'xianyu-auto-reply-frontend:latest' ;;
        *) fail "内部错误：未知镜像映射 $mode:$service" ;;
    esac
}

ensure_image() {
    local mode="$1"
    local service="$2"
    local image
    image="$(image_for "$mode" "$service")"
    if ! docker image inspect "$image" >/dev/null 2>&1; then
        info "缺少镜像 $image，构建 $service"
        "${DC[@]}" build "$service"
    fi
}

environment_has() {
    local container="$1"
    local expected="$2"
    docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$container" | grep -Fxq "$expected"
}

label_is() {
    local container="$1"
    local key="$2"
    local expected="$3"
    [ "$(docker inspect --format "{{ index .Config.Labels \"$key\" }}" "$container")" = "$expected" ]
}

bind_source_is() {
    local container="$1"
    local destination="$2"
    local source
    source="$(docker inspect --format "{{range .Mounts}}{{if and (eq .Type \"bind\") (eq .Destination \"$destination\")}}{{println .Source}}{{end}}{{end}}" "$container")"
    [ -n "$source" ]
}

has_workspace_bind() {
    local container="$1"
    docker inspect --format '{{range .Mounts}}{{if eq .Type "bind"}}{{println .Source}}{{end}}{{end}}' "$container" | grep -Fqx "$WORK_DIR" || \
        docker inspect --format '{{range .Mounts}}{{if eq .Type "bind"}}{{println .Source}}{{end}}{{end}}' "$container" | grep -Fq "$WORK_DIR/"
}

processes_for() {
    docker top "$1" -eo pid,ppid,args 2>/dev/null || docker inspect --format 'PID 1 {{.Path}} {{join .Args " "}}' "$1"
}

wildcard_published_port() {
    local container="$1"
    local container_port="$2"
    local binding host_ip host_port
    while IFS='|' read -r host_ip host_port; do
        case "$host_ip" in
            ""|0.0.0.0|::)
                [ -n "$host_port" ] || continue
                printf '%s\n' "$host_port"
                return 0
                ;;
        esac
    done < <(docker inspect --format "{{range (index .HostConfig.PortBindings \"$container_port/tcp\")}}{{printf \"%s|%s\\n\" .HostIp .HostPort}}{{end}}" "$container")
    return 1
}

port_is_published() {
    local container="$1"
    local container_port="$2"
    local host_port="$3"
    local published_port
    published_port="$(wildcard_published_port "$container" "$container_port")" || return 1
    [ "$published_port" = "$host_port" ] || return 1
    curl --silent --output /dev/null --max-time 5 "http://127.0.0.1:$host_port/"
}

frontend_runtime_port() {
    local mode="$1"
    local container container_port
    container="$(container_for frontend)"
    [ -n "$container" ] || return 1
    container_port=$([ "$mode" = dev ] && printf 9000 || printf 80)
    wildcard_published_port "$container" "$container_port"
}

print_frontend_access() {
    local mode="$1"
    local port
    port="$(frontend_runtime_port "$mode")" || return 1
    frontend_print_access_urls "$port"
}

check_service() {
    local mode="$1"
    local service="$2"
    local container process expected_env source_dir host_port container_port
    container="$(container_for "$service")"
    if [ -z "$container" ]; then
        echo "错误：$service 未找到由 $PROJECT_NAME 管理的容器。" >&2
        return 1
    fi

    expected_env="ENVIRONMENT=$([ "$mode" = dev ] && printf development || printf production)"
    if ! label_is "$container" app.service "$service"; then
        echo "错误：$service 缺少或错误的 app.service 标签。" >&2
        return 1
    fi
    if ! label_is "$container" app.runtime_mode "$([ "$mode" = dev ] && printf development || printf production)"; then
        echo "错误：$service 标签 app.runtime_mode 与请求模式不一致。" >&2
        return 1
    fi
    if [ "$service" != inventory-reverse ] && ! environment_has "$container" "$expected_env"; then
        echo "错误：$service 未检测到 $expected_env。" >&2
        return 1
    fi
    if ! label_is "$container" app.git_sha "$APP_GIT_SHA"; then
        echo "错误：$service 的 app.git_sha 不匹配当前 Git HEAD。" >&2
        return 1
    fi

    case "$service" in
        backend-web) source_dir=/app/backend-web; host_port=8089; container_port=8089 ;;
        websocket) source_dir=/app/websocket; host_port=8090; container_port=8090 ;;
        scheduler) source_dir=/app/scheduler; host_port=8091; container_port=8091 ;;
        inventory-reverse) source_dir=/app; host_port=18080; container_port=18080 ;;
        frontend)
            source_dir=/app
            container_port=$([ "$mode" = dev ] && printf 9000 || printf 80)
            host_port="$(wildcard_published_port "$container" "$container_port")" || {
                echo "错误：frontend 未发布到 0.0.0.0，局域网无法访问。" >&2
                return 1
            }
            ;;
        *) fail "内部错误：未知服务 $service" ;;
    esac
    if [ "$service" = inventory-reverse ]; then
        if [ "$(wildcard_published_port "$container" "$container_port" 2>/dev/null || true)" != "$host_port" ] || \
            ! curl --fail --silent --show-error --output /dev/null --max-time 5 "http://127.0.0.1:$host_port/api/health"; then
            echo "错误：inventory-reverse 未检测到健康的宿主端口 $host_port。" >&2
            return 1
        fi
    elif ! port_is_published "$container" "$container_port" "$host_port"; then
        echo "错误：$service 未检测到宿主端口 $host_port。" >&2
        return 1
    fi

    process="$(processes_for "$container")"
    if [ "$mode" = dev ]; then
        if [ "$service" = inventory-reverse ]; then
            if has_workspace_bind "$container"; then
                echo "错误：inventory-reverse 检测到仓库源码 bind mount。" >&2
                return 1
            fi
            if ! grep -q '[u]vicorn inventory_reverse.app:app' <<<"$process"; then
                echo "错误：inventory-reverse 实际进程不是库存 API。" >&2
                return 1
            fi
        elif [ "$service" = frontend ]; then
            if ! bind_source_is "$container" /app "$WORK_DIR/frontend"; then
                echo "错误：frontend 未检测到 /app 前端源码挂载。" >&2
                return 1
            fi
            if ! grep -q '[v]ite' <<<"$process"; then
                echo "错误：frontend 实际进程不是 Vite。" >&2
                return 1
            fi
        else
            if ! bind_source_is "$container" "$source_dir" "$WORK_DIR/$service"; then
                echo "错误：$service 未检测到 $source_dir 源码挂载。" >&2
                return 1
            fi
            if ! bind_source_is "$container" /app/common "$WORK_DIR/common"; then
                echo "错误：$service 未检测到 /app/common 源码挂载。" >&2
                return 1
            fi
            if ! grep -q -- '--reload' <<<"$process"; then
                echo "错误：$service 启动命令未启用 reload。" >&2
                return 1
            fi
        fi
    else
        if has_workspace_bind "$container"; then
            echo "错误：$service 在生产模式检测到业务源码 bind mount。" >&2
            return 1
        fi
        if grep -q -- '--reload' <<<"$process"; then
            echo "错误：$service 生产进程错误启用了 reload。" >&2
            return 1
        fi
        if [ "$service" = frontend ] && ! grep -q '[n]ginx' <<<"$process"; then
            echo "错误：frontend 生产进程不是 Nginx。" >&2
            return 1
        fi
    fi
    echo "PASS：$service ($(docker inspect --format '{{.State.Status}}' "$container"), PID1=$(docker inspect --format '{{.State.Pid}}' "$container"))"
}

doctor() {
    local mode="$1"
    local group="$2"
    local failed=0 service frontend_port lan_ip
    print_platform
    echo "请求模式：$mode"
    echo "生效 Compose：${ACTIVE_COMPOSE_FILES[*]}"
    echo "服务分组：$group"
    "${DC[@]}" config -q || return 1
    while IFS= read -r service; do
        check_service "$mode" "$service" || failed=1
    done < <(services_for_group "$mode" "$group")
    frontend_port="$(frontend_runtime_port "$mode" 2>/dev/null || true)"
    if [ "$mode" = dev ] && [ "$group" != "core" ]; then
        if ! curl --fail --silent --show-error --max-time 5 "http://127.0.0.1:$frontend_port/" | grep -q '/@vite'; then
            echo "错误：frontend 未检测到 Vite HMR client。" >&2
            failed=1
        else
            echo "PASS：frontend 页面包含 Vite HMR client。"
        fi
    fi
    if [ -n "$frontend_port" ]; then
        frontend_print_access_urls "$frontend_port"
        lan_ip="$(frontend_detect_lan_ipv4 2>/dev/null || true)"
        if [ -n "$lan_ip" ]; then
            if frontend_lan_self_probe_supported; then
                if frontend_lan_http_ready "$frontend_port"; then
                    echo "PASS：frontend 局域网入口 http://$lan_ip:$frontend_port/ 可访问。"
                else
                    echo "错误：frontend 局域网入口 http://$lan_ip:$frontend_port/ 不可访问。" >&2
                    failed=1
                fi
            elif frontend_wsl_firewall_rule_ready "$frontend_port"; then
                echo "PASS：frontend 已监听全网卡，WSL Hyper-V 防火墙已按 LocalSubnet 放行 TCP $frontend_port。"
                echo "NOT RUN：WSL mirrored 的本机局域网 IP 自访问不等价于外部 LAN 请求；请使用同一局域网的另一台设备访问 http://$lan_ip:$frontend_port/。"
            else
                echo "错误：未检测到 frontend 的 WSL Hyper-V 局域网放行规则。" >&2
                failed=1
            fi
        fi
    fi
    if [ "$failed" -ne 0 ]; then
        echo -e "${RED}开发/生产模式验证失败，未宣称启动成功。${NC}" >&2
        return 1
    fi
    echo -e "${GREEN}验证模式：$([ "$mode" = dev ] && printf development || printf production)${NC}"
}

wait_for_healthy() {
    local service="$1"
    local container status attempt=0
    container="$(container_for "$service")"
    [ -n "$container" ] || return 1
    while [ "$attempt" -lt 24 ]; do
        status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container")"
        [ "$status" = healthy ] && return 0
        [ "$status" = running ] && [ "$service" = frontend ] && return 0
        sleep 2
        attempt=$((attempt + 1))
    done
    echo "错误：$service 未在 48 秒内健康（当前：$status）。" >&2
    return 1
}

start() {
    local mode="$1"
    local group="$2"
    local previous_mode service force_recreate=()
    previous_mode="$(last_mode)"
    print_platform
    echo "请求模式：$mode"
    echo "生效 Compose：${ACTIVE_COMPOSE_FILES[*]}"
    echo "服务分组：$group"
    "${DC[@]}" config -q
    while IFS= read -r service; do
        ensure_image "$mode" "$service"
    done < <(services_for_group "$mode" "$group")
    "${DC[@]}" up -d mysql redis
    wait_for_healthy mysql
    wait_for_healthy redis
    if [ "$previous_mode" != "$mode" ]; then
        warn "从 $previous_mode 切换到 $mode：仅强制重建应用服务，保留 MySQL/Redis volumes。"
        force_recreate=(--force-recreate)
    fi
    while IFS= read -r service; do
        "${DC[@]}" up -d --remove-orphans --no-deps "${force_recreate[@]}" "$service"
        wait_for_healthy "$service"
    done < <(services_for_group "$mode" "$group")
    doctor "$mode" "$group"
    mkdir -p "$RUNTIME_DIR"
    printf '%s\n' "$mode" > "$RUNTIME_MODE_FILE"
    echo -e "${GREEN}服务已启动并通过实际模式验证。${NC}"
}

status() {
    local service container actual_mode environment_summary selected_mode
    print_platform
    selected_mode="$(last_mode)"
    load_compose "$selected_mode"
    if "${DC[@]}" config -q; then
        echo "生效 Compose 配置：$selected_mode（语法有效）"
    else
        echo "生效 Compose 配置：$selected_mode（无效）"
    fi
    echo "实际容器状态："
    while IFS= read -r service; do
        container="$(container_for "$service")"
        if [ -z "$container" ]; then
            echo "$service：未运行"
            continue
        fi
        actual_mode="$(docker inspect --format '{{ index .Config.Labels "app.runtime_mode" }}' "$container")"
        environment_summary="$(docker inspect --format '{{range .Config.Env}}{{if or (eq . "ENVIRONMENT=development") (eq . "ENVIRONMENT=production") (eq . "SQL_ECHO=false") (eq . "AUTO_START_CRAWL_JOBS=false") (eq . "AUTO_START_WEBSOCKET=false") (eq . "SCHEDULER_DEV_HEALTH_ONLY=true")}}{{printf "%s " .}}{{end}}{{end}}' "$container")"
        echo "$service：mode=${actual_mode:-unknown} status=$(docker inspect --format '{{.State.Status}}' "$container") PID1=$(docker inspect --format '{{.State.Pid}}' "$container")"
        echo "  command=$(docker inspect --format '{{.Path}} {{join .Args " "}}' "$container")"
        echo "  environment=${environment_summary:-unavailable}"
        echo "  mounts=$(docker inspect --format '{{range .Mounts}}{{if eq .Type "bind"}}{{printf "%s->%s " .Source .Destination}}{{end}}{{end}}' "$container")"
    done < <(services_for_group "$selected_mode" full)
    echo "数据卷：$(docker volume inspect --format '{{.Name}}' xianyu-auto-reply_mysql_data 2>/dev/null || printf missing)"
    print_frontend_access "$selected_mode" || true
}

validate_port() {
    case "$1" in
        ""|*[!0-9]*) fail "端口必须是 1-65535 的整数" ;;
    esac
    [ "$1" -ge 1 ] && [ "$1" -le 65535 ] || fail "端口必须是 1-65535 的整数"
}

allow_lan() {
    local port="${1:-}"
    local selected_mode windows_script
    selected_mode="$(last_mode)"
    if [ -z "$port" ]; then
        port="$(frontend_runtime_port "$selected_mode" 2>/dev/null || printf 9000)"
    fi
    validate_port "$port"
    [ "$(frontend_wsl_networking_mode)" = mirrored ] || fail "allow-lan 仅适用于 WSL mirrored 网络；当前环境请直接配置宿主机防火墙。"
    command -v powershell.exe >/dev/null 2>&1 || fail "未找到 powershell.exe，无法配置 WSL Hyper-V 防火墙。"
    command -v wslpath >/dev/null 2>&1 || fail "未找到 wslpath，无法转换 Windows 脚本路径。"
    if frontend_wsl_firewall_rule_ready "$port"; then
        info "已检测到有效的 WSL Hyper-V 防火墙规则，无需重复请求管理员权限。"
    else
        windows_script="$(wslpath -w "$WORK_DIR/scripts/windows/enable-wsl-frontend-lan.ps1")"
        info "即将请求 Windows 管理员权限，仅放行 LocalSubnet 到 WSL TCP $port。"
        powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "$windows_script" -Port "$port"
    fi
    frontend_wsl_firewall_rule_ready "$port" || fail "未检测到有效的 WSL Hyper-V 防火墙规则。"
    echo -e "${GREEN}WSL 前端局域网端口已放行。${NC}"
    frontend_print_access_urls "$port"
    curl --fail --silent --show-error --output /dev/null --max-time 5 "http://127.0.0.1:$port/" || fail "防火墙规则已就绪，但 frontend 本机入口不可访问。"
    echo "PASS：frontend 本机入口、全网卡发布和 WSL Hyper-V 防火墙规则均已就绪。"
    echo "NOT RUN：请使用同一局域网的另一台设备验证上方局域网地址。"
}

config() {
    local mode="$1"
    print_platform
    echo "请求模式：$mode"
    echo "生效 Compose：${ACTIVE_COMPOSE_FILES[*]}"
    echo "合并后的 Compose 配置（敏感值已脱敏）："
    "${DC[@]}" config | sed -E '/(PASSWORD|API_KEY|TOKEN|SECRET|KEY):/ s/: .*/: [REDACTED]/'
}

is_service() {
    local mode="$1"
    local expected="$2"
    local service
    while IFS= read -r service; do
        [ "$service" = "$expected" ] && return 0
    done < <(services_for_group "$mode" full)
    return 1
}

main() {
    local command="${1:-start}"
    local mode_raw mode group target selected_mode
    require_docker
    case "$command" in
        help|-h|--help)
            usage
            ;;
        start|up)
            mode="$(normalize_mode "${2:-prod}")"
            group="${3:-full}"
            validate_group "$group"
            [ "$#" -le 3 ] || fail "参数过多"
            load_compose "$mode"
            start "$mode" "$group"
            ;;
        doctor)
            mode="$(normalize_mode "${2:-prod}")"
            group="${3:-full}"
            validate_group "$group"
            [ "$#" -le 3 ] || fail "参数过多"
            load_compose "$mode"
            doctor "$mode" "$group"
            ;;
        allow-lan)
            [ "$#" -le 2 ] || fail "参数过多"
            allow_lan "${2:-}"
            ;;
        config)
            mode="$(normalize_mode "${2:-prod}")"
            [ "$#" -le 2 ] || fail "参数过多"
            load_compose "$mode"
            config "$mode"
            ;;
        restart|rebuild)
            mode="$(normalize_mode "${2:-prod}")"
            target="${3:-}"
            is_service "$mode" "$target" || fail "$command 不支持 $mode 服务：$target"
            [ "$#" -eq 3 ] || fail "参数数量错误"
            load_compose "$mode"
            print_platform
            if [ "$command" = rebuild ]; then
                "${DC[@]}" build "$target"
                "${DC[@]}" up -d --no-deps --force-recreate "$target"
            else
                "${DC[@]}" restart "$target"
            fi
            wait_for_healthy "$target"
            check_service "$mode" "$target"
            if [ "$target" = frontend ]; then
                print_frontend_access "$mode" || true
            fi
            ;;
        stop)
            selected_mode="$(last_mode)"
            if [ "$#" -eq 2 ]; then
                selected_mode="$(normalize_mode "$2")"
            elif [ "$#" -gt 2 ]; then
                fail "参数过多"
            fi
            load_compose "$selected_mode"
            "${DC[@]}" stop
            ;;
        logs)
            target="${2:-}"
            [ "$#" -eq 2 ] || fail "参数数量错误"
            selected_mode="$(last_mode)"
            is_service "$selected_mode" "$target" || fail "logs 不支持 $selected_mode 服务：$target"
            load_compose "$selected_mode"
            "${DC[@]}" logs -f --tail=200 "$target"
            ;;
        status)
            [ "$#" -eq 1 ] || fail "status 不接受运行模式；它读取实际容器"
            status
            ;;
        *)
            fail "未知命令: $command"
            ;;
    esac
}

main "$@"
