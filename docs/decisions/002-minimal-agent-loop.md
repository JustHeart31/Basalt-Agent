# ADR-002: 最简全局对话 Agent Loop 与 Bash 工具契约

- **日期**：2026-12-17
- **状态**：Accepted

## 背景与思路

BasaltHarness 最初以 `BasaltAgent.run()` 实现最小可运行的 Agent Loop。下文记录初版设计，当前的上下文管理和停止条件见[架构指南](../ARCHITECTURE.md)。
1. 使用全局 `messages` 列表保存完整对话上下文（`system` / `user` / `assistant` / `tool`）。
2. 工具集先只提供单一的 `bash` 命令执行工具。
3. 当 LLM 返回结果不再包含工具调用（`not response.tool_calls`）时，自然终止循环并返回结果。

## 决策方案

1. **契约与数据结构隔离（`types.py`、`protocols.py`）**：
   - 使用 `Model` 与 `Tool` 两个 `Protocol` 隔离具体模型厂商与工具实现；`BasaltAgent` 只依赖抽象契约。
2. **全局 `messages` 与自然终止条件（`agent.py`）**：
   - `BasaltAgent.messages` 维护标准 OpenAI 对话格式，连续调用 `agent.run(...)` 自动延续全局上下文。
   - 终止条件为 `not response.tool_calls`（`stop_reason="completed"`），同时保留可配置的 `max_steps`（初版默认 `20`，可设为 `None` 关闭）作为防死循环护栏。
   - 若模型返回非法 JSON 工具参数或不存在的工具名，不直接崩溃，而是作为 `role="tool"` 错误观察写回 `messages`，让模型有机会在下一轮自纠。
3. **稳健 `BashTool`（`tools/bash.py`）**：
   - 独立进程组执行 `bash -c`，带 `timeout_seconds` 超时强杀进程组、固定字节/字符截断（`max_output_chars`）以及退出码/标准输出/标准错误格式化。
4. **零外部依赖 OpenAI 兼容适配（`models/openai_compat.py`）**：
   - 先使用标准库 `urllib.request` 实现 `OpenAICompatModel`，兼容 `OPENAI_BASE_URL` / `OPENAI_API_BASE` 与常见重试，后续可无缝追加其他 SDK 适配器。

## 备选方案与取舍

- **直接引入重型 SDK（如 LiteLLM / LangChain）**：初期会隐藏请求格式与循环控制细节，不利于逐层理解与调试，因此先保持零运行时第三方依赖。

## 验证方式

- `tests/unit/test_agent_loop.py`：使用脚本化 `FakeModel` 离线覆盖直出回复、工具闭环、多轮全局上下文、单轮多工具调用、异常自愈与 `max_steps` 护栏。
- `tests/unit/test_bash_tool.py`、`tests/unit/test_openai_compat.py`：离线验证命令执行、超时/截断与 OpenAI 消息解析。
