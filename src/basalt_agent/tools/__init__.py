"""内置工具实现与工具调度器导出。"""

from pathlib import Path

from basalt_agent.hooks import HookRegistry
from basalt_agent.tools.bash import BashTool
from basalt_agent.tools.files import EditFileTool, ReadFileTool, WriteFileTool
from basalt_agent.tools.handler import ToolHandler

__all__ = [
    "BashTool",
    "EditFileTool",
    "ReadFileTool",
    "ToolHandler",
    "WriteFileTool",
    "create_default_tool_handler",
]


def create_default_tool_handler(
    workspace: Path | None = None,
    *,
    hooks: HookRegistry | None = None,
) -> ToolHandler:
    """构建包含默认核心工具集（bash 与文件读写编辑）的 ToolHandler。"""
    return ToolHandler(
        tools=[
            BashTool(cwd=workspace),
            ReadFileTool(workspace=workspace),
            WriteFileTool(workspace=workspace),
            EditFileTool(workspace=workspace),
        ],
        hooks=hooks,
    )
