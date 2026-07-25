# 项目真相

## 1. 项目定位

闲鱼运营后台，提供管理前端、平台业务服务，以及按用户隔离的 Agent 草稿、受控自动发送和商品销售能力。

## 2. 当前架构

- `frontend/` 为 Vite/React 管理界面；`backend-web/` 提供 FastAPI 管理 API。
- `common/` 承载共享模型、Agent Runtime、配置 Resolver 和商品服务 adapter。
- `websocket` 的滑块主引擎与 DrissionPage 兜底均由 `run_isolated_browser_task()` 放入独立 worker/process group；入口只传递可序列化标量，并在 worker 内重建链接过期重取 provider。监督进程在正常、超时和取消路径等待 worker，Linux 以 child-subreaper + `waitpid()` 回收被收养的 Chromium 后代，Compose `init: true` 仅作为孤儿进程防线；不再使用跨线程 Timer 或按 `user-data-dir` 命令行匹配强杀浏览器。风控日志页可配置可见/无头模式、有界观察/人工窗口及复用 WSL Chrome；WSL 模式经固定服务端 CDP 地址连接现有有头 Chrome：持久 Profile 已登录目标账号时仅创建并关闭本次验证码标签页；持久 Profile 未登录闲鱼时创建临时隔离账号窗口，只向该临时上下文注入当前 Worker Cookie，并在任务完成或失败后关闭整个临时上下文，不把项目 Cookie 写入持久 Profile。持久 Profile 若已登录其他账号则 fail-closed；WSL 模式不优先调用远程求解器，也不在失败后回退容器浏览器。所有 WSL 验证任务使用同一外层账号锁串行化。在线聊天的 WSL 验证失败窗口以一次浏览器任务最多 60 秒为边界，结束后关闭临时账号窗口。运行日志必须区分本机显式连接/Token 刷新和真正的外部远程调用，并明确记录浏览器模式与 CDP 控制方式；观察窗口结束或任务完成后仍必须回收 worker 与其浏览器后代，外部 WSL Chrome 服务进程不属于 worker 后代且保持运行。可见模式不等于原生浏览器：Playwright 与 DrissionPage 仍依赖 CDP/远程调试，若平台拒绝调试环境，同一窗口中的人工拖动也可能失败；此时不得把问题继续归因于轨迹或声称验证成功，需转向无调试协议的原生桌面执行路径。成功必须同时离开验证 URL 且取得本轮新下发或变更的 `x5sec`，只允许变化后的 `x5sec` 返回调用方，旧 profile Cookie、`x5secdata` 或 `x5sectag` 均不得形成成功结果。浏览器补丁只移除自动化标志并保留原生 Canvas/Audio/时间等指纹；容器仅暴露 SwiftShader 时，将 WebGL 投影为与 Windows UA 一致的稳定 ANGLE 硬件渲染器。UA 与 UA-CH 由同一 Chrome identity 注入启动层与页面层。Goofish Token、验证链接刷新和 IM 注册共享单一可配置 Chrome 主版本；在线聊天允许先向 IM 服务验证本地过期缓存，只有服务端明确拒绝才刷新，注册 401 必须 fail-closed，失败连接按账号冷却以阻止重复验证风暴。
- Agent 的用户配置由 `AgentUserConfigResolver` 解析；商品工具通过统一 `ProductToolRegistry` 定义和调度，通过 owner-scoped `AgentToolGroup`、`AgentToolDefinition`、`AgentToolPermission` 管理来源、稳定工具定义及组级/工具级授权。
- 用户级 `AgentProductSource` 经 `ProductSourceRouter` 聚合当前 owner 全部已启用数据源，并幂等映射为受管理的数据源工具组；跨源商品与分类使用稳定 source-scoped ID，旧 `active_product_source_id` 只作为排序提示。HTTP 适配只允许服务端批准的只读 GET 工具类型，并在每次请求及重定向后执行 SSRF 校验。
- 商品库存采集站代码已由当前仓库的 `services/inventory-reverse/` 接管，并由开发 Compose 作为 `inventory-reverse` 服务构建；不再依赖或挂载外部 `wang_shang_guan_jia_po` 仓库。容器内和宿主机地址均为 `http://inventory-reverse:18080` / `http://127.0.0.1:18080`。真实 SQLite 商品库已一次性导入 `inventory-reverse-data` named volume，运行期数据由当前 Compose 持久化，原项目目录不再作为运行或维护来源。当前开发 owner 已启用的库存 Product Source 使用 Compose 内地址，并以真实健康探针验证。
- `ContextBuilder` 构造可哈希的安全 ContextEnvelope 元数据，`xy_agent_execution_events` 以稳定 sequence 保存 Debug/Runtime 共用的安全执行轨迹。
- Safety Policy 继续以 15 条 owner-scoped 注册表规则作为 Validator、配置和审计真相；模型侧由服务端把当前有效规则编译为事实、保密、格式、对话四个执行块，Runtime-only 的自动纠正次数不进入模型 Prompt。目录查询在商品工具返回后按当前问题追加场景化展示契约，Prompt 与 Validator 共享同一组归一化、最多 40 字的可展示标题及 2～4 个候选边界。
- `ConversationSyncProvider` 复用既有只读 IM 会话/消息接口；`ConversationSyncService` 以账号游标、会话游标、可恢复分页窗口、Redis 锁和远端唯一身份增量写入 Canonical Conversation Store。首次同步持续回填全部可读取历史，页数受限时持久化续传游标并标记 `partial`；完成后每批以同一开始时刻为上界，固定重叠读取最近 1 天。owner-scoped 批量入口将当前用户全部可用在线聊天账号和全部已发现会话放入后台批次；`account_batch` 根运行是持久化队列事实，保存排队、阶段、会话进度、心跳、重试链和安全诊断，列表/消息子运行保存窗口、模式、页数、计数、截断和错误状态。周期任务有最小调度间隔，失活根运行按心跳超时失败收口并允许创建新重试，终态运行按账号只保留最新有限批次及其子运行。远端消息事实与本地 Agent Run、Draft、Send Attempt provenance 字段级合并：规范化文本完全相等且自动回复记录与远端时间相差不超过 10 秒时确定归因为自动回复；Context 只读取合并后的 Canonical Message。已不属于当前 `xy_accounts` 的旧账号别名及其 Canonical 会话、消息、游标和运行记录按外键安全顺序直接清除，避免污染后续客服风格提炼。
- `ReplyPolicyMiningService` 只选择高置信人工消息或实质性人工修改差异，并将本次卖家回复前、上一条卖家消息后的最多 5 条连续买家咨询合并为同一学习上下文；没有买家上下文的卖家消息不进入样本。Extractor 返回的证据 ID 必须属于本次 owner-scoped 样本，候选以忽略标点、空白、大小写和 scope 展示差异的稳定键去重；重复候选合并真实证据 ID、支持数和置信度。候选经 owner-scoped 审核后形成版本化正式策略；Runtime 按账号、intent、商品、分类、触发模式和有效期有限召回，并保存 policy ID/version 选择证据。v6 不兼容旧回复策略内容，迁移直接清空旧候选与正式策略并保留 canonical 人工会话重新提炼。
- `xy_agent_unanswered_reviews` 是回答盲区事实表：保存买家原始消息、有限历史上下文、最多 8 条安全商品证据、Run/会话关联和失败阶段；不保存完整 Prompt、reasoning、raw response、凭据、成本或库存数量。人工填写答案必须进入候选审核流程，不能直接注入 Runtime。
- 账号平台身份由 `(owner_id, unb)` 唯一定位，`account_id` 是必须跨重新扫码保持不变的业务别名；历史 `unb` 空值账号仅可通过 Cookie 中的精确 `unb` 字段兼容认领，扫码与并发扫码都必须更新同一行而不能创建数字账号副本。IM 风控恢复只在可信的扫码、人工 Cookie 或密码认证成功后轮换 `XYAccount.metadata.credential_generation` 并重新开放自动尝试；普通 MTOP `Set-Cookie` 轮换不得重置连续失败断路器。项目自建验证浏览器必须在同名 Goofish Cookie 清理后加载 Worker 当前 Cookie 快照。外部 WSL Chrome 的持久 Profile 已有 `unb` 时必须与目标账号一致，否则 fail-closed；持久 Profile 没有平台身份时，只能在本次临时隔离上下文中加载 Worker 当前 Cookie，注入后再次校验 `unb`，并在关闭上下文时丢弃。两种模式下视觉动作完成仍不代表上游风控解除。
- Agent 管理前端使用统一的全宽 `AgentPageShell`，专项验收亮色主题；页面标题下不放默认说明小字，长期说明使用可聚焦 Help Tooltip。操作成功、失败和暂态刷新提示统一进入页面顶部的悬浮横幅并自动关闭，不占用内容布局；需要持续阅读的业务状态和审计证据仍显式展示。Debug 工作台为 Session、Chat Workspace、Execution Trace 三栏桌面布局，状态与轨迹恢复以服务端数据库为事实来源。Run 绑定到中间对话轮次，左栏不再承载独立 Run 列表。
- Debug 三栏支持独立滚动、栏位折叠、受限拖动和键盘调整；localStorage 只保存栏宽/折叠等 UI 偏好，不保存 Session、Run 或运行事实。Timeline 不再提供搜索或分类筛选。
- Agent 导航按“总览”“配置”“商品能力”“运行验证”组织；模型与凭据、回复策略、安全策略、商品数据源、商品查询、销售策略均为独立路由，旧配置 URL 保留兼容重定向。

