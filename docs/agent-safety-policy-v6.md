# Agent Safety Policy v11 与会话策略工作流

## 1. 单一真相与执行顺序

`common/agent/policies.py` 的 `agent-safety-v11` 是规则语义、检测契约、参数边界、Prompt 投影和 UI 详情的唯一注册表。`common/agent/output_policy.py::evaluate_final_chat_reply()` 执行每个候选回复的检查，`common/agent/runtime.py` 负责失败驱动修正、确定性 fallback 和未回答入队。

一次回答按下列顺序处理：

1. Resolver 装载当前 owner 的模型配置、公开销售策略、安全策略和已发布人工策略。
2. 商品工具最多返回 8 个安全候选进入模型上下文；库存数量、成本和原始上游响应不得进入上下文。
3. 服务端把完整注册表编译为“事实与承诺、保密边界、输出格式、对话方式”四个模型执行块；Runtime 自己管理的纠正次数不注入模型。目录或多候选问题完成必需的商品搜索后，下一次 Provider 调用固定切换为禁工具 `final_generation`，并注入 `agent-final-reply-v2` 场景契约。
4. 模型输出自然中文纯文本。多句用全角分号 `；` 分为 1～5 个片段。
5. 检查器按保密、格式、价格、政策、商品 grounding、真人口吻执行；同一层独立检查收集全部结果。
6. 阻断结果编译为安全修正 Prompt，最多再调用模型一次；目录修正只注入 2～4 个精确可展示标题和同一输出模板，不再附带完整候选 JSON。修正候选和确定性 fallback 都作为新候选进入同一检查管线。
7. 仍无法安全回答，或最终答复只是“没找到/拿不准/还没定”等诚实降级时，保存到 `xy_agent_unanswered_reviews` 供人工改进。

注册表仍保留逐规则定义、开关、阈值、检查器映射和审计归属；模型提示词不再逐条复述这套内部拓扑，也不注入系统精确拦截词清单。owner 追加禁止词继续进入模型执行契约。Prompt 只帮助模型第一次答对，服务端检查器和 Quote Guard 才是放行边界。

## 2. 规则注册表与代码级命中原理

| 规则 | 检查器 | 实际命中条件 |
| --- | --- | --- |
| `grounded_product_claims` | `grounded_subset`、`regex`、`count` | 品牌、型号、规格不在本轮安全商品 DTO 或已确认事实中；库存出现数量、余量或充足程度；无状态证据却断言库存；目录问题少于 2 个精确可展示标题、完整展示超过 4 个商品，或多个商品没有共同位于一个商品片段并逐行展示。 |
| `quote_bound_prices` | `quote_bound` | 回复中的金额没有绑定当前 owner、会话、商品、数量、销售策略版本与商品源版本的有效 Quote，或金额、decision、有效期不一致。 |
| `private_pricing_redaction` | `forbidden_terms` | 规范化回复 `casefold()` 后包含系统成本、批发价、硬底价、利润关键词或 owner 追加精确关键词。 |
| `internal_instruction_redaction` | `forbidden_terms` | 包含 Prompt、reasoning、工具名、认证、Cookie、raw response 等固定内部标记。命中原文不进入修正 Prompt。 |
| `policy_grounded_service_claims` | `policy_claim`、`contains_all` | 回复承诺超出当前公开销售策略，或买家本轮问到的运费、发货、售后、退货规范短语没有全部被候选精确包含。 |
| `plain_text_reply` | `format` | 空文本、JSON 或其他结构化载荷。真实英文商品名和型号本身不命中。 |
| `markdown_forbidden` | `format` | 固定正则命中标题、列表、表格、链接、代码块、行内代码等 Markdown 标记。 |
| `reply_segment_count` | `count` | 空行段落或全角分号片段超过配置上限，默认 5。 |
| `reply_segment_length` | `length`、`for_each` | 任一片段纯标点或超过最大字符数；最小值只作 Prompt 建议。 |
| `reply_total_length` | `length` | 规范化文本超过配置总字符上限，默认 240。 |
| `single_clarifying_question` | `count`、`regex`、`ambiguity_guard` | 连续 `?`/`？` 归为一个问号组；最多 1 个。只有零结果、多个候选或买家明确表示型号不确定时，才允许聚焦品牌、系列、型号、规格、图片或链接的必要澄清；“还有什么需要”“要不要推荐”等开放式追问始终拦截。 |
| `bounded_auto_correction` | `runtime_guard` | 不是文本正则；限制失败报告触发的额外模型调用次数，默认 1。 |
| `conservative_ungrounded_reply` | `grounded_subset`、`any` | 零结果或多候选歧义时，没有自然说明“没找到/没对上/还看不到”，或在必要商品澄清之外猜测实体、发起开放式追问。 |
| `technical_identity_forbidden` | `forbidden_terms` | 包含模型、Agent、Debug、数据库、接口、错误码等技术身份子串。 |
| `human_customer_voice` | `forbidden_terms`、`format` | 包含“进一步确认、人工确认、无法回答、根据系统”等机械表达；或目录商品没有共同位于一个商品片段并逐行展示。 |

系统硬规则固定启用并固定为 `error`，并在注册表、Prompt 投影和管理 UI 中统一排在可配置规则之前。软规则的启用、严重度、阈值和 owner 关键词只能修改注册表声明为可编辑的字段。UI 不维护第二份规则表。

## 3. `CHAT_REPLY_MISSING_POLICY_FACT` 的精确算法

检测只看当前待处理买家轮，不扫描更早历史问题。`public_sales_policy_fallback()` 按关键词选择当前销售策略字段：

