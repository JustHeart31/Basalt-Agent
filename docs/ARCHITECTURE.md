# Architecture & Evolution Guide

`basalt-agent` 取意玄武岩（Basalt）的致密基岩与六方柱状节理：通过清晰契约将记忆、规划、工具调用、人工确认与多智能体协作等不同机制稳固咬合在一起，在持续实验演进中保持仓库长期稳健。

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

- `src/basalt_agent/types.py`：核心数据结构（`Message`、`ToolSchema`、`ToolCall`、`ModelResponse`、`AgentResult`）
- `src/basalt_agent/protocols.py`：抽象接口契约（`Model`、`Tool`）
- `src/basalt_agent/agent.py`：基于全局 `messages`、`ToolHandler` 与 `HookRegistry` 的主控循环（`BasaltAgent`）
- `src/basalt_agent/hooks.py`：生命周期 Hook 协议、调度器（`HookRegistry`）与内置检查器（`PermissionPreToolHook`、`OutputFormatPostToolHook`）
- `src/basalt_agent/skills.py`：渐进式技能索引、按需加载器与 Slash Command 解析（`SkillLoader`、`SkillMetadata`、`LoadSkillTool`、`resolve_skill_slash_command`）
- `src/basalt_agent/todo.py`：内存任务清单组件（`TodoStore`、`TodoWriteTool`、`TodoStopHook`）
- `src/basalt_agent/models/`：LLM 调用适配器（目前为零第三方依赖的 `OpenAICompatModel`）
- `src/basalt_agent/tools/`：工具调度层（`ToolHandler`、`create_default_tool_handler`）与基础工具实现（`BashTool`、`ReadFileTool`、`WriteFileTool`、`EditFileTool`、`TodoWriteTool`、`LoadSkillTool`）
- `src/basalt_agent/cli.py`：命令行入口、`.env` 加载与 `/skills` 交互命令分发

## 后续模块演进方向（按需逐步建立）

- `src/basalt_agent/core/`：消息、事件、状态、Protocol 契约与异常体系
- `src/basalt_agent/models/`：LLM 调用抽象与适配器
- `src/basalt_agent/tools/`：工具定义、Schema 校验与注册表
- `src/basalt_agent/environments/`：本地或隔离沙箱执行环境
- `src/basalt_agent/memory/`：短期上下文压缩与长期记忆机制
- `src/basalt_agent/mechanisms/`：可组合控制流与机制（ReAct、规划与反思、人工确认、子代理协作等）
- `evals/`：可复现的任务评测与轨迹回放
