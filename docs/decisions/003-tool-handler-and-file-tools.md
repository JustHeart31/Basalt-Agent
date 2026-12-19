# ADR-003: 极简 ToolHandler 调度层与基础文件三件套

- **日期**：2026-12-17
- **状态**：Accepted

## 背景与思路

在最简内核中，`BasaltAgent` 只配备了单一的 `bash` 工具，且工具注册、Schema 导出和异常兜底直接写在主循环里。实际任务中，仅依赖 `bash` 进行文件读写存在命令行转义易错、整文件输出撑爆上下文以及后续无法区分只读/写入权限等问题。

因此引入：
1. 独立的极简 `ToolHandler` 工具调度层，将工具管理与主控循环解耦。
2. 基础文本文件操作三件套（`read_file`、`write_file`、`edit_file`），与 `bash` 组成最小核心工具集。

## 决策方案

1. **极简 `ToolHandler`（`src/basalt_harness/tools/handler.py`）**：
   - 集中管理 `register()`、`get()`、`names`、`schemas` 与 `handle(call: ToolCall) -> str`。
   - 统一承接 `parse_error`、未知工具名及工具执行异常的兜底转换，作为文本观察返回给模型自纠。
   - 提供 `create_default_tool_handler(workspace=None)` 工厂函数组装默认工具集。
   - `BasaltAgent` 支持直接传入 `tool_handler`（并与 `tools` 参数保持向后兼容，禁止两者同时指定）。
2. **文件工具三件套（`src/basalt_harness/tools/files.py`）**：
   - `ReadFileTool`：按 1-based 行范围读取 UTF-8 文本文件，默认单次最多返回 200 行与 12,000 字符截断，并拦截二进制文件或目录目标。
   - `WriteFileTool`：完整写入文本内容，自动创建缺失父目录。
   - `EditFileTool`：精确片段替换，默认要求 `old_text` 唯一匹配（多处匹配需补充上下文或显式开启 `replace_all=True`），避免盲改。
3. **工作区路径边界**：
   - 当工具配置了 `workspace` 时，所有相对路径基于 `workspace.expanduser().resolve()` 解析，并通过 `is_relative_to()` 阻止任何逃逸出工作区根目录的访问；未配置 `workspace` 时允许正常绝对/相对路径访问。

## 备选方案与取舍

- **直接在 `BasaltAgent` 内继续维护工具映射与调度**：短期改动更少，但随着工具增多及未来引入确认拦截、执行钩子或并发调度时，主控循环会快速膨胀；独立出极简 `ToolHandler` 可在保持零过度设计的前提下留好演进边界。
- **一次性引入 `glob`/`grep`/`list_dir` 或复杂中间件链**：超出本阶段最小闭环需求，探索类操作暂继续由 `bash` 承担，待真实需要时再叠加。

## 验证方式

- `tests/unit/test_tool_handler.py`：离线验证工具注册校验、Schema 导出、错误观察转换、默认工厂与 `BasaltAgent` 集成。
- `tests/unit/test_file_tools.py`：离线验证 `read_file` / `write_file` / `edit_file` 正常功能、边界错误、非文本文件识别与 `workspace` 越界防护。
- `tests/unit/test_agent_loop.py`：离线验证通过 `create_default_tool_handler` 完成多步 `write_file -> edit_file -> read_file` 闭环。