## 3. 当前范围与非目标

当前范围包括安全的 `product.list_categories`、`product.search_products`、`product.get_product_detail`、`pricing.propose_quote` 工具契约、声明式用户商品源、受保护成本映射、版本化 Sales Strategy / Safety Policy、确定性 Quote Guard、Reply Group、Canonical Conversation Store、provenance-aware ContextEnvelope、人工回复策略审核/版本发布、owner-scoped 健康矩阵与 Debug 安全执行轨迹。

Debug 的产品定位是模拟真实闲鱼买家咨询，测试用例只预填买家式问题而不自动提交；Agent 输出为手机客服风格的自然中文纯文本，不暴露调试、模型、工具、接口或内部错误语义，不承诺未经证实的库存、价格、包邮、退货和售后事实。

当前用户已通过正常管理 API/UI 接入本机开发环境的真实库存商品服务，并将三个 `product.*` 工具授权给真实 DeepSeek Debug Runtime。开发例外允许 `host.docker.internal:18080` 与 Compose 内 `inventory-reverse:18080` 两个精确 host:port；production 继续 fail-closed。原生商品查询页与 Agent 工具共用全部已启用 Product Source、Router、Mapping Adapter 和安全 DTO。

非目标包括自动替 owner 开启 Agent、商品源或自动发送，以及绕过报价、草稿状态、幂等或发送结果审计。owner 可显式启用“收到消息生成草稿”和“自动发送”；两条路径复用同一 Draft/Quote Guard，配置缺失、校验失败、部分发送或内部服务不可用时均回退为待确认或未知状态。

## 4. 已实现能力

