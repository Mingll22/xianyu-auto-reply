#!/usr/bin/env sh

# Shared helpers for showing and validating the frontend's LAN URL.

frontend_detect_lan_ipv4() {
  lan_ip=""

  if command -v ip >/dev/null 2>&1; then
    lan_ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '
      {
        for (i = 1; i <= NF; i++) {
          if ($i == "src" && (i + 1) <= NF) {
            print $(i + 1)
            exit
          }
        }
      }
    ')
  fi

  if [ -z "$lan_ip" ] && command -v hostname >/dev/null 2>&1; then
    lan_ip=$(hostname -I 2>/dev/null | awk '
      {
        for (i = 1; i <= NF; i++) {
          if ($i !~ /^127\./ && $i !~ /^169\.254\./ && $i !~ /:/) {
            print $i
            exit
          }
        }
      }
    ')
  fi

  case "$lan_ip" in
    ""|127.*|169.254.*) return 1 ;;
  esac
  printf '%s\n' "$lan_ip"
}

frontend_wsl_networking_mode() {
  if command -v wslinfo >/dev/null 2>&1; then
    wslinfo --networking-mode 2>/dev/null | tr -d '\r'
  fi
}

frontend_wsl_firewall_rule_name() {
  printf 'XianyuAutoReply-Frontend-LAN-%s\n' "$1"
}

frontend_wsl_firewall_rule_ready() {
  port="$1"
  command -v powershell.exe >/dev/null 2>&1 || return 1
  rule_name=$(frontend_wsl_firewall_rule_name "$port")

  powershell.exe -NoLogo -NoProfile -NonInteractive -Command \
    "\$rule = Get-NetFirewallHyperVRule -Name '$rule_name' -ErrorAction SilentlyContinue; if (\$null -ne \$rule -and \$rule.Enabled -eq \$true -and \$rule.Direction -eq 'Inbound' -and \$rule.Action -eq 'Allow' -and \$rule.Protocol -eq 'TCP' -and @(\$rule.LocalPorts) -contains '$port' -and @(\$rule.RemoteAddresses) -contains 'LocalSubnet') { exit 0 }; exit 1" \
    >/dev/null 2>&1
}

frontend_lan_http_ready() {
  port="$1"
  lan_ip=$(frontend_detect_lan_ipv4) || return 1
  curl --fail --silent --show-error --output /dev/null --max-time 5 \
    "http://$lan_ip:$port/"
}

frontend_lan_self_probe_supported() {
  # In WSL mirrored mode, reaching a service through the host's assigned LAN
  # address is controlled by hostAddressLoopback (default: false). That
  # host-to-self path is not equivalent to a request from another LAN device.
  [ "$(frontend_wsl_networking_mode)" != "mirrored" ]
}

frontend_print_access_urls() {
  port="$1"
  lan_ip=$(frontend_detect_lan_ipv4 2>/dev/null || true)

  printf '\n前端访问地址：\n'
  printf '  本机：http://127.0.0.1:%s\n' "$port"
  if [ -z "$lan_ip" ]; then
    printf '  局域网：未检测到可用的 IPv4 地址\n'
    return
  fi

  printf '  局域网：http://%s:%s\n' "$lan_ip" "$port"
  if [ "$(frontend_wsl_networking_mode)" = "mirrored" ]; then
    if frontend_wsl_firewall_rule_ready "$port"; then
      printf '  WSL 防火墙：已放行 LocalSubnet 到 TCP %s\n' "$port"
    else
      printf '  WSL 端口放行：./docker-start.sh allow-lan %s（将请求 Windows 管理员权限）\n' "$port"
    fi
  fi
}
