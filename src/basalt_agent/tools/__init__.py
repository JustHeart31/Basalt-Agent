"""内置工具实现与工具调度器导出。"""

from pathlib import Path

from basalt_agent.hooks import HookRegistry
from basalt_agent.todo import TodoStore, TodoWriteTool
from basalt_agent.tools.bash import BashTool
from basalt_agent.tools.files import EditFileTool, ReadFileTool, WriteFileTool
from basalt_agent.tools.handler import ToolHandler

__all__ = [
    "BashTool",
    "EditFileTool",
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
) -> ToolHandler:
    """构建包含默认核心工具集（bash、文件读写编辑与 todo_write）的 ToolHandler。"""
    store = todo_store if todo_store is not None else TodoStore()
    return ToolHandler(
        tools=[
            BashTool(cwd=workspace),
            ReadFileTool(workspace=workspace),
            WriteFileTool(workspace=workspace),
            EditFileTool(workspace=workspace),
            TodoWriteTool(store=store),
        ],
        hooks=hooks,
    )