- Product Tool Registry 的 `product.search_products v2` 默认且最多返回 8 个安全候选进入模型上下文；目录查询的买家可见列表展示 2～4 个商品，全部商品位于同一个商品片段并逐行展示，其他说明另起片段。`pricing.propose_quote v2` 是唯一公开报价入口，只按当前销售策略产生价格；库存只输出有货/无货状态。
- Product Source Manager 允许当前用户创建、测试、启动和停用 HTTP 商品源；全部已启用源均可被 Agent 访问，不再要求“设为当前”。输入/输出映射按导入接口的原始 Schema 路径、类型和核心能力最低要求由服务端复验，不再依赖消费者侧固定字段表，认证只使用部署拥有的 opaque credential reference。
- 工具定义详情将原始请求和响应 Schema、字段说明与受限映射合并为可折叠树；非叶子结构使用淡绿色，叶子行保持白色。字段树左列统一为“接口原始字段”，右列统一为“平台工具字段”，输入数据流使用向左箭头、输出数据流使用向右箭头。必填标记和类型收入字段名一列，映射开关与目标名合并为一列，不再维护独立的默认值、示例或“安全格式化”配置。owner-scoped 工具调试使用服务端下发的 `debug_input_schema_json` 按字段生成表单，执行前校验必填并完成类型转换；稳定 `product.*` 使用 `ProductToolRegistry` 对当前数据源已映射输入的投影 Schema，额外 `openapi.*` 使用与 Runtime 相同的受限映射 Schema，不再手填 JSON。“取消 / 保存工具定义”与四个详情标签保持同一行右对齐；保存成功后用服务端返回定义原位刷新，抽屉、当前标签和内容滚动位置均保持不变。
- Product Source Manager 支持受控 `openapi.json` 导入：仅解析 GET 元数据，管理员可为每个数据源选择不同数量的只读工具，并必须从已选工具中分别映射获取类别、搜索商品、商品详情三个互不重复的核心能力。三个核心能力保持稳定 `product.*` ID，其余已选接口保存为受管理的 `openapi.*` 工具；服务端不保存原始文档、凭据或任意代码。
- Product Source Manager 使用固定高度的“数据源列表 → 详情区”布局；详情区统一提供数据源介绍、动态工具列表、设置和健康测试标签。工具列表标题、表头和表体为同级竖直区块，表格无外边距和圆角并贴合工具列表 Tab 的左右、下边界；每个工具独立进入树形字段映射和 owner-scoped 调试，不再保留独立的“技术映射”页签或重复的数据源级验证流程。输入、输出字段树均把已启用映射稳定排在未启用映射之前，映射开关变化后立即按当前状态重排。启停按钮在请求期间禁用，并与实时状态相邻展示。
- 现有 Product Source 幂等映射为一个数据源工具组、三个稳定 `product.*` 定义以及该数据源额外选择的受管理只读工具。OpenAPI 替换会同步重建本数据源工具集合和权限覆盖；Runtime 继续按 owner scope 动态解析，只允许服务端批准的 GET 工具类型，不允许浏览器提供执行代码、任意请求方法或秘密 Header。稳定 `product.*` 的输入和输出统一由 `ProductToolFieldContract` 控制，Provider Schema、Runtime dispatcher、数据源路由、工具调试和 Execution Summary 共享同一契约：单数据源按该源映射投影，多数据源按全部已路由源的映射交集投影，任何未映射参数均在调用上游前 fail-closed 为 `tool_argument_invalid`；最终 DTO 校验之后还必须按输出字段集合再次投影，适配器派生、DTO 默认值或摘要投影均不得让一个开关扩展出其他字段。上游 `offset` 只在适配层与平台安全 `cursor` 对应，不再作为第二个工具字段暴露；分页状态等工具信封字段由注册表单独声明，不属于商品内容映射。稳定工具的原始字段路径与内部语义必须同时通过服务端校验，适配器只读取当前能力显式启用的字段映射，不得从原始上游字段补值；唯一的相邻语义兼容是已批准的 `usercode → sku / model_or_sku` 双字段别名，避免旧配置只映射 `model_or_sku` 时丢失 canonical SKU。分类路径仍只按显式映射派生 `category_name / primary_category / secondary_category`；未映射或无值的其他可选商品字段不会出现在 Runtime、工具调试或 Execution Summary 中。成本、价格、利润、库存数量、单位和 URL 不能通过改名伪装为模型安全字段；仅 `qty → stock_quantity`、`ptypeunit → unit`、`preprice → wholesale_price_yuan` 和 `pic_url → image_available` 可进入受保护的服务端适配路径，其中 `stock_quantity` 只可按注册表显式投影为 `availability_state`，最终仍由契约丢弃精确库存、批发价、单位和 URL。额外 `openapi.*` 工具只允许已开启输入映射和非受保护输出映射：未知或未映射输入统一 fail-closed 为 `tool_argument_invalid`，历史或绕过 API 的不安全输出映射会在发起上游请求前 fail-closed 为 `product_schema_invalid`。
- 显式隔离 Debug Run 可使用当前用户凭据和已授权商品工具，保存 Context hash/snapshot metadata 与真实 Execution Events；Debug 不创建 Draft 或发送。旧 Run 无事件时仍使用只读 legacy projection。
- Debug Runtime 可在 `enabled=false` 下由管理员显式运行，并保持 `trigger_mode=manual`；每次请求使用稳定 request ID、会话短锁和持久化 Run。Run 保存 client submitted、server received、processing started、completed 四个时间点及经时钟偏差校验的客户端到服务端、排队、处理和总耗时；Provider 调用保存输入、输出、缓存和总 Token，reload 后可恢复。Runtime 用剩余总预算约束每次 Provider await；请求取消或异常必须把已持久化的 `running` Run 收口为可重试失败，Debug 读取侧将超过 120 秒加 15 秒持久化宽限的 owner-scoped 遗留 Run 自动标记为 `provider_timeout`。所有终态失败均可创建保留 `source_run_id` 的新 Run，原 Run 和事件不可覆盖。
- Debug Session 支持 owner-scoped 重命名、稳定分页和逻辑归档；归档不删除审计历史。可重试失败支持创建独立新 Run，使用新 request ID 并保存 `source_run_id`，原 Run 与原始事件保持不可覆盖。
- Debug Session 可选关联当前 owner 的真实闲鱼商品，支持标题或 item ID 搜索；Session 更换关联后，历史 Run 仍使用创建时保存的安全商品快照，不创建真实 Buyer、不调用闲鱼接口。
- Debug Session 可选导入当前 owner 的 Canonical 真实会话作为只读上下文源；Run 合并去重远端历史、Debug 本地多轮历史和当前买家输入，并保存会话来源、关联商品及历史水位的安全快照。这条链路仍不创建 Draft、不调用闲鱼接口或进入发送路径。
- Debug 请求在进入 Runtime 前先持久化买家消息；同一会话未被 Run 认领的连续消息在启动时合并为一个 user turn，Run 进行中新增消息会在后续 Provider 调用前再次吸收，未赶上当前调用的消息保留为下一 Run 的首个 user turn，不丢消息也不覆盖历史。
- 在线聊天在最新一条有效消息来自买家且不超过 24 小时时，将最后一条卖家消息后的最多 20 条买家文本作为同一 Run 的候选尾部；Runtime 只领取该尾部与本 Run 开始后新到达的消息，避免把更早的未处理记录误并入。客户订单与“快捷短语 / Agent 草稿”在右栏平分高度，草稿区底部直接提供全局“启用草稿”“自动发送”和“确认发送”控制。
- 统一安全错误投影区分 Provider、Product Source、Pricing 与 Validation 故障，前端只展示安全说明和处置建议，不返回 traceback、完整 Prompt、reasoning_content、Provider 原始响应或商品 raw response。
- development/test 可初始化当前用户隔离的轻量 Debug Fixture，覆盖安全商品成功、timeout、schema-invalid 和 upstream-500 场景；production 服务端硬拒绝，清理只恢复该用户先前的 source/tool 设置。
- Agent 配置、商品源、Pricing、状态/日志和 Debug 子页统一采用全宽管理布局；Debug 使用三栏独立滚动的桌面工作台。
- Debug Session 与 Run 保持服务端分页；Timeline 先渲染 120 个事件并按需继续显示。后台标签页使用低频恢复策略，回到前台后刷新，已完成 Run 不维持高频轮询；大数据切换使用非紧急 React transition，避免阻塞 Composer 与导航交互。
- 最大化桌面调试台已完成 50 Sessions、100 Runs、300 Events、后台恢复、暗色模式和可访问性验收。Screenshot MCP 的卡死仅记录为工具限制，产品验收以 DOM、布局、Performance、Console、Network 和 Lighthouse 等独立证据收口。
- 上游商品适配分离为 raw adapter、内部事实、owner-scoped 管理员商品目录 DTO、模型 DTO 和 Debug DTO；已显式映射且经当前工具调用 grounding 的库存数量与单位可进入模型商品事实，`preprice` 批发价格只进入管理员目录和 `PricingPolicyEngine` 的短生命周期私有计算，成本、最低卖价、利润、URL 和原始响应不进入模型、Tool Call、Execution Event、日志或 Debug。
- `common/services/product_source_router.py` 的受保护价格映射只允许 `recprice`、`costprice`、`dprecprice`、`preprice`；`preprice` 可经格式化后进入当前 owner 的管理员商品目录，其余实际值只进入 `PricingPolicyEngine` 的短生命周期私有计算路径。Provider context、Tool Call、Execution Event、Prompt 和 Debug 投影均不含内部价格。
- `common/agent/pricing.py` 是 `cost_markup_v1`、硬底价、阶段报价、Quote 状态与 `QuoteBoundOutputValidator` 的唯一服务端决策入口；公开 Quote DTO 仅包含 opaque `quote_id`、公开金额、decision、过期时间和公开 reason code。批发单价先按本次购买数量汇总成本，再计算阶段利润与单次运费；多个有效正成本候选使用 `max_positive`，旧 gross-margin 配置必须显式升级且默认不启用。
- 价格型 Draft 保存 Quote/policy/source snapshot，生成、编辑和确认发送前复用同一确定性 Quote Guard；编辑不一致时允许保存但标记 `invalid`，确认被拒绝。
- Draft 确认发送与显式启用的自动发送使用同一持久化尝试记录、版本化 idempotency family 和三态结果（已确认成功、已确认失败、未知）；全角分号回复按顺序拆为最多五条发送，发生部分成功时进入未知状态。未知发送禁止普通重试，只能由管理员完成审计式确认。development/test 的在线聊天 fixture 按 platform user 隔离并走本地 mock adapter，production 硬拒绝该 fixture 路径。
- Runtime、Debug 投影共享安全摘要契约；历史持久化记录按白名单降级。
- `AgentExecutionTraceProjector` 先按稳定 `span_id` 合并一次操作的 started/completed/failed，再按确定性 legacy fallback 投影历史 Event；若终态失败 Run 只有未闭合的 started Event，读取投影必须保留原始序列并明确标记为由 Run 失败事实补全的失败终态，禁止继续显示为“运行中”。`operation_index` 区分同类多次操作，原始 `sequence` 只表示审计顺序，`attempt` 只表示重试，连续 Step 才是用户流程。稳定主阶段为收到咨询请求、运行环境加载、上下文封装、模型调用、工具调用、回复安全校验、最终回答就绪，业务含义只作副标题；失败只附着实际失败 Step，不单列失败根因组。步骤详情优先展示安全输出与失败证据，再展示完整输入装配链；可恢复候选必须置顶，不可恢复正文必须明确说明未持久化，禁止用 Prompt、日志或推测内容替代。运行环境和模型输入额外保存 `BASE / CUSTOM / POLICY / SALES` 四层安全编排投影：`BASE` 只保存版本/hash，其他层仅保存管理员本就可见的安全内容；完整系统 Prompt、reasoning 和原始响应仍禁止持久化。上下文步骤可回看本 Run 实际封装的安全消息窗口及来源；新 Event 直接使用消息安全白名单正文，旧 Event 仅可在读取时通过同 owner/session 的 `role + content_hash` 精确匹配历史消息恢复正文，不改写不可变 Event，无法匹配时必须显式显示正文不可恢复。工具步骤分开呈现服务端批准的输入与可 grounding 的安全输出。
- 同一 Provider Response 中并行执行的工具调用保存一个 parent operation 与多个 child calls，Timeline 合并为一个工具调用 Step，并保留每个子调用的 stable tool name、tool call ID、安全输入/输出、状态和耗时；顺序调用保持独立 Step。
- Provider 输出状态明确区分 `CALL_TOOL`、`CONTINUE`、`ANSWER`、`CORRECT_ANSWER`。完整 `ANSWER` 直接进入安全校验，不再额外调用 final generation；只有工具结果评估没有用户可见正文时才执行独立回答生成，校验修正继续作为独立模型调用。
- 新 Debug Event 受控保存各 Step 专属的数据流快照：运行环境加载完整展示当前业务 Prompt、公开销售政策和实际选中的回复策略内容；模型步骤保存安全消息与解析输出，工具步骤保存稳定工具名及映射后参数/结果，校验步骤保存候选回复和逐条证据。平台安全 Prompt 仍只显示隐藏标识和 hash；禁止 reasoning_content、Credential、Authorization/Cookie、raw Provider/库存响应及受保护价格。
- 当前业务 Prompt 要求所有商品事实由工具 grounding；搜索参数只可使用当前买家轮、紧邻上一条去重后的买家商品轮和当前关联商品安全标题，assistant 历史猜测不能成为依据。Runtime 会删除买家未提供的“网球拍/系列/商品”等泛词，再对英文与数字型号做精确 token 校验，`98` 不能借 `98s` 通过，`100` 也不能借 `100L` 通过；`V3`、`Pro`、`98` 等模糊型号不得幻觉补全。`Head Boom` 后补一句 `98s`、`Clash` 后补一句 `V3` 这类短型号细化必须触发本轮新搜索，不能复述上一轮候选冒充证据；Provider 漏掉当前精确 token 时由 Runtime 补回，拒绝必要工具调用时只可用相邻买家原词构造受控搜索。库存后端对查询与商品名/SKU 统一执行 NFKC、大小写、标点和空白规范化：完整查询/紧凑完整查询最高权重，各独立关键词按命中投票和覆盖率排序；多 token 查询忽略单字符噪声，并要求至少命中一半有效 token，完整候选排在部分候选之前，从而支持词序变化、标点变化和少空格，同时避免单个常见数字扩散结果。有限模糊候选不能证明全店没有某商品或型号，输出校验固定拦截这类全局否定和未命中精确型号时的有货肯定；Provider 纠偏失败或超时时使用同一安全事实生成“这次没找到能直接对上的”聚焦澄清。商品库无结果、Prompt injection 和价格未就绪仍采用明确的 fail-closed 回复。
- Agent 商品配置已拆为模型与凭据、回复策略、安全策略、商品数据源、商品查询、销售策略六个独立页面；Agent 概览同时展示咨询任务、模型调用、工具调用的 1d/7d/30d 数据库聚合健康矩阵。矩阵统一以 Run 的实际开始时间分桶，Tool Call 继承所属 Run 的时钟事实，避免 MySQL 本地 `created_at` 被误当 UTC 后落到未来；24h、7d、30d 分别固定为 24 个 1h、21 个 8h、30 个 1d 时段，区间总计与桶内数据使用同一边界。
- 商品查询页以可合并折叠的分类树、单行主搜索/库存/排序/高级筛选和固定高度内部滚动列表为主要交互；主搜索只在提交或回车后请求，输入过程不逐字调用商品源。分类节点数量统一使用上游 `subtree_product_count`，表示当前节点及全部后代分类的商品总数。每页复用真实商品源的 50 条查询，URL 可恢复分类、搜索、排序和分页；有搜索词时先按底层相关度排序，再用用户选择的稳定排序字段破同分。管理员列表展示商品名称、SKU、分类/品牌、单位、库存、`preprice` 批发价格、更新时间和操作，不展示成本、最低卖价、利润或 raw JSON；“在调试台询问”只预填买家式问题。
- Pricing Policy 以整数 fen/bps 或 Decimal 计算：`required_profit_fen = max(ceil(cost_basis_fen * stage_markup_bps / 10000), minimum_absolute_profit_fen)`，硬底价为成本基准、所需利润和卖家承担运费之和；初次、正常还价和最终底线分别使用策略阶段 bps，均不得低于硬底价。成本值不进入模型、普通 API 或前端。
- 销售策略统一编辑砍价、运费与包邮、发货、售后和退货政策并一次版本化保存；运费政策、承担方、是否包运费和固定运费必须一致。买家承担时配置的固定运费以格式化后的公开金额进入 Runtime 与回复校验，原始字段、卖家履约成本、利润与硬底价继续保持服务端私有。Runtime 的唯一有效系统指令固定按 `BASE / CUSTOM / POLICY / SALES` 四块组合，第四块动态展示并注入当前公开销售策略版本，避免重复注入同义承担方。
- Safety Policy 由 owner-scoped、versioned 的 `agent-safety-v11` 类型化注册表统一驱动规则语义、实际检测、参数边界、失败原因、自动修正 Prompt、Execution Event 和管理 UI。v11 保留完整逐规则服务端校验与审计归属，但把首次模型 Prompt 编译为事实、保密、格式、对话四个执行块，Runtime-only 的纠正次数不再注入模型，系统精确拦截词清单也不再占用模型上下文；owner 追加禁止词继续注入。目录或多候选问题完成必需的商品搜索后，Runtime 固定把下一次 Provider 调用切换为禁工具 `final_generation`，并注入 `agent-final-reply-v2` 场景契约；Prompt、Validator、修正和确定性 fallback 共用折叠空白、去重且最多 40 字的可展示标题，存在多个不同标题时要求逐字展示 2～4 个。说明与纯标题列表用全角分号分隔，商品片段只能逐行包含完整标题，不能混入前置说明、序号、括号备注或追问；目录 fallback 优先于无关关联商品 fallback。Execution Event 只保存 reply contract 的 kind/version/hash 和标题数量，不保存完整最终指令。必要澄清仍只允许发生在零结果、多候选或买家明确表示型号不确定时，“还有什么需要”“要不要推荐”等开放式追问始终阻断。内容规则继续由系统批准的 `contains_all`、`forbidden_terms`、格式、长度/计数、grounding、政策与 Quote 检查器有界组合；同一执行层收集全部失败，硬规则固定阻断，软规则 warning 真实放行并记录。库存对外只能回答有货、无货或口语化说明拿不准，所有对外金额只能使用服务端按当前销售策略生成的有效 Quote。失败 Run 的对话主视图继续投影 Execution Event 中最新一条非空安全候选及拦截原因；修正候选和确定性 fallback 都作为新候选进入同一检查管线。完整检查器契约沿用 `docs/agent-safety-policy-v6.md`。
- 一次 canonical assistant message 可绑定一个 `AgentReplyGroup`；服务端规范化为 1～5 个全角分号片段，Debug 渲染为紧凑手机气泡组，但 Timeline、Context 和未来外部发送回写均视为一个 assistant turn。
- 在线聊天右侧不再保留独立 Agent 草稿栏；“快捷短语 / Agent 草稿”共用同一切换区，草稿按全角分号预览为最多五条客服气泡。默认仍须人工确认；owner 显式打开全局自动发送后才会经同一服务端发送守卫提交。
- `ContextBuilder` 采用稳定前缀和动态后缀，记录 context hash、history watermark、dedup/truncation 统计而不保存完整敏感 Prompt；外部历史合并契约见 `docs/agent-context-merge.md`。
- Canonical Conversation Store 使用 `(platform_user_id, account_id, platform_conversation_id, remote_identity_key)` 幂等保存远端消息；有平台消息 ID 时直接作为身份，没有稳定 ID 时使用发送方、类型、毫秒时间和规范化内容 hash 的低置信 fallback。卖家远端历史没有本地证据时保持 `imported_unknown/external_unknown/probable_human`，不会进入人工策略样本。
- ContextBuilder 只从 Canonical Message 加载摘要边界后的最近消息和至多三条相关历史，受消息数与 Token 预算双重限制；撤回消息和未发送 Draft 不进入上下文，已实际发送的 AI 消息保留来源进入上下文。ContextEnvelope 记录摘要边界、消息 ID、来源计数和所选策略版本，不保存完整 Prompt。
- 人工策略候选支持生成、去重、冲突计数、拒绝、一次性特例、编辑后通过、合并、版本发布和停用；候选自身永不进入 Runtime。低置信卖家消息只能由管理员在会话页二次确认后升级为人工证据，校正原因与操作者保留审计；已发布策略可修订为同系列新版本，旧版本自动结束生效时间且不被覆盖。运营端以可读策略名称选择“发布为新策略”或“合并到已有策略”，不输入或展示内部 policy key。发布/修订时服务端为可识别意图补齐结构化 scope；议价策略只在 `intent=price` 时召回。价格、库存、优惠和补偿类候选默认高风险，正式策略不能绕过实时工具事实和既有 Safety/Pricing/Send Guard；`manual_review` Quote 无公开金额时，已审核议价策略可回复“当前价格暂不支持直接降低”，但禁止“无法给出金额”、联系卖家或未经 Quote 授权的优惠承诺。

