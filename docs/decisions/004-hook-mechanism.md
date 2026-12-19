# ADR-004: PreToolHook / PostToolHook / StopHook 机制与内置检查器

- **日期**：2026-12-17
- **状态**：Accepted

## 背景与思路

引入 `ToolHandler` 和文件工具后，BasaltHarness 需要在工具执行前后及主循环结束时提供统一的检查接口。
1. 工具执行前（`PreToolHook`）：执行权限校验，拦截禁用工具、高危命令或需要人工确认的操作。
2. 工具执行后（`PostToolHook`）：对工具返回文本做输出格式检查与规范化（去除 ANSI 控制符、统一换行符、兜底空输出、超长截断等）。
3. 主循环准备停止时（`StopHook`）：允许在模型不再请求工具时做收尾检查，必要时注入反馈提示让模型继续完成剩余验证。

## 决策方案

1. **三阶段 Hook 协议与 `HookRegistry`（`src/basalt_harness/hooks.py`）**：
   - 定义 `PreToolContext` / `PreToolDecision`、`PostToolContext` / `PostToolDecision`、`StopContext` / `StopDecision` 数据结构，以及对应的可调用 `Protocol`（`PreToolHook`、`PostToolHook`、`StopHook`），同时兼容普通函数与带状态的可调用类。
   - `HookRegistry` 负责顺序调度：
     - `run_pre_tool`：任一拒绝立即短路；**采用 fail-closed 策略**，Hook 抛出异常视为拒绝，防止安全校验失效时意外放行。
     - `run_post_tool`：按顺序链式流转，前一跳改写后的 `output` 传给下一跳。
     - `run_stop`：正常结束（`completed`）时允许 `StopHook` 注入反馈并要求继续；达到 `max_steps` 时仍通知所有 `StopHook`，但强制允许停机，**绝不允许绕过 `max_steps` 硬护栏**。
2. **内置检查器（`src/basalt_harness/hooks.py`）**：
   - `PermissionPreToolHook`：支持工具白名单（`allowed_tools`）、黑名单（`denied_tools`）、高危 `bash` 正则拦截（`blocked_bash_patterns`）以及可选人工确认回调（未配置回调时同样 fail-closed 拒绝）。
   - `OutputFormatPostToolHook`：支持 ANSI 转义清理、`\r\n`/`\r` 归一化、空输出兜底、可选 `[tool:<name>]` 前缀与超长首尾截断。
3. **分层集成（`ToolHandler` 与 `BasaltAgent`）**：
   - 工具级 Hook（`PreToolHook` / `PostToolHook`）在 `ToolHandler.handle()` 内触发，保持主循环干净；
   - 循环级 Hook（`StopHook`）在 `BasaltAgent.run()` 停止判定点触发；
   - `cli.py` 默认启用 `PermissionPreToolHook()` 与 `OutputFormatPostToolHook()`。

## 备选方案与取舍

- **直接在 `Tool.execute()` 或 `BasaltAgent.run()` 中硬编码权限与格式处理**：会重新把横切逻辑耦合进工具实现或主循环；抽成独立 `hooks.py` + `HookRegistry` 后，业务代码对 Hook 数量与具体策略无感。
- **允许 `PreToolHook` 改写工具参数**：本阶段暂未引入参数改写，保持“只读检查 + 放行/拒绝”的清晰语义，避免在模型不知情的情况下静默篡改入参。

## 验证方式

- `tests/unit/test_hooks.py`：离线验证 `HookRegistry` 顺序/短路/fail-closed/链式改写、`max_steps` 护栏、`PermissionPreToolHook` 各级规则与 `OutputFormatPostToolHook` 格式清洗。
- `tests/unit/test_agent_loop.py`：离线端到端验证 `PreHook` 拦截、`PostHook` 清洗与 `StopHook` 打回续跑及 `max_steps` 不可绕过行为。
