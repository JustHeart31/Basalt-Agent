# ADR-011: 四步渐进式上下文压缩引擎与无损落盘机制

- **日期**：2026-12-18
- **状态**：Accepted

## 背景与思路

BasaltHarness 的 CLI 默认将 `ContextCompactor` 接入 `ContextManager`。四步压缩控制长任务中的上下文规模，并优先保留用户约束和当前目标。
1. **每轮固定执行**：Step 1（`tool_result_budget`）与 Step 2（`snip_compact`）。
2. **超阈值按需触发**：Step 3（`micro_compact`）与 Step 4（`compact_history`）。
3. **压缩前归档**。压缩器将收到的待替换内容保存在 `.transcripts/`。工具或 Hook 在此前已截断的内容无法通过归档恢复。

## 决策方案

1. **统一配置与状态推进（`src/basalt_harness/compaction.py` + `context.py`）**：
   - 在 `ContextManager` 上增加 `compactor` 与 `prepare(model=..., current_user_prompt=...)`：每轮请求模型前先原地推进活跃上下文，避免“只压缩临时副本导致下一轮重复触发摘要与落盘”。
   - 所有阈值集中于 `CompactionConfig`，便于按模型与场景随时调整；默认阈值设为兼顾 64K 窗口安全边界与 128K+ 注意力高质量区的平衡点（`tool_result_max_chars=40_000`、`context_char_limit=160_000`、`summary_max_input_chars=100_000`）；工具自身默认截断阈值（12,000）暂保持不变以兼容现有工具契约。
2. **四步压缩策略（适配 OpenAI 消息格式）**：
   - **Step 1 (`apply_tool_result_budget`)**：检查末尾连续一批 `role="tool"` 结果的总字符数；超 `tool_result_max_chars`（默认 40,000）时按长度降序对超过 `tool_result_offload_min_chars`（默认 30,000）的条目写入 `.transcripts/tool_result_*.txt`，正文仅保留路径与前 2,000 字符预览。
   - **Step 2 (`snip_compact`)**：非系统消息达到 `snip_trigger_messages`（默认 50）时，先归档完整历史至 `.transcripts/snip_*.json`，再保留固定 `system` 前缀、头部 3 条对话、1 条 `[Archived ...]` 标记与尾部 26 条对话；按 `assistant(tool_calls)` + `tool` 原子组对齐边界，防止拆断配对。同时提取中间被裁区段里的用户指令及旧归档保留指令写入 `Preserved user directives:`，实现多次连续裁剪零衰减继承。
   - **Step 3 (`micro_compact`)**：前两步后总字符数仍超过 `context_char_limit`（默认 160,000）时触发；跳过末尾模型尚未读过的新工具结果，保留最近 3 条已读结果，对更早超过 120 字符的旧结果落盘并替换为可恢复占位符，直至接近 `0.8 * context_char_limit`（默认 128,000）。
   - **Step 4 (`compact_history`)**：Step 3 后仍超限时触发；落盘 `.transcripts/compact_*.json`，分离历史与末尾未读工具组，请求模型生成只包含事实的状态摘要（输入上限 `summary_max_input_chars=100_000`，失败或无模型时回退确定性本地摘要），并与确定性硬保留的 `## User Constraints & Directives (Must Follow)` 区段和 `## Current User Request` 明确拆分为三段写入单条 `[Compacted]` 消息。
3. **四级内容优先级与 P0 置顶约束通道（防约束漂移）**：
   - `ContextManager` 新增独立 `pinned_constraints`（`pin_constraint()`）通道（P0 永不丢失、不向 OpenAI `Message` 字典写入非标准字段），压缩时严格按 **P0 置顶约束/系统提示/当前目标 > P1 历史用户指令（限幅摘录保活） > P2 助手结论/近期结果 > P3 旧工具日志** 的顺序先牺牲低价值日志，同时为后续接入长期 Memory 召回预留直接注入点。
4. **入口集成与安全忽略**：
   - `BasaltAgent` 支持传入 `compactor` 并在每轮 `build_messages()` 前调用 `prepare()`；`cli.py` 默认将 `.transcripts/` 置于工作区目录下，并将 `.transcripts/` 加入 `.gitignore`。

## 备选方案与取舍

- **直接在 `ContextTransform` 临时副本上做 4 步压缩**：虽然能维持原始内存列表不变，但会导致超过阈值后每轮都重复执行摘要 LLM 调用和磁盘写入，也无法复用 KV Cache；因此改为“完整历史由 `.transcripts/` 持久化，内存活跃列表由 `prepare()` 原地推进”。
- **同步放宽现有工具（`BashTool`/`ReadFileTool`/`OutputFormatPostToolHook`）默认 12,000 字符截断**：留待后续需要让单条工具超大输出直接流向 Step 1 转存时再按需调大，本阶段保持现有工具契约稳定。

## 验证方式

- `tests/unit/test_compaction.py`：离线覆盖 `CompactionConfig` 校验、Step 1 降序转存与早停、Step 2 归档与原子组边界配对保护、Step 3 保留最近 3 条与未读结果并缩短至 80%、Step 4 事实摘要+当前目标分离及异常兜底，以及 4 步串联。
- `tests/unit/test_agent_loop.py`：离线端到端验证主循环接入 `ContextCompactor` 自动落盘超长工具输出且模型收到预览路径。