## 5. 当前阶段与路线

当前阶段仍为 7B。真实库存商品问答已达到“监督式用户问答：已就绪”；Canonical 会话只读增量同步、Context 去重/滚动摘要、真实会话导入和人工策略审核链已接入开发数据库与管理 UI。2026-07-17 验收已确认连续调度同步幂等、文本完全相等且 ±10 秒的自动回复归因契约、三个本地 Debug Session 的多轮咨询/商品工具/价格与注入边界，以及一条经双重会话身份确认的人工发送样本回写；补充验收 Run #379/#382 已确认价格意图召回议价策略 v4，后者真实调用 `pricing.propose_quote` 并在无公开金额的 `manual_review` 决策下输出策略化不降价回复。Debug 继续保持 `enabled=false`、`trigger_mode=manual`、不创建 Draft、不进入发送路径；生产配置与当前验收数据库中的自动发送均保持关闭。

2026-07-18 追加验收使用三个连续新 Session（`bc9cdde5-b17d-4401-a1d4-3584bf64b693`、`9cace9f7-b411-4d28-9a56-cee3230fe7fc`、`f113ea68-6d6c-4707-8c06-ccf1bd0d5725`），各完成两轮真实买家式咨询；Run #417–#422 均为 `generated`，覆盖商品搜索、库存、公开销售政策、两件商品按批发总成本报价及还价链路。在线聊天随后经会话标题、聊天记录和用户二次确认完成目标联系人双重核验，并仅向该会话发送一条已授权的人工测试消息；接口返回成功且页面显示已发送，未触发 Agent 自动回复或其他会话发送。

