# Agent 对话上下文合并契约

## 目标与边界

该契约定义未来接入真实聊天历史时，如何把外部消息与 Agent Session 的规范消息合并为可重复构建的 ContextEnvelope。本阶段只实现领域接口、持久化字段和测试，不连接闲鱼 WebSocket，不创建 Draft，不发送消息。

## 身份与水位

- 一个 `platform_user_id + external_buyer_identity` 只对应一个 canonical Session。
- 外部消息携带 `external_message_id`、`sent_at`、`role` 和规范化正文；owner scope 必须在查询入口校验。
- Session 保存 `history_watermark`。每次只从水位之后增量读取外部历史，成功合并后单调推进水位。
- Session 中已有消息优先；外部历史只补缺失区间，不覆盖 canonical message。

## 去重与排序

1. 首选 `external_message_id` 去重。
2. 缺失 ID 时，使用 `sender + sent_at + normalized_content` 的稳定 hash。
3. 已导入 Session 的 identity/hash 不重复写入。
4. 同一 `reply_group_id` 的多个实际发送分片在上下文中合并为一个 assistant turn，使用 Reply Group 的 `canonical_text`。
5. 合并后按业务时间排序；时间相同使用来源优先级和稳定 identity 作确定性排序。

## ContextEnvelope 顺序

稳定内容在前、动态内容在后：

1. Platform safety prefix
2. Business rule system instruction
3. Sales policy public snapshot
4. Safety policy public snapshot
5. Tool schemas
6. Linked product snapshot
7. External unmerged history
8. Session canonical messages
9. Current buyer question

Sales snapshot 只含公开的包邮、运费、发货、售后和退货状态；Safety snapshot 只含可公开的质量约束。成本候选、成本值、利润、硬底价、内部公式、Credential、认证信息和 reasoning content 永不进入 ContextEnvelope。

## 可观测元数据

每次构建记录以下安全统计，不持久化完整 Prompt：

- `external_history_count`
- `session_history_count`
- `deduplicated_count`
- `reply_group_count`
- `linked_product_id`
- `history_watermark`
- `context_hash`
- `truncated`
- `token_budget`

`context_hash` 基于确定性区段顺序和安全序列化计算；相同稳定前缀应产生相同 prefix hash，以支持 Provider Prompt cache。发生 token 截断时优先保留稳定前缀、关联商品、最新 canonical history 和当前问题，并在元数据中诚实标记。

## 重载与失败语义

- reload 后以数据库中的 Session message、Reply Group、watermark 和 external identity 为唯一事实来源。
- owner 不匹配、identity 冲突或非法 role 必须 fail-closed。
- 历史消息缺少新字段时保留单条 canonical 展示，不补造 external identity、Reply Group 或安全证据。
- Context 构建失败不得推进 watermark，不得部分写入外部历史。
