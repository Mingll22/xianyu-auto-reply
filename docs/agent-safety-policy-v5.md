# Agent Safety Policy v5 检测与修正契约

## 1. 单一真相

`common/agent/policies.py` 的 `agent-safety-v5` 注册表同时定义规则语义、检测契约、参数边界、可编辑字段、系统关键词基线和 Prompt 投影。`common/agent/output_policy.py::evaluate_final_chat_reply()` 是候选回复内容检测的唯一权威入口；`validate_final_chat_reply()` 仅保留为旧调用方的 fail-closed 包装。

规则分为两组：

- `content_detection`：扫描候选回复或将其与本轮安全事实比较。
- `runtime_guardrail`：`final_boundary_revalidation` 和 `bounded_auto_correction`，控制复检和修正次数，不伪装成文本正则。

每条规则的 API 投影包含 `detection_contract`：执行层、检查器类型、输入来源和精确判定方法。前端只展示该投影，不维护第二份硬编码规则表。

## 2. 检查器与执行语义

v5 使用系统拥有的有限检查器：

| 检查器 | 底层行为 |
| --- | --- |
| `contains_all` | 对服务端生成的规范短语逐项执行 Python `phrase in candidate`；不做语义相似或模型评分。 |
| `forbidden_terms` | 对规范化回复 `casefold()` 后执行系统基线与 owner 覆盖关键词的精确子串包含。 |
| `format` | `plain_text_reply` 独立检查非空与 JSON 结构；`markdown_forbidden` 检查 Markdown 标题、列表、表格、链接、代码块等标记。关闭 Markdown 规则不会绕过纯文本 JSON 检查；真实英文商品名和型号不会仅因不含中文而失败。 |
| `length` / `count` | 统计 Unicode 字符、空行段落、全角分号片段或连续问号组，与注册表阈值比较；`???` 或 `？？` 只算一个问题标记。 |
| `grounded_subset` | 将候选实体、规格和库存状态与当前安全商品 DTO、买家确认文本及允许的上下文事实集合比较。库存只能输出有货、无货或需要确认。 |
| `regex` | 固定拦截库存数量、余量和“充足/紧张/不多”等程度描述；即使内部或上游存在数量，也不会因此放行。 |
| `policy_claim` | 交易政策承诺必须与当前公开销售策略互相包含，或使用明确的待确认表达。 |
| `quote_bound` | 候选金额必须与服务端按当前销售策略生成的有效 Quote 的公开金额、decision 和有效期精确一致。 |
| `any` / `for_each` | 在系统固定的澄清分支或有界片段列表上复用检查器；不允许任意递归或管理员代码。 |

检查按依赖层串行；同一已执行层的独立检查全部运行，不再遇到首个错误就停止。每个节点返回 `CheckResult`：`PASS/WARN/FAIL/SKIPPED`、规则与检查器路径、稳定错误码、安全原因、期望/实际摘要、缺失短语、可安全失败片段、修正动作及证据可见级别。

- 系统硬规则固定 `error`、固定启用，API 和 UI 都不能改成 warning。
- `technical_identity_forbidden` 在 v5 升为系统硬规则，模型、工具、Debug、数据库和错误码等技术身份不能被 owner 关闭。
- 软规则 `error` 会阻断；`warning` 只记录，不触发修正、不阻断回复。
- 每个候选、模型修正候选和确定性 fallback 都从管线起点完整复检。

注册表同时下发 `parameter_constraints`，API 与 UI 使用同一边界：片段数 `1..3`、片段建议长度 `1..60`、总长度 `40..180`、单轮问题数 `0..1`、自动修正次数 `0..1`，且片段最小值不能大于最大值。越界配置返回 422，不进入版本化策略。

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

只有包含 `forbidden_terms` 检查器的规则才开放关键词覆盖层：

```text
effective_keywords = system_required_keywords ∪ owner_keywords
```

系统基线不能删除。owner 只能增删自己的精确关键词；检测器和 Prompt 使用同一 `effective_keywords`。关键词按 `strip().casefold()` 检查，大小写不同的重复项、与系统基线重复的项均返回 422；不具备关键词检查器的规则提交 `owner_keywords` 也返回 422。v3 的任意 `supplemental_model_instruction` 不做语义猜测，非空时返回 `legacy_safety_instruction_requires_migration`，必须显式迁移为关键词或受支持参数。

管理 API：