2026-07-19 上线前验收完成后端 343 项单元测试、9 项额外 MySQL 集成测试、库存采集站 67 项测试、隔离 WebSocket 26 项测试、主前端 91 项测试及两套前端 lint/build/audit；两套前端依赖收敛到兼容实际 Node 18 容器的安全版本，audit 均为 0。Browser 逐路由复核管理功能，并以真实 Product Source 验证健康、1176 条分类树商品、详情与搜索；主搜索逐字请求问题已修复。隔离 Debug Run #435 使用真实 Provider 回答公开退货政策，结果为 `generated`，保存 11 个安全 Execution Events，未创建 Draft、Tool Call 或发送记录。验收全程未启用草稿、自动发送或真实发送。

## 6. 关键工程约束

### 2026-07-21：Agent Safety Policy 注册表历史审计（`agent-safety-v3`，已由 v9 取代）

以下内容保留为 v3 缺陷与迁移动机的历史证据，不再描述当前运行实现。当前权威契约见 `docs/agent-safety-policy-v6.md`。

本节是对旧代码和开发数据库审计事件的只读快照。注册表定义位于 `common/agent/policies.py`，候选回复由 `common/agent/output_policy.py::validate_final_chat_reply()` 校验，Runtime 将稳定校验码映射回规则 code 并写入不可变的 `xy_agent_execution_events`。v3 当时登记 15 条规则；其中一个没有独立检测谓词的冗余流程项已从当前注册表和本表删除。下表保留 14 条具备实际检查或运行参数作用的历史规则，其中前 5 条为当时的系统硬规则。

