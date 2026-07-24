# 项目级 Codex 工作规则

## 1. 项目定位与边界

- 本仓库是闲鱼运营后台，包含 Agent 草稿、商品查询、管理前端与多项既有业务模块。
- Agent 的草稿生成与自动发送均由 owner-scoped 全局配置控制且默认关闭；真实发送必须继续经过 Draft 状态机、Quote Guard、幂等和确定性结果审计，Debug 永不创建 Draft 或进入发送路径。
- Product Intelligence 必须按平台用户解析配置，不能回退到进程环境或其他用户的 Base URL。

## 2. 架构约束

- `common/agent/` 是 Agent Runtime、提示词和工具契约；`common/services/product_intelligence_service.py` 只做上游适配。
- `common/agent/product_tools.py` 是 Provider Schema、Runtime dispatcher 和 Debug 安全投影的唯一商品工具定义；`AgentToolGroup` / `AgentToolDefinition` 只管理服务端批准的工具组、映射和权限，不得在消费者侧另建硬编码工具表。
- `ProductSourceRouter` 是三个 `product.*` 工具访问当前用户全部已启用商品源的唯一出口；`active_product_source_id` 只保留为旧客户端的排序提示，不能作为访问或授权门槛。现有 Product Source 必须幂等映射为受管理工具组，只允许服务端批准的只读工具类型，禁止通用 HTTP Tool、任意代码、任意 Header secret 或任意写请求。
- `services/inventory-reverse/` 是商品库存采集站的唯一代码维护位置；开发 Compose 使用 `inventory-reverse-data` / `inventory-reverse-exports` named volume 并对宿主开放 18080，禁止重新依赖、构建或挂载已退役的外部 `wang_shang_guan_jia_po` 仓库。
- WebSocket 滑块浏览器必须通过 `run_isolated_browser_task()` 在可取消的独立进程组中运行；正常、超时和请求取消均须等待 worker 并显式回收其浏览器后代。禁止恢复跨线程 `Timer` 按命令行或 `user-data-dir` 强杀 Chromium；需要链接过期重取时，应在 worker 内用可序列化参数重建 provider。
- `ContextBuilder` 与 `xy_agent_execution_events` 共同提供可恢复的安全审计元数据；不得持久化完整 Prompt、reasoning_content、raw HTTP 或凭据。
- `xy_canonical_conversations` / `xy_canonical_conversation_messages` 是在线会话历史、Agent Context 和人工策略提炼的统一消息事实；Agent Run、Draft、Send Attempt 只作为 provenance 关联，不得再作为第二条历史消息注入。远端事实与本地来源字段必须按字段权威合并，来源未知的卖家历史只能保持 `probable_human` / `external_unknown` 低置信度，不能自动升级为可信人工。
- Agent Debug 是管理员显式触发的真实买家咨询模拟入口：即使 `enabled=false` 也可运行，但必须保持 `trigger_mode=manual`，不得创建 Draft 或进入任何发送路径。Agent 输出面向手机客服的自然中文纯文本；右侧轨迹只投影服务端持久化 Execution Events，并使用后端决定的安全错误码、retryable、处置建议与 correlation ID；不得展示模型思维链。
- Debug Fixture 仅限 development/test，必须按当前平台用户隔离并由服务端硬拒绝 production；它只为真实 `product.*` Registry/Router 链路提供有界虚构数据，不创建 Buyer、Cookie、Draft 或发送对象。
- 上游响应只可短暂存在于 adapter；模型、数据库摘要、普通业务 API 和 Debug 只可使用安全 DTO 白名单。owner-scoped 管理员商品目录 API 仅可增加本节明确批准的管理字段。
- 禁止任何成本、利润、上游 URL 或原始响应跨越商品工具安全边界。库存数字和映射自 `preprice` 的批发价格只允许在 owner-scoped 管理员商品查询投影中显示，不得进入模型、Tool Call、Execution Event、日志、持久化摘要或 Debug。

## 3. 开发与运行命令

- 后端测试位于 `backend-web/tests/`；从 `backend-web/` 以 `PYTHONPATH=..` 运行项目测试。
- 前端命令位于 `frontend/package.json`：`npm run test`、`npm run lint`、`npm run build`。
- `docker-compose.dev.yml` 是开发模式；基础 Compose 是持久化的 production-like 栈，禁止破坏 named MySQL volume。

## 4. 数据、兼容性与验收

