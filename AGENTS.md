# 项目级 Codex 工作规则

## 1. 项目定位与边界

- 本仓库是闲鱼运营后台，包含 Agent 草稿、商品查询、管理前端与多项既有业务模块。
- Agent 只生成草稿；发送、Draft、真实 Provider/商品服务调用均须由当前任务明确授权。
- Product Intelligence 必须按平台用户解析配置，不能回退到进程环境或其他用户的 Base URL。

## 2. 架构约束

- `common/agent/` 是 Agent Runtime、提示词和工具契约；`common/services/product_intelligence_service.py` 只做上游适配。
- `common/agent/product_tools.py` 是 Provider Schema、Runtime dispatcher 和 Debug 安全投影的唯一商品工具定义；不得在消费者侧另建硬编码工具表。
- `ProductSourceRouter` 是三个 `product.*` 工具访问用户选中商品源的唯一出口；商品源只可声明式映射既有 v1 工具，禁止通用 HTTP Tool。
- `ContextBuilder` 与 `xy_agent_execution_events` 共同提供可恢复的安全审计元数据；不得持久化完整 Prompt、reasoning_content、raw HTTP 或凭据。
- 上游响应只可短暂存在于 adapter；模型、数据库摘要、普通 API 和 Debug 只可使用安全 DTO 白名单。
- 禁止任何价格、成本、利润、库存数字、上游 URL 或原始响应跨越商品工具安全边界。

## 3. 开发与运行命令

- 后端测试位于 `backend-web/tests/`；从 `backend-web/` 以 `PYTHONPATH=..` 运行项目测试。
- 前端命令位于 `frontend/package.json`：`npm run test`、`npm run lint`、`npm run build`。
- `docker-compose.dev.yml` 是开发模式；基础 Compose 是持久化的 production-like 栈，禁止破坏 named MySQL volume。

## 4. 数据、兼容性与验收

- `xy_agent_tool_calls` 仅持久化安全参数摘要和安全结果摘要，不持久化原始上游响应。
- 商品源私网例外仅可由 development/test 服务端精确 allowlist 授权；前端不得提供绕过开关。
- 历史 Tool Call 读取必须防御性降级，禁止历史字段穿透 Debug 页面。
- Browser smoke 默认使用历史只读数据；当前任务明确授权时，只能创建隔离 Debug Session/Run，且不得创建 Draft、发送或调用非 Fixture 商品源。

## 5. 受保护内容与高风险操作

- 不读取/输出真实凭据、Cookie 或 `.env`；不得自动 Claim Legacy Credential。
- 未经明确授权不得改变 `enabled=false`、`trigger_mode=manual`、商品服务启用状态或工具授权。
- 不使用 `docker compose down -v`、`docker volume rm`、`git reset/clean/stash/restore` 或 push。

## 6. Git 与项目真相

- 涉及仓库工作先运行 `git status --short && git branch --show-current && git log --oneline -5`，并隔离用户既有改动。
- Product Tool Registry、安全 DTO、阶段状态或约束实质变化时同步 `docs/PROJECT.md`。
