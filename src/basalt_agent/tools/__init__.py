"""内置工具实现与工具调度器导出。"""

from pathlib import Path

from basalt_agent.hooks import HookRegistry
from basalt_agent.protocols import Tool
from basalt_agent.skills import LoadSkillTool, SkillLoader
from basalt_agent.todo import TodoStore, TodoWriteTool
from basalt_agent.tools.bash import BashTool
from basalt_agent.tools.files import EditFileTool, ReadFileTool, WriteFileTool
from basalt_agent.tools.handler import ToolHandler

__all__ = [
    "BashTool",
    "EditFileTool",
    "LoadSkillTool",
    "ReadFileTool",
    "TodoWriteTool",
    "ToolHandler",
    "WriteFileTool",
    "create_default_tool_handler",
]


def create_default_tool_handler(
    workspace: Path | None = None,
    *,
    hooks: HookRegistry | None = None,
    todo_store: TodoStore | None = None,
    skill_loader: SkillLoader | None = None,
) -> ToolHandler:
    """构建包含默认核心工具集的 ToolHandler；传入 skill_loader 时额外注册 load_skill。"""
    store = todo_store if todo_store is not None else TodoStore()
    tools: list[Tool] = [
        BashTool(cwd=workspace),
        ReadFileTool(workspace=workspace),
        WriteFileTool(workspace=workspace),
        EditFileTool(workspace=workspace),
        TodoWriteTool(store=store),
    ]
    if skill_loader is not None:
        tools.append(LoadSkillTool(loader=skill_loader))

    return ToolHandler(
        tools=tools,
        hooks=hooks,
    )
