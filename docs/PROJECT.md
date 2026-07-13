# 项目真相

## 1. 项目定位

闲鱼运营后台，提供管理前端、平台业务服务和按用户隔离的 Agent 草稿能力。

## 2. 当前架构

- `frontend/` 为 Vite/React 管理界面；`backend-web/` 提供 FastAPI 管理 API。
- `common/` 承载共享模型、Agent Runtime、配置 Resolver 和商品服务 adapter。
- Agent 的用户配置由 `AgentUserConfigResolver` 解析；商品工具通过统一 `ProductToolRegistry` 定义、授权和调度。

## 3. 当前范围与非目标

当前范围包括安全的 `product.list_categories`、`product.search_products`、`product.get_product_detail` 工具契约及 Debug 安全投影。

非目标包括启用 Product Intelligence、PricingPolicyEngine、真实 Agent Debug、创建 Draft 或发送。

## 4. 已实现能力

- Product Tool Registry `v1` 为三个稳定工具提供输入/输出 Schema、用户配置要求、超时/上限、错误码和安全字段分类。
- 上游商品适配分离为 raw adapter、内部事实、模型安全 DTO 和 Debug 安全 DTO；价格/成本/利润/库存数字/URL/原始响应不进入模型、摘要或 Debug。
- Runtime、Debug 投影共享安全摘要契约；历史持久化记录按白名单降级。

## 5. 当前阶段与路线

当前阶段为 7B-0D Product Tool Contract + Tool Registry，阶段 7 尚未关闭。execution events、PricingPolicyEngine 与 DraftSendAdapter 均尚未实现。

## 6. 关键工程约束

- `enabled=false`、`trigger_mode=manual`，Product Intelligence 不得由测试或实现自动保存/启用。
- 工具调用只使用当前用户 Resolver 的配置；`allowed_tools_json` 为 `NULL` 或 `[]` 都表示拒绝全部工具，只有显式列出稳定工具名才授权。管理员未来启用商品服务时，必须显式保存所需的 `product.*` 工具名。
- DB Tool Call 只保存安全输入/输出摘要；不保存 raw response 或内部价格。
- 上游异常正文、URL、堆栈和数据库细节不得进入 API/Debug。
