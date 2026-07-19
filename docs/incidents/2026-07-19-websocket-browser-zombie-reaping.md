# WebSocket 浏览器僵尸进程事故总结（2026-07-19）

## 事故概述

`xianyu-websocket` 的滑块验证在 WSL/Docker 中持续累积 Chromium 僵尸进程。僵尸进程 RSS 为 0，并不是一块直接占用约 950 MiB 的物理内存；实际风险是持续消耗 PID 和进程表。与此同时，每轮验证都会频繁启动完整 Chromium 进程树，叠加 WSL/Docker 文件缓存和运行时开销，造成额外的内存与 CPU 压力。

## 影响与现场证据

- 现场快照中约有 1,185 个 Chromium 僵尸，其父进程均为存活的 WebSocket Uvicorn worker；进程名主要为约 544 个 `chrome`、432 个 `chrome-headless`、216 个 `chrome_crashpad`。分类来自不同快照时点，因此只作为近似规模证据。
- 容器启动以来共有 108 次 `/internal/captcha/solve` 调用；每次均启动 Playwright，在 40 秒后被强杀，随后启动 DrissionPage 兜底并成功。
- 旧日志每轮只记录“已强杀 1 个浏览器进程”，但一次 Chromium 启动通常产生约 11 个主进程、renderer、utility 和 crashpad 子进程；现场观察到每轮近似遗留同等数量的僵尸。
- 僵尸持续累积会耗尽 PID/进程表，使后续浏览器、driver 或其他子进程无法创建，最终降低 WebSocket 服务稳定性。僵尸本身 RSS 为 0，不能把 WSL/Docker 的约 950 MiB 内存现象归因成僵尸直接占用。

## 根因

调用链为：

```text
backend-web
  → POST /internal/captcha/solve
  → websocket/app/api/routes/internal.py
  → run_browser_task(...)
  → Playwright
  → 跨线程 Timer 超时
  → 按 --user-data-dir 匹配并 SIGKILL
  → DrissionPage fallback
```

根因由以下条件共同构成：

1. `websocket/app/api/routes/internal.py` 通过 `run_browser_task()` 在线程池执行同步浏览器任务。取消外层 coroutine 不能可靠终止、等待或回收已经运行的线程任务。
2. `common/services/captcha/slider_stealth.py` 使用跨线程 `Timer`，按 Chromium 命令行中的 `--user-data-dir` 匹配进程并直接 `SIGKILL`。并非所有 renderer、utility、crashpad 子进程都携带该参数，因此只能杀到部分进程，不能代表完整进程树。
3. 被强杀后，其余 Chromium 子进程没有被创建者正确 `wait()`；退出的进程最终以 `Z` 状态保留在仍存活的 Uvicorn worker 下。
4. 开发模式的 `--reload` 使同一个 worker 在没有源码变更时长期存活，因而僵尸可以跨请求持续累计。移除 `--reload` 只能缩短累计周期，不是根修复。

## 安全复现与回归方式

复现和回归只使用本地受控 Chromium、临时 profile 和合成子进程，不使用真实闲鱼账号、Cookie，也不执行真实发送。应在带 `--init` 的一次性 WebSocket 开发镜像容器中运行，避免 backend 的真实请求污染进程基线。

在容器的 `/app/websocket` 下执行：

```bash
PYTHONPATH=/app:/app/websocket \
BROWSER_REAP_TEST_ITERATIONS=10 \
python tests/test_browser_process_reaping.py \
  BrowserProcessReapingIntegrationTest.test_ten_real_playwright_timeouts_leave_no_chromium_processes -v

PYTHONPATH=/app:/app/websocket \
BROWSER_REAP_TEST_ITERATIONS=10 \
python tests/test_browser_process_reaping.py \
  BrowserProcessReapingIntegrationTest.test_ten_real_drissionpage_fallbacks_leave_no_chromium_processes -v

PYTHONPATH=/app:/app/websocket \
BROWSER_REAP_TEST_ITERATIONS=10 \
python tests/test_browser_process_reaping.py \
  BrowserProcessReapingIntegrationTest.test_ten_isolated_browser_timeouts_reap_real_os_zombies \
  BrowserProcessReapingIntegrationTest.test_ten_normal_browser_completions_reap_real_os_zombies \
  BrowserProcessReapingIntegrationTest.test_cancelled_browser_task_reaps_processes_and_releases_guards -v
```

测试会读取 `/proc/<pid>/stat`、`/proc/<pid>/comm` 和 PID starttime，并在每轮结束后检查新产生的 `chrome`、`chrome-headless`、`chrome_crashpad`。修复前，超时或关闭后可观察到新增 `Z` 状态 Chromium；修复后，每轮都必须没有新增 live 或 `Z` 状态 Chromium，且账号锁可重新获取、浏览器槽位 `active_count` 为 0。

Cookie 注入、链接过期重取和 fallback 契约使用无真实凭据的 mock/受控输入验证：

```bash
PYTHONPATH=/app:/app/websocket \
python -m pytest -q \
  tests/test_risk_recovery_policy.py \
  tests/test_captcha_process_contract.py
```

## 解决方案

- `/internal/captcha/solve` 改为通过 `run_isolated_browser_task()` 在独立 spawn worker 和独立进程组中运行；跨进程只传递可序列化标量，在 worker 内重建链接过期重取 provider，保留 Cookie 注入和刷新语义。
- 删除 Playwright 的跨线程 `Timer`、命令行扫描和按 `user-data-dir` 强杀逻辑。
- 按 PPID 后代树和 PID starttime 跟踪进程，避免 PID 复用误判；DrissionPage 启动后显式登记浏览器根 PID。
- 超时或取消时先向 worker 发送 TERM，让浏览器对象在创建线程中执行正常关闭；若仍有进程，再对已记录进程树执行 TERM/KILL 升级并 `join()` worker。
- Linux worker 和监督进程启用 child-subreaper，持续刷新退出期间新建或重挂的后代，并用 `waitpid()` 显式回收已收养进程。
- worker 完成清理并同步刷出结果后收紧解释器退出边界，避免 DrissionPage 后台线程在结果返回后重新创建 Chromium。
- `docker-compose.dev.yml` 和 `docker-compose.prod.yml` 为 WebSocket 服务增加 `init: true`，让容器 PID 1 回收越过应用边界的孤儿进程。该配置只是纵深防御，不能替代应用层等待和回收。

## 验证结果与边界

修复分支完成的验证包括：

- 真实 Playwright Chromium 启动后硬超时 10 次：全部通过，最终版耗时 131.512 秒。
- 真实 DrissionPage Chromium 生命周期 10 次：全部通过，最终版耗时 60.666 秒。
- 合成真实 OS 僵尸的超时路径 10 次、正常完成路径 10 次，以及请求取消路径：全部通过；账号锁和浏览器槽位均释放。
- 正常主引擎成功、DrissionPage fallback 成功、fallback 失败、Cookie 注入、链接过期后重取 provider 和无跨线程 Timer 契约均通过。
- 风险恢复与进程契约组合测试：`21 passed in 2.00s`。
- 全新 force-recreate 的 `xianyu-websocket` 容器状态为 `healthy`、`init=true`、`restart_count=0`；排空在途请求后的 `/proc` 扫描为 Chromium 进程数 0、Chromium 僵尸数 0。

镜像 rebuild 曾两次在解析 `docker.io/library/python:3.11-slim` 元数据时收到 Docker Hub `EOF`。因此本次容器验收使用已有开发镜像、最新源码 bind mount 和 `force-recreate`，不能记为“新镜像构建成功”。后续网络恢复后仍应单独补跑镜像构建门禁。