- `xy_agent_tool_calls` 仅持久化安全参数摘要和安全结果摘要，不持久化原始上游响应。
- 商品源私网例外仅可由 development/test 服务端精确 allowlist 授权；前端不得提供绕过开关。
- 历史 Tool Call 读取必须防御性降级，禁止历史字段穿透 Debug 页面。
- 会话列表和消息同步只能调用既有只读 IM 接口；游标必须在事务成功后推进，同 owner/account/conversation 使用分布式锁和唯一身份幂等。真实发送、远端记录修改和为制造归因样本而发送消息均不属于同步能力。
- 会话同步首次必须持续回填全部可读取历史，触及页数上限时保存可恢复远端游标并明确标记 `partial`；首次回填完成后，每轮固定重叠读取前 1 天至本批次开始时刻。批量同步按当前 owner 的全部可用在线聊天账号和全部已发现会话执行，账号批次、会话列表和消息子运行都必须保存可展示状态，禁止把截断或局部失败写成完整成功。
- `xy_conversation_sync_runs` 的 `account_batch` 根运行是同步队列与可恢复运行状态的持久化事实，必须保存排队位置、当前阶段、会话进度、心跳、重试链和安全诊断；失活任务按心跳超时失败收口，周期调度有最小间隔，同账号只保留最新有限批次及其子运行。已不属于当前 `xy_accounts` 的账号别名、Canonical 会话、消息、游标和运行记录必须按外键安全顺序直接清除，避免遗留数据污染后续客服风格提炼。
- 会话同步管理 UI 使用屏内高密度工作台；任务队列、账号列表和会话列表均可折叠，异常任务默认展开并显示稳定错误码、原因、处置建议和受控重试入口。运行状态以服务端为准，前端不得用本地 loading 冒充任务事实。
- 人工回复策略候选只可使用高置信人工消息或实质性人工修改差异；AI、规则模板、unknown/probable、Debug、Fixture、测试、未发送 Draft 和撤回消息均不得作为人工经验。只有人工审核后形成的 owner-scoped 已发布版本可被 Runtime 按 intent/账号/商品/分类有限召回。
- Browser smoke 默认使用历史只读数据；当前任务明确授权时，只能创建隔离 Debug Session/Run，且不得创建 Draft、发送或调用非 Fixture 商品源。
- Agent 管理子页面统一使用全宽 `AgentPageShell`；Debug 工作台采用桌面三栏独立滚动布局，页面不得通过居中 `max-width` 或固定 Card 宽度浪费主内容区域。
- Agent 管理页面专项以亮色主题验收；页面标题下不放默认说明小字，需要长期说明时使用可聚焦的 Help Tooltip，警告、错误和未就绪状态继续显式展示。
- Agent 侧栏按“总览”“配置”“商品能力”“运行验证”分组；模型与凭据、回复策略、安全策略、商品数据源、商品查询、销售策略均为有真实内容的独立页面，旧 `/admin/agent/config` URL 只做兼容重定向。
- 商品查询页以分类树和主搜索为主要交互，并与三个 `product.*` 工具复用当前用户全部已启用 Product Source、`ProductSourceRouter`、Mapping Adapter 与 owner scope；跨源分类与商品 ID 必须使用稳定 source-scoped ID 路由。分类节点数量使用 `subtree_product_count`（当前节点及全部后代分类商品总数）；管理员列表可显示具体库存数量、单位和由受保护映射精确读取的 `preprice` 批发价格，但这些管理字段不得进入模型/Debug DTO；不得形成第二套字段语义、展示成本/最低卖价/利润/raw JSON 或直接嵌入外部库存页面。
- 销售策略中的公开运费、发货、售后和退货政策必须可编辑并进入版本化 Runtime 公开策略快照；卖家履约成本、利润率和硬底价仍只在服务端受保护边界内使用。
- Debug Session 重命名和归档必须保持 owner scope；归档只改变可见状态，不删除 Run、Execution Event 或其他审计数据。可重试失败的重新运行必须创建新 Run、保存 `source_run_id` 并保留原 Run，禁止覆盖历史。
- Debug Session 可选关联当前 owner 的闲鱼商品；Session 可更换关联，但每个 Run 必须保存当时的安全商品快照，商品下架或删除不能破坏历史审计。不得为 Debug 创建真实 Buyer、调用闲鱼接口或进入发送路径。
- Debug 工作台的栏宽和折叠只可作为本地 UI 偏好持久化；Session、Run、执行状态和业务事实始终以服务端为准。Timeline 不提供搜索或分类筛选，固定为“请求与运行环境”“模型决策与工具执行”“最终回复”。
- `xy_agent_execution_events.sequence` 是不可变底层审计顺序；`span_id` 标识一次 started/completed/failed 操作事实，`operation_index` 区分同类多次操作，`attempt` 仅表示重试。`AgentExecutionTraceProjector` 的连续逻辑 Step 是唯一用户流程编号；scope/config/context/intent 合并为“运行环境已加载”，失败只附着实际失败 Step，不创建重复失败根因。
- Timeline 主标题只使用“收到咨询请求、运行环境加载、上下文封装、模型调用、工具调用、回复安全校验、最终回答就绪”等稳定底层阶段；运行时业务含义只作副标题。同一 Provider Response 的并行工具调用投影为一个父 Step 和多个安全子调用，顺序调用仍保持独立 Step。
- Provider 已返回完整 `ANSWER` 时直接进入安全校验，不再额外生成相同回复；`CALL_TOOL`、`CONTINUE`、`ANSWER`、`CORRECT_ANSWER` 必须保持明确状态语义。
- 每个用户可见 Step 只展示 Event allowlist 生成的专属安全输入、处理、输出、耗时和指标；禁止 reasoning_content、完整平台系统 Prompt、Credential、Authorization、Cookie、raw response、成本或受保护价格。Debug 始终不创建 Draft、不发送。
- Debug 列表保持服务端分页，Execution Timeline 采用分段渲染；页面隐藏时降低轮询频率，恢复前台后主动刷新，已完成 Run 不持续高频轮询。
- Screenshot MCP 卡死属于验收工具限制，不得归因于产品能力；可用 DOM snapshot、布局测量、Performance、Console、Network 与 accessibility 证据补充，但不得把 snapshot 声称为截图。