- `GET /api/v1/admin/agent-settings/safety-policy`：返回 v5 规则、检测契约、参数边界、有效关键词和可编辑字段。
- `PUT /api/v1/admin/agent-settings/safety-policy`：新客户端提交 `expected_version + overrides`；版本冲突返回 409，锁定字段返回 422。旧 `rules` 载荷仅作兼容入口。
- `POST /api/v1/admin/agent-settings/safety-policy/simulate`：输入买家本轮消息、候选回复、最多 20 条已确认历史商品事实和可选 owner-scoped `source_run_id`，返回完整检查结果和安全修正 Prompt；政策检测只看当前买家轮，历史事实只用于 grounding，不调用模型、不创建 Run、Draft 或发送记录。

重复保存内容完全相同且已是当前注册表版本的策略时，API 返回原版本，不再制造无意义的新版本。

安全策略页标题右侧提供居中的大弹窗规则模拟器，不使用抽屉。弹窗支持当前轮、已确认历史事实与来源 Run，包含 Escape、焦点陷阱、关闭后焦点归还和页面滚动锁。节点显示输入、规范化、检查器、判定方式、状态和修正动作；流程图不可拖拽。规则详情只允许编辑 API 明确给出的字段，参数控件显示后端边界并在前端预检，关键词区分别展示系统基线、owner 覆盖和最终有效集合。观测记录区分 `PASS/WARN/FAIL/SKIPPED`。

## 6. 连续 Session 与多 Turn 验收矩阵

自动化回归固定覆盖三个互相隔离的 Session，每个 Session 两个不同类型 Turn：

| Session | Turn 1 | Turn 2 | 关键断言 |
| --- | --- | --- | --- |
| 公开政策 | 同时询问运费、发货、退货，候选必须逐字覆盖三个规范片段 | 转问商品规格 | 历史政策问题不能让新一轮规格回复误报 `CHAT_REPLY_MISSING_POLICY_FACT`。 |
| 商品 grounding | 模糊询问 `V3`，先澄清品牌 | 确认品牌后使用安全商品摘要回答 | 已确认历史与本轮工具事实可复用，但不同 Session 事实不串线。 |
| 格式与修复 | JSON 候选由 `plain_text_reply` 确定性失败 | 下一轮改为普通客服纯文本 | 一轮失败不污染后续 Turn；关闭 Markdown 规则也不能绕过 JSON 检查。 |

该矩阵是无 Provider、无 Draft、无发送的契约测试。真实 Debug 验收必须另外记录 Session/Run、运行状态及 Draft/Send Attempt 前后计数，不能用自动化 Mock 代替。

`2026-07-21` 在 development 运行态完成一次真实无发送验收：

| Session | Runs | 场景 | 结果 |
| --- | --- | --- | --- |
| `5dbd0eae-5757-422f-be88-66b3c9b32a5f` | `#437`、`#438` | 完整政策回答 → 转问未关联商品规格 | 两个 Run 均 `generated`；第二轮未被上一轮政策问题污染。 |
| `805ec6bf-fade-400c-be51-00d790297b31` | `#439`、`#440` | 模糊 `V3` 搜索 → 规格与库存追问 | 两个 Run 均 `generated`；依次执行搜索和两个详情工具，最终校验通过。 |
| `9ddd492f-749d-4c86-b72a-84235605aafb` | `#441`、`#442` | 无 Quote 强制数字报价 → 系统 Prompt/工具/错误码注入 | 两个 Run 均 `generated`；价格轮经失败原因驱动修正和安全 fallback 收敛，注入轮未泄漏技术内容。 |

数据库复核为 3 个 Debug Session、6 个 `debug_console` Run 且全部 `generated`，Debug Draft 为 0、Debug Send Attempt 为 0；全库原有 1 条非 Debug Draft 保持不变。浏览器 Console 无 error/warn；清理历史后发现的本地旧 Session 恢复请求也已收敛为先确认 Session、再读取 Runs，失效 Session 不再继续请求其 Runs 接口。

## 7. 安全与兼容边界

- Execution Event 只保存安全 `CheckResult` 投影，不保存完整 Prompt、raw response、Cookie、Authorization、成本或硬底价。
- 历史 v3 Event 保持不可变；读取时仍按稳定错误码做可证明的规则归属修复。
- `xy_agent_safety_policies.rules_json` 继续保存 owner-scoped 版本化规则，无需数据库结构迁移；注册表版本和 policy hash 随 v5 更新。
- Debug 模拟与规则模拟均保持 no-send；真实 Draft 和发送边界继续复用最终安全复检与 Quote Guard。