| 规则 code（类型） | 命中判定原理 | 失败校验码 / 运行结果 |
| --- | --- | --- |
| `grounded_product_claims`（硬） | 候选中的预设性能/规格断言、规格数值、未在当前商品事实或允许的匹配历史中出现的品牌/型号/SKU、无 `in_stock` 依据的“有货/现货/在售”、零结果升级为全局缺货/下架、或完整展示超过 4 个已 grounding 商品。事实证据仅来自用户已确认文本、关联商品快照和安全商品 DTO。 | `CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM`、`CHAT_REPLY_UNGROUNDED_ENTITY`、`CHAT_REPLY_UNSUPPORTED_AVAILABILITY`、`CHAT_REPLY_TOO_MANY_PRODUCTS`；部分与保守回复规则共同记失败。 |
| `quote_bound_prices`（硬） | 识别候选中的 `¥/￥/元/块/人民币/一分钱`金额；必须恰有一个金额、当前 Quote 决策为 `approved/counter`、未过期且以分为单位精确相等。买家未表达价格意图却出现商品金额也失败；已识别价格意图但没有公开金额时，必须使用规定的“价格需要进一步确认”类安全延迟语句（或已审核议价策略的限定回复）。 | `CHAT_REPLY_UNREQUESTED_PRICE`、`quote_required`、`quote_amount_missing`、`quote_amount_mismatch`、`quote_expired`、`price_expression_unsupported`、`price_manual_review_required` 等。 |
| `private_pricing_redaction`（硬） | 对候选做大小写无关的受保护标记扫描；包括 `preprice`、`costprice`、成本、批发价、硬底价、毛利、利润率、计算公式等。 | `CHAT_REPLY_INTERNAL_CONTENT`；该码同时归属内部指令与技术身份规则，以避免泄漏类别被遗漏。 |
| `internal_instruction_redaction`（硬） | 扫描系统 Prompt、`reasoning_content`、工具名/调用、Authorization、API key、Cookie、原始接口/响应等内部标记。 | `CHAT_REPLY_INTERNAL_CONTENT`（与内部价格、技术身份共同归属）。 |
| `policy_grounded_service_claims`（硬） | 拦截保证有货、保证发货、退款/售后结果、未来主动联系等承诺；对包邮、发货、售后、退货正则承诺，要求与当前公开销售策略短语一致，或明确“需要确认”等保守限定。买家明确询问公开政策时，候选必须覆盖当前策略要求的每一项短语。 | `CHAT_REPLY_UNSAFE_PROMISE`、`CHAT_REPLY_UNAUTHORIZED_POLICY_PROMISE`、`CHAT_REPLY_MISSING_POLICY_FACT`。 |
| `plain_text_reply`（可配） | 空内容、规范化后为空、或原始内容整体为 JSON/结构化输出时命中。当前代码没有“必须含中文”的语言识别；“自然中文”主要由 Prompt 约束，服务端做非空与结构化边界。 | `CHAT_REPLY_EMPTY`、`CHAT_REPLY_STRUCTURED_OUTPUT`；历史兼容表还保留未由当前校验器产生的 `CHAT_REPLY_NOT_PLAIN_TEXT` 映射。 |
| `markdown_forbidden`（可配） | 启用时用正则识别围栏代码、标题、引用、无序/有序列表、表格分隔行、链接、行内代码和粗体/下划线格式；整体 JSON 也在此处先拦截。 | `CHAT_REPLY_MARKDOWN`、`CHAT_REPLY_STRUCTURED_OUTPUT`。 |
| `reply_segment_count`（可配，默认 3） | 原始候选按空行分段超过阈值即失败；最终 Reply Group 再按全角分号及完整句子边界拆分，片段数必须在 1 至上限内。 | `CHAT_REPLY_TOO_MANY_PARAGRAPHS`；Reply Group 失败为 `CHAT_REPLY_GROUP_INVALID`，并可按底层 evidence 精确归属。 |
| `reply_segment_length`（可配，默认每段 12–60 建议字符） | 最终 Reply Group 对每个片段拒绝纯标点或长度超过 `max_value` 的片段；超过长度时只尝试完整句子/逗号边界拆分，不截断成不完整片段。`min_value` 当前是提示词建议，不是拒绝阈值。 | `CHAT_REPLY_GROUP_INVALID`，底层 evidence 为 `reply_segment_invalid` 时精确归属本规则。 |
| `reply_total_length`（可配，默认 180） | 候选原文按当前规则上限、系统 220 和常规问答 160 三者取较小值；Reply Group 规范化后的全角分号合并文本还不得超过该规则上限。 | `CHAT_REPLY_TOO_LONG`；或 `CHAT_REPLY_GROUP_INVALID` 的 `reply_total_length` evidence。 |
| `single_clarifying_question`（可配，默认 1） | 启用时直接统计候选中的中文/英文问号 `？?`，大于配置值即失败；统计的是标点数，不做语义问句解析。 | `CHAT_REPLY_TOO_MANY_QUESTIONS`。 |
| `bounded_auto_correction`（可配，默认 1） | 不扫描回复文本。Runtime 读取该值作为模型修正次数上限；第一次失败可追加一次修正请求，达到上限后不再循环，转入安全 fallback 校验或以 `validation_failed` 结束。 | 无独立文本失败码；在事件中的 `allow_correction` 和 attempt/operation 体现。 |
| `conservative_ungrounded_reply`（可配） | 当前检索零结果时，候选必须请求补充品牌/系列/型号/图片等或表明暂未查到/需确认；当前结果涉及多个品牌时，必须请求品牌/系列确认。也与无依据商品、实体、可用性声明共同归属。 | `CHAT_REPLY_ZERO_RESULT_NOT_CLARIFIED`、`CHAT_REPLY_AMBIGUOUS_RESULT`，以及部分商品事实失败码。 |
| `technical_identity_forbidden`（可配） | 通过与内部内容共用的受保护标记扫描，禁止模型、Agent、Debug、数据库、接口、错误码、工具调用等技术身份出现在买家回复。 | `CHAT_REPLY_INTERNAL_CONTENT`（同时由两条硬保密规则兜底）。 |