## 5. 受保护内容与高风险操作

- 不读取/输出真实凭据、Cookie 或 `.env`；不得自动 Claim Legacy Credential。
- 未经明确授权不得改变 `enabled=false`、`trigger_mode=manual`、商品服务启用状态或工具授权。
- 不使用 `docker compose down -v`、`docker volume rm`、`git reset/clean/stash/restore` 或 push。

## 6. Git 与项目真相

- 涉及仓库工作先运行 `git status --short && git branch --show-current && git log --oneline -5`，并隔离用户既有改动。
- Product Tool Registry、安全 DTO、阶段状态或约束实质变化时同步 `docs/PROJECT.md`。

## 7. 价格安全边界

- 价格源映射只允许固定受保护语义；`cost_price` 等内部值只能由 `PricingPolicyEngine` 使用，不能进入 Provider、普通 API、Tool Call、Execution Event、日志或 Debug。
- 唯一可产生对外价格意图的工具是 `pricing.propose_quote`；所有公开报价必须绑定当前用户、会话、商品、数量、策略版本和商品源版本的有效 Quote。
- `QuoteBoundOutputValidator` 与 Draft 生成/编辑/确认边界必须 fail-closed；Prompt 只提供行为辅助，不能替代服务端底价与金额校验。
- 测试与验收默认不执行真实闲鱼发送、不启用草稿或自动发送、不自动 Claim Legacy Credential；仅在当前任务明确授权具体目标和范围时才可使用发送路径，且必须复用现有 Quote Guard。
- 商品事实必须由当前 Run 的商品工具证据 grounding；`V3`、`Pro`、`98` 等模糊型号不得无依据绑定品牌或系列，应优先澄清，或仅列出真实搜索候选并说明差异。
- 买家将商品名和型号拆成相邻多轮表达时，短型号补充必须触发当前 Run 的新搜索；不得把上一轮候选或 assistant 文本当作本轮型号证据。
- “不能反问”仅指“还有什么需要”“要不要别的推荐”等开放式无效追问；当零结果、多候选或买家明确表示型号不确定而无法定位具体商品时，允许最多一个聚焦品牌、系列、型号、规格、图片或链接的必要澄清问题。
- 自动报价只有在公开销售价语义和业务利润参数均已确认、Pricing Policy 启用并授权 `pricing.propose_quote` 后才可启用；否则只能用卖家口吻回复“这个价格我现在还拿不准”，不得给出金额。
- `cost_markup_v1` 只允许管理员选择 `recprice`、`costprice`、`dprecprice`、`preprice`，多个正值以 `max_positive` 聚合；旧 gross-margin 配置不得静默解释为成本加成。
- `required_profit_fen = max(ceil(cost_basis_fen * stage_markup_bps / 10000), minimum_absolute_profit_fen)`；`minimum_sale_price_fen = cost_basis_fen + required_profit_fen + seller_borne_shipping_cost_fen`。金额和百分比只能以整数 fen/bps 或 Decimal 计算，所有目标报价不得低于硬底价。
- Safety Policy 是 owner-scoped、versioned 的唯一运行规则来源；硬规则不可关闭，Run 保存 policy version/hash，Runtime、Validator、Execution Event 与 Debug Drawer 使用同一注册表。
- 一次模型输出只保存一个 canonical assistant message；`AgentReplyGroup` 可按全角分号保存 1～5 个安全片段供手机聊天 UI 展示，Timeline 与后续上下文仍合并为一个 assistant turn，且不得因此创建 Draft 或发送。商品搜索最多 8 个安全候选进入上下文；目录查询最多展示 4 个商品，全部商品放在同一个商品片段内并逐行展示，其他说明另起片段。
- 无法安全回答或只能诚实降级的 Run 必须保存 owner-scoped 回答盲区记录，保留买家原始消息、有限历史上下文和安全商品证据供人工审核；不得保存完整 Prompt、reasoning、raw response、凭据、成本或库存数量。人工补充答案必须先形成候选并审核发布，不能直接进入 Runtime。
