"""basalt_agent：从零构建、稳健且可扩展的 AI Agent 仓库。"""

from basalt_agent.agent import DEFAULT_SYSTEM_PROMPT, BasaltAgent
from basalt_agent.hooks import (
    HookRegistry,
    OutputFormatPostToolHook,
    PermissionPreToolHook,
    PostToolContext,
    PostToolDecision,
    PostToolHook,
    PreToolContext,
    PreToolDecision,
    PreToolHook,
    StopContext,
    StopDecision,
    StopHook,
)
from basalt_agent.models import ModelError, OpenAICompatModel
from basalt_agent.protocols import Model, Tool
from basalt_agent.skills import (
    LoadSkillTool,
    SkillLoader,
    SkillMetadata,
    SlashSkillAction,
    SlashSkillResolution,
    resolve_skill_slash_command,
)
from basalt_agent.todo import TodoItem, TodoStatus, TodoStopHook, TodoStore, TodoWriteTool
from basalt_agent.tools import (
    BashTool,
    EditFileTool,
    ReadFileTool,
    ToolHandler,
    WriteFileTool,
    create_default_tool_handler,
)
from basalt_agent.types import AgentResult, Message, ModelResponse, StopReason, ToolCall, ToolSchema

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "AgentResult",
    "BasaltAgent",
    "BashTool",
    "EditFileTool",
    "HookRegistry",
    "LoadSkillTool",
    "Message",
    "Model",
    "ModelError",
    "ModelResponse",
    "OpenAICompatModel",
    "OutputFormatPostToolHook",
    "PermissionPreToolHook",
    "PostToolContext",
    "PostToolDecision",
    "PostToolHook",
    "PreToolContext",
    "PreToolDecision",
    "PreToolHook",
    "ReadFileTool",
    "SkillLoader",
    "SkillMetadata",
    "SlashSkillAction",
    "SlashSkillResolution",
    "StopContext",
    "StopDecision",
    "StopHook",
    "StopReason",
    "TodoItem",
    "TodoStatus",
    "TodoStopHook",
    "TodoStore",
    "TodoWriteTool",
    "Tool",
    "ToolCall",
    "ToolHandler",
    "ToolSchema",
    "WriteFileTool",
    "__version__",
    "create_default_tool_handler",
    "resolve_skill_slash_command",
]

__version__ = "0.1.0"
