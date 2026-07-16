# ADR 0001：Canonical Conversation Store 与字段级 Provenance

- 状态：Accepted
- 日期：2026-07-16

## 背景

在线闲鱼消息、本地 Agent Run、Reply Draft 和 Send Attempt 原先分别保存。若 Runtime 同时读取这些来源，同一条实际回复会重复进入上下文；仅用 `is_auto_reply` 又无法区分“谁产生内容”和“谁执行发送”，也会把来源未知的历史卖家消息误当成人工经验。

## 决策

建立 owner/account/conversation 隔离的 Canonical Conversation Store。远端真实消息是聊天事实，Agent Run、Draft、Send Attempt 作为同一 Canonical Message 的 provenance 外键和事件存在。

消息来源分为独立维度：`sender_role`、`content_origin`、`dispatch_origin`、派生 `reply_type` 和 `origin_confidence`。远端字段决定消息是否出现、最终内容、时间、送达、编辑与撤回；本地记录决定 Agent/Draft/Send 关联、自动或人工确认和策略版本。两侧按字段权威合并，不做整行覆盖。

有 `platform_message_id`、client ID 或 correlation/idempotency 证据时确定性匹配；否则只允许同 owner、会话、方向、规范化内容、类型和时间窗口的组合匹配。多个候选保持 `ambiguous`，无本地证据的卖家消息保持低置信 `probable_human/external_unknown`。

ContextBuilder 只读取 Canonical Message；摘要覆盖边界之前的正文不重复注入，最近窗口受消息数和 Token 预算限制。人工策略提炼只读取高置信人工来源或实质性人工修改差异，候选经过审核和版本发布后才可被 Runtime 有界召回。

## 备选方案

1. 继续合并远端 history 与本地 Run/Draft 列表：实现较快，但无法可靠避免重复，也无法形成稳定审计身份。
2. 只在现有消息表增加 `is_auto_reply`：无法表达 AI 内容由人工编辑/确认、规则自动发送或外部未知来源。
3. 将所有远端原始响应持久化后离线推断：信息更完整，但显著扩大隐私、凭据和协议耦合风险。

## 影响

- 所有会话上下文、历史摘要、消息来源 UI 和策略提炼共享同一消息事实。
- 同步需要事务后推进游标、重叠窗口、唯一键和同范围锁；失败不能漏消息。
- 已实际发送的 AI 回复进入语义历史，但永不自动成为人工经验。
- 远端协议没有提供的编辑/撤回事实保持未知，不能推断或伪造。
- 迁移和 API 必须长期保持 owner scope，证据和日志不得保存 Cookie、Token、完整原始响应、完整 Prompt 或 reasoning。