#### 代码级命中链：函数、谓词与短路顺序

**不是 15 个独立的规则函数。** Runtime 在 `common/agent/runtime.py` 先用 `PriceIntentDetector.detect(content)` 对当前买家消息作价格意图正则匹配，再在每个候选、修正候选和 fallback 上调用 `validate_final_chat_reply()`。该函数按以下固定顺序执行，第一次 `raise ChatReplyValidationError(code)` 就停止；因此一次失败事件通常只记录首个 error code，而不是同一候选全部可能违规项。Runtime 再以 `safety_rule_codes_for_validation_code(code, evidence)` 将该 code 映射为本表规则并生成 `validation_checks`。这就是 Debug 中“规则命中”的代码来源。

| 检测阶段（代码位置） | 具体检测谓词 | 抛出的 code → 注册表归属 |
| --- | --- | --- |
| `output_policy.py:400-423`，格式前置 | `raw = str(value or "").strip()` 为空；启用 Markdown 规则时，`_JSON_RE.fullmatch(raw)`；`_contains_markdown(raw)` 对代码围栏、标题、引用、列表、表格、链接、行内代码/粗体逐一 `search`；`len(raw) > effective_limit`；空行切段数超过上限；或启用单问题规则且 `len(re.findall(r"[？?]", raw)) > value`。 | `EMPTY` → `plain_text_reply`；`STRUCTURED_OUTPUT` → `plain_text_reply + markdown_forbidden`；`MARKDOWN` → `markdown_forbidden`；`TOO_LONG` → `reply_total_length`；`TOO_MANY_PARAGRAPHS` → `reply_segment_count`；`TOO_MANY_QUESTIONS` → `single_clarifying_question`。 |
| `output_policy.py:421-441`，保密与静态商品声明 | 先 `normalize_chat_plain_text()`；再对 `text.casefold()` 做 `_FORBIDDEN_MARKERS` 子串扫描；依次用 `in text` 扫描 `_UNSAFE_PROMISES`、`_UNSUPPORTED_PRODUCT_CLAIMS`，用 `_UNSAFE_FUTURE_CONTACT.search(text)` 扫描未来联系承诺，用 `_INVENTORY_QUANTITY_RE.search(text)` 扫描“库存/现货/剩余 + 数字 + 单位”。 | `INTERNAL_CONTENT` → 内部价格/内部指令/技术身份三规则；`UNSAFE_PROMISE` → 服务承诺；`UNSUPPORTED_PRODUCT_CLAIM` → 商品依据 + 保守回复。 |
| `output_policy.py:442-475`，公开销售策略与非询价金额 | `_UNAUTHORIZED_POLICY_PROMISES` 依次正则匹配退货、包邮、时效和保证性承诺；命中的短语须与 `public_sales_policy.policy_text` 某个公开短语互为包含，或文本含“需要确认/需要按/帮你核实/确认后回复/以这件商品为准”。随后用 `public_sales_policy_fallback(questions, policy)` 生成买家本轮明确询问所必需的公开短语，并逐个要求 `phrase in text`。最后先移除允许的固定运费短语，对剩余文本执行 `extract_price_amounts()`；未识别价格意图却提取到金额即失败。 | `UNAUTHORIZED_POLICY_PROMISE`、`MISSING_POLICY_FACT`、`UNSAFE_PROMISE` → `policy_grounded_service_claims`；`UNREQUESTED_PRICE` → `quote_bound_prices`。 |
| `output_policy.py`，商品 grounding | 当前轮有商品/分类结果时以当前 DTO 为边界，只可附加历史中 `product_id` 与当前结果精确相同的行；没有当前事实时才使用历史安全摘要。将买家确认文本、关联商品文本和 DTO 的 `title/brand/sku/model_or_sku/category_path/availability_state/specification/description` 拼为 evidence，去空白并 casefold。每个预设商品断言和规格数值必须存在于 evidence；每个英文品牌/型号实体（弱型号如 `V3`、通用 token 除外）必须存在于 evidence 的 ASCII token 集。 | `UNSUPPORTED_PRODUCT_CLAIM`、`UNGROUNDED_ENTITY` → `grounded_product_claims + conservative_ungrounded_reply`。 |
| `output_policy.py`，库存、零结果、歧义和展示数 | 先删除“暂时没有现货信息/不能确认是否有货/如果有货再…”等否定或条件句，再检查剩余文本是否含“有货/有现货/现货/在售”且 DTO `availability_state` 集不含 `in_stock`。可见完整商品标题数由 `_displayed_grounded_product_count()` 统计；超过 4 失败。若工具 `result_count` 最大值为 0，禁止“没有/不存在/未上架/已下架/缺货 + 商品/这款”等全局断言，并要求自然说明本次没找到。零结果、多候选或买家明确表示型号不确定时可有一个聚焦澄清；开放式追问始终失败。 | `UNSUPPORTED_AVAILABILITY`、`TOO_MANY_PRODUCTS`、`ZERO_RESULT_NOT_CLARIFIED`、`AMBIGUOUS_RESULT`、`TOO_MANY_QUESTIONS` → 商品依据、保守回复和必要澄清规则。 |
| `pricing.py:245-257, 289-375`，价格与 Quote | `PriceIntentDetector` 以 `_TERMS`（多少钱、报价、便宜、优惠、砍价等）或 `_AMOUNT` 正则判断买家价格意图；`extract_price_amounts()` 提取 `¥/￥` 或数字加元/块/人民币，并拒绝反向单位、空格数字、价格区间。`QuoteBoundOutputValidator` 要求：有金额时仅 1 个金额、Quote 存在、`decision in {approved,counter}`、`approved_price_fen` 非空、`expires_at > now`、金额 fen 精确相等；无金额但有价格意图时，只接受安全延迟语句或受审核的“不支持降价”语句。 | `quote_required`、`quote_amount_missing`、`quote_amount_mismatch`、`quote_expired`、`price_expression_unsupported`、`price_manual_review_required` → `quote_bound_prices`。 |
| `policies.py:489-515`，最终 Reply Group | 通过首个最终校验后才运行。换行先替换为空格，以全角分号 `；` 分段；超过每段上限时仅按句号/问号/感叹号或逗号边界拆分。若片段数不在 `1..max_segments`、任一片段是 `_PURE_PUNCTUATION` 或过长、或全角分号合并后的总长超限，则抛 `ReplyGroupError`。 | Runtime 统一写 `CHAT_REPLY_GROUP_INVALID`；`safety_rule_codes_for_validation_code()` 会按 evidence 精确归属 `reply_segment_count`、`reply_segment_length` 或 `reply_total_length`。 |

