# Architecture & Evolution Guide

`BasaltHarness` 取意玄武岩（Basalt）的致密基岩与六方柱状节理：通过清晰契约将记忆、规划、工具调用、人工确认与多智能体协作等不同机制稳固咬合在一起，在持续实验演进中保持仓库长期稳健。

## 核心设计原则

1. **接口先于实现（Protocol / Contract First）**
   - 将模型调用、工具协议、执行环境、记忆系统与主控循环解耦，避免核心控制流与具体 SDK 强绑定。
2. **显式状态与护栏边界（Explicit State & Guardrails）**
   - 控制循环具备明确的状态流转、步数/预算上限、超时与错误恢复策略，拒绝隐式全局状态。
3. **离线可测（Offline-First Testing）**
   - 每融入一种新机制，都必须配套基于 Fake/Stub 的确定性单元测试（无需 API Key 与网络即可跑通）。
4. **决策沉淀（ADR Driven）**
   - 每次引入重要机制或调整核心边界，在 `docs/decisions/` 沉淀决策背景、接口取舍与验证方式。

## 当前模块结构

- `src/basalt_harness/types.py`：核心数据结构（`Message`、`ToolSchema`、`ToolCall`、`TokenUsage`、`ModelResponse`、`AgentResult`）
- `src/basalt_harness/protocols.py`：抽象接口契约（`Model`、`Tool`）
- `src/basalt_harness/events.py`：运行期结构化事件契约（`AgentEvent`、`EventHandler` 及各类步骤/模型/工具/停止事件）
- `src/basalt_harness/context.py`：上下文统筹骨架（`ContextManager`、`ContextStats`、`ContextTransform`、`ContextPreparer`、`estimate_message_tokens`、`estimate_messages_chars`、`estimate_messages_tokens`），管理对话账本、P0 `pinned_constraints` 与模型视图编译
- `src/basalt_harness/compaction.py`：四步渐进式上下文压缩引擎（`CompactionConfig`、`ContextCompactor`、`apply_tool_result_budget`、`snip_compact`、`micro_compact`、`compact_history`），内置优先级保护与多次压缩约束防漂移机制
- `src/basalt_harness/memory/`：短期上下文压缩与轨迹效率指标体系
  - `threshold.py`：软/硬双阈值压缩变换器（`ThresholdCompactionTransform`、`ThresholdCompactionConfig`、`ExtractiveSummarizer`、`ModelSummarizer`）
  - `clm.py`：论文 Context Language Models（CLM）上下文即文件双向同步管理器（`CLMContextManager`、`CLMConfig`、`sanitize_openai_messages`）
  - `metrics.py`：Prefix-Reuse FLOPs 估算与轨迹采集器（`ModelFlopProfile`、`TrajectoryTracker`、`TrackingModel`）
- `src/basalt_harness/agent.py`：基于 `ContextManager`、`ToolHandler`、`HookRegistry` 与事件发射的主控循环（`BasaltAgent`）
- `src/basalt_harness/hooks.py`：生命周期 Hook 协议、调度器（`HookRegistry`）与内置检查器（`PermissionPreToolHook`、`OutputFormatPostToolHook`）
- `src/basalt_harness/skills.py`：渐进式技能索引、按需加载器与 Slash Command 解析（`SkillLoader`、`SkillMetadata`、`LoadSkillTool`、`resolve_skill_slash_command`）
- `src/basalt_harness/todo.py`：内存任务清单组件（`TodoStore`、`TodoWriteTool`、`TodoStopHook`）
- `src/basalt_harness/models/`：LLM 调用适配器（目前为零第三方依赖的 `OpenAICompatModel`）
- `src/basalt_harness/tools/`：工具调度层（`ToolHandler`、`create_default_tool_handler`）与基础工具实现（`BashTool`、`ReadFileTool`、`WriteFileTool`、`EditFileTool`、`TodoWriteTool`、`LoadSkillTool`）
- `src/basalt_harness/display.py`：零外部依赖的 Claude Code / Codex CLI 风格终端渲染器（`TerminalDisplay`、`DisplayConfig`、实时思考计时 Spinner 与 Markdown 样式）
- `src/basalt_harness/cli.py`：命令行入口、`.env` 加载、展示参数控制、工作区 `.transcripts/` 压缩装配与交互命令分发（`/help`、`/status`、`/thinking`、`/verbose`、`/clear`、`/skills`）
- `evals/context_comparison/`：双阈值压缩 vs 论文 CLM 对比评测套件（支持 `offline` 确定性验证与 `live` 真实模型实测）

## 终端入口与配置

`basalt` 与 `python -m basalt_harness` 共用 `cli.main()`。`make install-cli` 将虚拟环境中已有的命令链接到 `~/.local/bin`。CLI 独立选择用户配置文件或启动目录配置文件，并将配置快照传入 `OpenAICompatModel.from_env()`。工作区仍由启动目录或 `--cwd` 决定。详见 [ADR-009](decisions/009-user-cli.md)。

## 模型轮次与工具调用

默认提示词引导模型优先利用已有上下文，定向检索相关源码，并在同一轮请求互相独立的工具。CLI 额外说明 Bash 和文件工具共用工作目录。调度器继续按请求顺序执行，每个调用都经过原有 Hook。

`BasaltAgent.run()` 每次调用模型时累加 `steps`，并将每轮返回的 `len(response.tool_calls)` 累加到本次运行的 `AgentResult.tool_call_count`。终端通过 `ModelCallCompletedEvent` 显示每轮数据，通过 `RunCompletedEvent` 显示任务总计。CLI 按返回结果累计会话统计。详见 [ADR-008](decisions/008-tool-use-and-counts.md)。

## 后续模块演进方向（按需逐步建立）

- `src/basalt_harness/core/`：消息、事件、状态、Protocol 契约与异常体系
- `src/basalt_harness/models/`：LLM 调用抽象与适配器
- `src/basalt_harness/tools/`：工具定义、Schema 校验与注册表
- `src/basalt_harness/environments/`：本地或隔离沙箱执行环境
- `src/basalt_harness/memory/`：短期上下文压缩与长期记忆机制
- `src/basalt_harness/mechanisms/`：可组合控制流与机制（ReAct、规划与反思、人工确认、子代理协作等）
- `evals/`：可复现的任务评测与轨迹回放
