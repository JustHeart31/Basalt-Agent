# ADR-010: ContextManager 上下文统筹骨架

- **日期**：2026-12-18
- **状态**：Accepted

> 本记录描述 BasaltHarness 最初的上下文接口。后续[四步压缩](011-four-step-context-compaction.md)增加了 `prepare()`。启用该压缩器后，底层消息列表代表活跃上下文，压缩时会归档并替换部分历史。

## 背景与思路

在引入多工具、Hook、`TodoWrite` 与 `SkillLoader` 并将默认步数放宽到 50 步之后，长任务会逐渐面临上下文膨胀与信息密度下降问题。过去 `BasaltAgent` 直接维护一个裸 `self.messages` 列表并将其原封不动传给 `Model.generate()`，如果后续直接往主循环里塞裁剪、折叠、摘要压缩或记忆注入逻辑，会导致控制流与上下文策略高度耦合。

因此先设计一版极简、克制的 `ContextManager` 统筹骨架，把「完整历史账本」和「单次发给模型的上下文视图」彻底分开。

## 决策方案

1. **账本与模型视图分离（`src/basalt_harness/context.py`）**：
   - `ContextManager` 内部维护完整、只追加的原始 `messages` 列表（便于回溯、审计与展示），提供语义化写入接口：`add_user`、`add_assistant`、`add_tool`、`add_message`。
   - 每次调模型前统一通过 `build_messages()` 先浅拷贝消息字典，再按注册顺序流经 `ContextTransform` 管线生成模型视图，使变换可以替换顶层字段。改写嵌套字段前需要先复制相应对象。
2. **轻量统计与预算观测（`ContextStats`）**：
   - 提供零外部依赖的 `estimate_messages_tokens`（字符粗估）与 `ContextStats` 只读快照，记录 `message_count`、`total_chars`、`estimated_tokens`、`last_prompt_tokens` 与可选 `token_budget`，并计算 `usage_ratio`。
   - `BasaltAgent` 每轮收到模型响应后调用 `record_usage(response.usage)` 回填真实 `prompt_tokens`。
3. **主循环兼容接入（`src/basalt_harness/agent.py`）**：
   - `BasaltAgent.__init__` 新增可选 `context_manager` 参数（与 `messages` 参数互斥）；未传时自动创建默认 `ContextManager`。
   - 保留 `BasaltAgent.messages` 为只读 `@property` 透传 `self.context_manager.messages`，保持既有调用方与测试零破坏。

## 备选方案与取舍

- **直接原地裁剪/覆盖 `self.messages`**：虽然省一层拷贝，但会丢失原始完整轨迹，导致调试、事件复盘或后续做按需回溯时数据永久丢失；采用账本与视图分离只需一次浅拷贝，结构清晰且可控。
- **在骨架阶段提前内置复杂压缩算法**：先不塞入未充分验证的裁剪/摘要逻辑，待后续结合具体场景再以独立 `ContextTransform` 插件形式逐步挂载。

## 验证方式

- `tests/unit/test_context.py`：离线验证初始化、语义化写入、`ContextStats` / 预算比例计算、以及 `build_messages()` 多级 `ContextTransform` 顺序执行且不污染原始历史。
- `tests/unit/test_agent_loop.py`：离线验证 `BasaltAgent` 集成 `ContextManager` 后将加工视图传给模型、保留完整历史、同步记录 `usage`，并拦截 `messages` 与 `context_manager` 同时传入的冲突配置。