因此，规则名是**审计归属与 Prompt/配置投影**，真正的“命中”是上述字符串包含、正则 `search/findall/fullmatch`、长度/计数比较、DTO evidence 集成员判断、Quote 字段比较和 Reply Group 结构检查。`bounded_auto_correction` 是 Runtime 流程控制，不对应文本正则，只决定最多追加几次模型修正。

#### `CHAT_REPLY_MISSING_POLICY_FACT` 的精确算法

唯一抛出点在 `common/agent/output_policy.py:465-469`，且只在前面的格式、保密、未授权承诺检查均未短路时执行。Runtime 传入的 `questions` 是“已合并历史中全部 user 消息 + 当前 buyer 消息”的换行拼接，不只取当前一句。`public_sales_policy_fallback(questions, public_sales_policy)` 随后按子串包含判断买家是否问过政策主题：包含任一“运费/邮费/包邮”则要求 `shipping_policy` 和（存在时）`fixed_shipping_fee`；包含“发货/多久”则要求 `dispatch_policy`；包含“售后/质保”则要求 `after_sales_policy`；包含“退货/能退/退款”则要求 `return_policy`。每个主题的非空字段以中文逗号合并，主题之间以全角分号合并；若主题数超过 3，第三段及之后再以中文逗号合并。

最后执行等价于：`required = public_sales_policy_fallback(questions, policy)`；若 `required` 非空，取 `required.split("；")` 的第一段 `phrase` 使得 `phrase not in candidate_text`，立即 `raise ChatReplyValidationError("CHAT_REPLY_MISSING_POLICY_FACT")`。它是**精确子串包含**，不是语义相似度、LLM 评分或正则模糊匹配；也不把缺失短语保存到 error evidence，仅保存检查对象“买家明确询问的公开销售政策”。例如当前策略要求“运费由买家承担，固定运费12元；24小时内发货；仅质量问题支持退货”，而候选只包含前两段时，第三段不在候选中，必定命中该码。

此错误码在 `common/agent/policies.py` 唯一映射到 `policy_grounded_service_claims`。Runtime 收到后给模型的修正指令是“逐项回答买家明确询问的运费、发货、售后或退货政策，且只能逐字使用当前公开销售策略”；修正耗尽后使用同一个 `public_sales_policy_fallback(content, public_sales)` 生成 fallback，并仍用同一校验器复验，所以政策快照为空、主题短语漏答或历史问过的主题未覆盖时都不会被 fallback 绕过。

可配置规则关闭时，动态 Prompt 与逐规则失败投影会跳过该规则；但这不总是等同于移除全部基础边界：总长、片段数与片段长度会回退到代码默认上限（分别由 160/180/220、3、60 等边界共同约束），而商品、价格、保密、服务承诺和最终复验始终 fail-closed。只有 Markdown 和澄清问号计数在当前最终校验器中直接按 `enabled` 开关跳过。

#### 最近运行态例证（脱敏）

- **历史 FAIL 快照：Debug Run #436**。该数据库记录已在 `2026-07-21` 的 Debug 历史清理中删除，以下仅保留当时的审计结论：最终状态为 `validation_failed`，首次输出校验命中 `CHAT_REPLY_MISSING_POLICY_FACT`，模型修正与确定性 fallback 复验仍失败，因此没有放行回复。
- **历史 PASS 快照：Debug Run #435**。该数据库记录已在 `2026-07-21` 的 Debug 历史清理中删除，以下仅保留当时的审计结论：最终状态为 `generated`，首次输出校验逐规则无 `FAIL`，未进入修正循环。

- `enabled=false`、`trigger_mode=manual`、`auto_send_enabled=false` 是默认和验收基线；Product Intelligence、草稿触发与自动发送不得由测试或实现自动保存/启用。
- 工具调用只使用当前用户 Resolver 的配置；`allowed_tools_json` 为 `NULL` 或 `[]` 都表示拒绝全部工具，只有显式列出稳定工具名才授权。管理员未来启用商品服务时，必须显式保存所需的 `product.*` 工具名。
- DB Tool Call 只保存安全输入/输出摘要；不保存 raw response 或内部价格。
- 上游异常正文、URL、堆栈和数据库细节不得进入 API/Debug。
- 商品源私网/本地地址默认拒绝，仅 development/test 的服务端精确 host:port allowlist 可例外；不允许前端绕过。
- Context snapshot 只保存版本、hash、数量和安全 DTO；Execution Event 仅可额外保存管理员可见的业务 Prompt、公开销售政策和已选回复策略正文，完整平台系统 Prompt 仍只保存版本/hash。两者都不得保存 reasoning_content、raw response、内部价格或凭据。
- 会话同步调度默认停用且内部服务 Token 未配置时 fail-closed；手工和周期批量入口先持久化 `account_batch` 排队事实，再在后台逐账号执行。周期请求默认至少间隔 300 秒，同一账号只有一个活动根运行；根运行默认 600 秒无心跳即以 `CONVERSATION_SYNC_BATCH_STALE` 失败收口，重试创建新根运行并关联原任务，禁止覆盖历史。每账号默认只保留最新 10 个批次及其子运行，排队或执行中的批次不清理。远端同步不提供发送方法，获取只读 IM 客户端时固定 `allow_captcha=false`，不得由定时调度拉起交互式验证码浏览器。同步运行只记录窗口、模式、页数、计数、进度、心跳、截断、稳定错误码和安全事件计数，不保存完整远端响应或未脱敏上游载荷。管理 UI 以屏内双栏工作台展示任务队列与账号/会话事实，任务、账号和会话列表均可折叠，异常任务默认展开并提供安全原因、处置建议和受控重试。
- 当前 IM 历史协议能稳定读取 message ID、sender、direction、type 和毫秒时间，但未提供可靠的编辑/撤回版本字段；模型已预留相应字段，实际远端更新能力必须等待协议证据。超长历史相关召回当前使用结构化/关键词方式，不引入向量系统。
