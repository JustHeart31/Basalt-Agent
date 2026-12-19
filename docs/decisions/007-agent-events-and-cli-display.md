# ADR-007: 运行期事件流与零依赖终端展示层（CLI Display）

- **日期**：2026-12-18
- **状态**：Accepted

## 背景与思路

此前 `cli.py` 仅在 `BasaltAgent.run()` 结束后用裸 `print` 输出纯文本结果：
1. 终端完全单色，缺乏语义层次（模型思考、工具调用、成功/失败、最终回复与元信息混在一起）；
2. `BasaltAgent.run()` 内部同步执行多轮模型请求与工具调用，期间不对外发射状态，终端看似卡死，既无实时思考计时也看不到工具进度；
3. 模型响应尚未记录调用耗时、`reasoning_content` 与 `usage` 统计。

为保持核心控制流纯净并提升 CLI 交互体验，决定采用**事件流解耦 + 零依赖终端渲染器**方案（Claude Code / Codex CLI 风格）。

## 决策方案

1. **指标与推理字段补齐（`types.py`、`models/openai_compat.py`）**：
   - 新增只读 `TokenUsage`（含累加方法 `add`），并在 `ModelResponse`、`AgentResult` 增加向后兼容的默认字段（`reasoning_content`、`usage`、`elapsed_seconds`、`thinking_seconds`）。
   - `OpenAICompatModel.generate()` 使用 `time.perf_counter()` 测量单次请求耗时，并解析响应中的 `reasoning_content`（兼容 `reasoning` 回退）与 `usage`（兼容 `prompt_tokens`/`input_tokens`、`completion_tokens`/`output_tokens`）。
2. **结构化运行期事件契约（`events.py`、`agent.py`、`tools/handler.py`）**：
   - 定义 8 种不可变事件数据类（`RunStartedEvent`、`StepStartedEvent`、`ModelCallStartedEvent`、`ModelCallCompletedEvent`、`ToolCallStartedEvent`、`ToolCallCompletedEvent`、`StopHookContinuedEvent`、`RunCompletedEvent`）及 `EventHandler` Protocol。
   - `ToolHandler` 新增 `handle_with_status()` 返回 `(output, is_error)`；`BasaltAgent` 支持可选 `event_handler` / `run(..., on_event=...)`，主循环中严禁直接 `print()`。
3. **零外部依赖终端渲染器（`display.py`）**：
   - 基于标准库 ANSI SGR 转义实现 `TerminalDisplay`，支持 `--color auto|always|never` 并遵循 `NO_COLOR`、`FORCE_COLOR`、`TERM=dumb` 与 `isatty()` 自动降级。
   - 在交互式 TTY 下通过轻量后台线程 `_LiveSpinner` 刷新 Braille 旋转帧与实时思考/工具执行计时（`Thinking… 1.8s` -> `• Thought for 1.8s`），停止时幂等清行避免字符残影。
   - 提供工具调用标题摘要（如 `Bash(...)`、`Read(path:start-end)`、`TodoUpdate(N items)`）、默认 3 行输出预览（`--verbose` / `/verbose` 展全）、`todo_write` 彩色清单、轻量 Markdown 块/行内样式渲染以及隐藏/展开推理内容（`--show-thinking` / `/thinking`）。
4. **CLI 参数与交互指令（`cli.py`）**：
   - 新增 `--color`、`-v/--verbose`、`--show-thinking`、`-q/--quiet`；交互模式新增启动状态框、`/help`、`/status`、`/thinking`、`/verbose`、`/clear`，并接入 `readline` 与逐轮 `ModelError`/`KeyboardInterrupt` 保护。

## 备选方案与取舍

- **引入 `rich` 等第三方渲染库**：虽然开箱即用功能丰富，但会打破 `basalt-harness` 当前零运行时依赖的轻量化哲学，因此先采用纯标准库 ANSI + 可替换 `EventHandler` 协议，后续若有需要仍可通过实现 `EventHandler` 挂载更复杂的 TUI/Web UI。
- **立即改造为 SSE 流式输出**：流式协议解析涉及各厂商增量 chunk 差异；当前先通过事件流 + 实时计时 Spinner 解决终端“卡死无反馈、无耗时统计”的核心痛点，同时保留未来扩展流式事件的接口空间。

## 验证方式

- `tests/unit/test_display.py`：离线验证色彩解析、时长/Token 格式化、工具摘要、Markdown 渲染、`TerminalDisplay` 对各类事件/静默模式/推理折叠/工具报错的输出、`_LiveSpinner` 启停与清理、以及 `cli.main()` 标志位与交互 Slash 命令。
- `tests/unit/test_agent_loop.py`、`tests/unit/test_openai_compat.py`：离线验证事件发射顺序、耗时与 Token 累计、`reasoning_content`/`usage` 解析。
