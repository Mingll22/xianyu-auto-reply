# Agent Safety Policy v4 检测与修正契约

## 1. 单一真相

`common/agent/policies.py` 的 `agent-safety-v4` 注册表同时定义规则语义、检测契约、可编辑字段、系统关键词基线和 Prompt 投影。`common/agent/output_policy.py::evaluate_final_chat_reply()` 是候选回复内容检测的唯一权威入口；`validate_final_chat_reply()` 仅保留为旧调用方的 fail-closed 包装。

规则分为两组：

- `content_detection`：扫描候选回复或将其与本轮安全事实比较。
- `runtime_guardrail`：`final_boundary_revalidation` 和 `bounded_auto_correction`，控制复检和修正次数，不伪装成文本正则。

每条规则的 API 投影包含 `detection_contract`：执行层、检查器类型、输入来源和精确判定方法。前端只展示该投影，不维护第二份硬编码规则表。

## 2. 检查器与执行语义

v4 使用系统拥有的有限检查器：

| 检查器 | 底层行为 |
| --- | --- |
| `contains_all` | 对服务端生成的规范短语逐项执行 Python `phrase in candidate`；不做语义相似或模型评分。 |
| `forbidden_terms` | 对规范化回复 `casefold()` 后执行系统基线与 owner 覆盖关键词的精确子串包含。 |
| `format` | 固定正则检查 JSON、Markdown 标题、列表、表格、链接、代码块等结构。 |
| `length` / `count` | 统计 Unicode 字符、段落、全角分号片段或 `？?` 数量，与注册表阈值比较。 |
| `grounded_subset` | 将候选实体、规格和库存声明与当前安全商品 DTO、买家确认文本及允许的上下文事实集合比较。 |
| `policy_claim` | 交易政策承诺必须与当前公开销售策略互相包含，或使用明确的待确认表达。 |
| `quote_bound` | 候选金额必须与当前有效 Quote 的公开金额、decision 和有效期精确一致。 |
| `any` / `for_each` | 在系统固定的澄清分支或有界片段列表上复用检查器；不允许任意递归或管理员代码。 |

检查按依赖层串行；同一已执行层的独立检查全部运行，不再遇到首个错误就停止。每个节点返回 `CheckResult`：`PASS/WARN/FAIL/SKIPPED`、规则与检查器路径、稳定错误码、安全原因、期望/实际摘要、缺失短语、可安全失败片段、修正动作及证据可见级别。

- 系统硬规则固定 `error`、固定启用，API 和 UI 都不能改成 warning。
- 软规则 `error` 会阻断；`warning` 只记录，不触发修正、不阻断回复。
- 每个候选、模型修正候选和确定性 fallback 都从管线起点完整复检。

## 3. `CHAT_REPLY_MISSING_POLICY_FACT`

政策问题范围只取当前待处理买家轮：最初消息加同一 Run 吸收的后续买家消息，不再扫描全部历史 user 消息。商品实体 grounding 仍可使用单独的已确认历史事实集合。

`public_sales_policy_fallback()` 按当前轮关键词选择政策主题：

- 运费、邮费、包邮：`shipping_policy` 与存在时的 `fixed_shipping_fee` 以中文逗号合并；
- 发货、多久：`dispatch_policy`；
- 售后、质保：`after_sales_policy`；
- 退货、能退、退款：`return_policy`。

每个主题形成一个规范短语。检测器收集所有不满足 `phrase in candidate_text` 的短语并生成一条 `CHAT_REPLY_MISSING_POLICY_FACT` 结果。例如要求：

```text
运费由买家承担，固定运费12元；24小时内发货；仅质量问题支持退货
```

候选只包含前两段时，结果中的 `missing_fragments` 为 `仅质量问题支持退货`。首次模型 Prompt 同时列出规范短语，并明确要求买家询问时逐字包含，避免模型靠同义改写碰运气。

## 4. 失败驱动修正

`CorrectionPromptCompiler` 读取本轮全部 blocking `CheckResult`，按保密、Quote、grounding、政策、格式的稳定优先级排序并去重，一次注入下一次模型调用。修正 Prompt 包含：

- 每个失败的安全原因和检查器类型；
- 精确阈值或计数；
- 必须逐字补齐的公开政策短语；
- 可安全展示时必须删除的失败片段；
- 系统维护的确定性修正动作；
- 本轮允许逐字复述的安全商品事实。

编译器始终不回显整条上一候选，只使用经过分类的安全失败片段。命中内部指令、认证、受保护价格或技术身份时，`evidence_visibility=redacted`，任何命中原文也不会重新注入模型。修正包最多 32 个去重结果和 8 KiB；无法完整表达时不截断硬规则，直接进入确定性安全降级。

`bounded_auto_correction` 默认最多一次模型修正。预算耗尽或修正 Prompt 无法安全生成时，Runtime 按价格、公开政策、关联商品或 grounding 商品结果选择确定性 fallback；fallback 仍须完整复检，失败则 Run 以 `validation_failed` 结束，原答案永不放行。

## 5. Owner 配置、API 与 UI

硬规则关键词使用覆盖层：

```text
effective_keywords = system_required_keywords ∪ owner_keywords
```

系统基线不能删除。owner 只能增删自己的精确关键词；检测器和 Prompt 使用同一 `effective_keywords`。v3 的任意 `supplemental_model_instruction` 不做语义猜测，非空时返回 `legacy_safety_instruction_requires_migration`，必须显式迁移为关键词或受支持参数。

管理 API：

- `GET /api/v1/admin/agent-settings/safety-policy`：返回 v4 规则、检测契约、有效关键词和可编辑字段。
- `PUT /api/v1/admin/agent-settings/safety-policy`：新客户端提交 `expected_version + overrides`；版本冲突返回 409，锁定字段返回 422。旧 `rules` 载荷仅作兼容入口。
- `POST /api/v1/admin/agent-settings/safety-policy/simulate`：输入买家本轮消息、候选回复和可选 owner-scoped `source_run_id`，返回完整检查结果和安全修正 Prompt；不调用模型、不创建 Run、Draft 或发送记录。

安全策略页提供真实规则模拟器和只读流程图。节点显示输入、规范化、检查器、判定方式、状态和修正动作；流程图不可拖拽。规则详情只允许编辑 API 明确给出的字段，并分别展示系统关键词、owner 覆盖和最终有效集合。观测记录区分 `PASS/WARN/FAIL/SKIPPED`。

## 6. 安全与兼容边界

- Execution Event 只保存安全 `CheckResult` 投影，不保存完整 Prompt、raw response、Cookie、Authorization、成本或硬底价。
- 历史 v3 Event 保持不可变；读取时仍按稳定错误码做可证明的规则归属修复。
- `xy_agent_safety_policies.rules_json` 继续保存 owner-scoped 版本化规则，无需数据库结构迁移；注册表版本和 policy hash 随 v4 更新。
- Debug 模拟与规则模拟均保持 no-send；真实 Draft 和发送边界继续复用最终安全复检与 Quote Guard。