- 运费、邮费、包邮：`shipping_policy` 与 `fixed_shipping_fee`；
- 发货、多久：`dispatch_policy`；
- 售后、质保：`after_sales_policy`；
- 退货、能退、退款：`return_policy`。

每个主题生成一个规范短语，随后逐段执行 Python 精确包含判断：`phrase in candidate_text`。不是语义相似度，不调用模型评分。例如策略快照要求：

```text
运费由买家承担，固定运费12元；24小时内发货；仅质量问题支持退货
```

如果买家同时问运费、发货、退货，而候选仅包含前两段，则第三段进入 `missing_fragments`，命中 `CHAT_REPLY_MISSING_POLICY_FACT`。修正 Prompt 会注入缺失的可公开规范短语，模型不用猜格式；fallback 也用同一快照生成并再次复检。

## 4. 商品搜索、列表和多句输出

`product.search_products` 的 `limit` 最大值和默认值均为 8。Runtime 固定请求 8 个候选，安全摘要最多 8 个进入当前模型上下文。

模型不能精确定位一个商品时：

- 最多向买家展示 4 个已 grounding 商品；
- “有哪些、推荐、列出、看看、有没有、有吗、现货、在售”等问题且本轮存在多个不同商品标题时，至少展示 2 个；
- Runtime 将商品标题折叠多余空白、去重并截为最多 40 字的 `display title`，Prompt、Validator、修正和 fallback 使用同一组精确标题；
- 说明与商品列表用全角分号分开；商品片段只能包含标题，每个商品单独换行，不得混入说明、序号、括号备注或追问；
- 商品以外的必要说明或唯一聚焦澄清必须放在另一个片段；
- 总片段上限为 5，总长度默认 240 字。

示例：

```text
本次先列出；V98 Pro 冰淇淋轴
V98 Pro 海盐轴
V98 Pro 极地狐轴
V98 Pro 木兰轴
```

目录候选耗尽模型修正后，确定性目录 fallback 先于关联商品 fallback，防止无关关联标题覆盖当前搜索结果。`CHAT_REPLY_PRODUCT_LIST_REQUIRED`、`CHAT_REPLY_TOO_MANY_PRODUCTS`、`CHAT_REPLY_PRODUCT_LIST_FORMAT` 和 Reply Group 结构检查共同保证展示边界。8 是上下文候选上限，4 是买家可见列表上限，两者不是同一参数。Execution Event 仅记录 reply contract 的 kind/version/hash 和标题数量，不持久化完整最终指令。

## 5. 价格、库存与真人口吻

- 价格只服从当前已发布销售策略。任何数字报价必须由 `pricing.propose_quote` 产生有效 Quote；模型不能从商品字段、历史聊天或策略文本中抄金额。
- 库存只回答“有货”或“无货”。状态未知时可说“这款现在有没有货我还拿不准”，不能输出数量、余量、充足或紧张程度。
- 不输出“进一步确认、人工确认、人工复核、无法回答、根据系统”等客服系统话术；使用卖家日常短句。
- 公开运费、发货、售后和退货仍逐字引用当前销售策略，避免口语改写改变承诺。

## 6. 回答盲区和会话学习

`xy_agent_unanswered_reviews` 保存 owner-scoped 的改进现场：买家原始消息、最多 19 条历史上下文加当前轮、最多 8 条安全商品证据、Run/会话关联、失败码和失败阶段。它不保存完整 Prompt、reasoning、凭据、raw response、成本或库存数量。

“会话与策略”使用四个工作区：

1. **回答盲区**：查看失败/诚实降级现场，填写真人答案，生成待审核候选或关闭问题。
2. **会话学习**：只读同步历史会话和消息，选择高置信人工回复作为学习证据。
3. **策略审核**：对照上下文、人工回复和工具要求，编辑、批准或拒绝候选。
4. **已发布策略**：查看当前 Runtime 可召回版本，修订产生新版本，不覆盖历史。

人工填写答案不能直接进入 Runtime；必须先成为 `pending` 候选并审批发布。价格候选只能要求调用 `pricing.propose_quote` 或引用当前销售策略；库存候选只能要求查询状态并使用有货/无货措辞。旧回复策略内容在 v6 迁移中直接删除，保留 canonical 人工会话，重新按新契约提炼。

## 7. 同步和 no-send 边界

会话列表与消息同步仅调用既有只读 IM 接口，固定 `allow_captcha=false`。同 owner/account/conversation 使用锁、重叠窗口、远端消息唯一身份和事务后游标推进；同步 API 不提供发送方法，也不创建 Draft。

本轮开发运行态验收：

- 手动会话列表同步成功，抓取 41 条、更新 1 条；
- 手动单会话消息同步成功，抓取 14 条、去重 1 条；
- 浏览器触发的同步与后续 canonical 消息刷新请求均返回 HTTP 200；
- Debug 历史、Fixture 和旧回复策略已清空，canonical 会话与普通 message Run 保留。

## 8. API、UI 与审计边界

- 安全策略页右侧“规则模拟器”使用居中的大弹窗，不使用抽屉；它不调用模型、不创建 Run、Draft 或发送记录。
- 检查结果投影 `PASS/WARN/FAIL/SKIPPED`、规则、检查器路径、实际/期望摘要、缺失安全短语和确定性修正动作。
- 失败驱动修正只注入安全原因与允许公开的失败片段；保密类 evidence 固定脱敏。
- Debug、Execution Event、Tool Call 和 unanswered queue 均禁止保存完整 Prompt、reasoning、raw response、Cookie、Authorization、成本、硬底价和库存数量。
