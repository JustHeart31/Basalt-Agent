"""basalt_agent：从零构建、稳健且可扩展的 AI Agent 仓库。"""

from basalt_agent.agent import DEFAULT_SYSTEM_PROMPT, BasaltAgent
from basalt_agent.models import ModelError, OpenAICompatModel
from basalt_agent.protocols import Model, Tool
from basalt_agent.tools import BashTool
from basalt_agent.types import AgentResult, Message, ModelResponse, StopReason, ToolCall, ToolSchema

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "AgentResult",
    "BasaltAgent",
    "BashTool",
    "Message",
    "Model",
    "ModelError",
    "ModelResponse",
    "OpenAICompatModel",
    "StopReason",
    "Tool",
    "ToolCall",
    "ToolSchema",
    "__version__",
]

__version__ = "0.1.0"
