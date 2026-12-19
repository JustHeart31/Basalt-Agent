# ADR-005: 内存 TodoStore、TodoWriteTool 与 TodoStopHook 联动

- **日期**：2026-12-17
- **状态**：Accepted

## 背景与思路

在长对话或多步骤任务中，模型容易遗忘既定步骤或只完成部分子任务便提前结束。为解决这一问题，需要为 Agent 提供一块显式的内存任务板（`todo_write`），并与既有 `StopHook` 机制联动，在任务未全部完成时阻止模型过早停止。

## 决策方案

1. **显式内存状态容器 `TodoStore`（`src/basalt_harness/todo.py`）**：
   - 使用不可变 `TodoItem(id, content, status)` 记录任务项，状态限定为 `pending` / `in_progress` / `completed`。
   - 内置三项校验护栏：条目 `id` 非空唯一且 `content` 非空、总数不超过 `max_items`（默认 20）、同一时刻最多只有 1 个 `in_progress` 任务，迫使模型聚焦当前步骤。
   - 不使用全局单例，通过构造函数将同一个 `TodoStore` 注入工具与 Hook。
2. **全量替换工具 `TodoWriteTool`（`todo_write`）**：
   - 每次调用以完整 `todos` 列表覆盖 `TodoStore`，成功时返回带 `[x]`/`[>]`/`[ ]` 标记与进度统计的纯文本摘要，参数或规则校验失败则转为 `Error:` 文本供模型自纠。
3. **联动收尾守卫 `TodoStopHook`**：
   - 实现 `StopHook` 协议：清单为空或全部 `completed` 时放行；存在未完成项时返回 `StopDecision.continue_with(...)` 并附带剩余条目列表打回续跑（仍受 `HookRegistry` 中 `max_steps` 硬护栏约束）。
4. **基础组件装配**：
   - 将 `TodoWriteTool` 纳入 `create_default_tool_handler()`，并在 `cli.py` 中默认共享同一个 `TodoStore` 实例给 `TodoWriteTool` 与 `TodoStopHook`。

## 备选方案与取舍

- **拆分为 `todo_add`/`todo_update`/`todo_delete` 多个细粒度工具**：多工具容易导致模型记错旧 ID 或漏删过期步骤；采用单工具全量替换更简单稳定，减少工具选择与状态同步负担。
- **即刻引入磁盘 JSON 持久化**：当前阶段先保持内存存储，等后续引入会话恢复或长期记忆机制时再在 `TodoStore` 上扩展存储后端即可。

## 验证方式

- `tests/unit/test_todo.py`：离线验证 `TodoStore` 全量替换、格式化与各项约束、`TodoWriteTool` 参数校验与异常提示、`TodoStopHook` 放行与打回行为。
- `tests/unit/test_agent_loop.py`：离线端到端验证 `todo_write` 写入未完成任务 → 尝试提前停止被 `TodoStopHook` 打回 → 全部标为完成后正常结束的完整闭环。
