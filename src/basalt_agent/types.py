"""Core data structures shared across models, tools, and agent loops."""

from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias

Message: TypeAlias = dict[str, Any]
StopReason: TypeAlias = Literal["completed", "max_steps"]


@dataclass(frozen=True, slots=True)
class ToolSchema:
    """JSON-Schema description of a callable tool exposed to the model."""

    name: str
    description: str
    parameters: dict[str, Any]

    def to_openai_tool(self) -> dict[str, Any]:
        """Convert to the OpenAI Chat Completions tool definition shape."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(frozen=True, slots=True)
class ToolCall:
    """Normalized tool invocation parsed from a model response."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""
    parse_error: str | None = None

    def to_openai_dict(self) -> dict[str, Any]:
        """Serialize back into an OpenAI assistant message tool_call entry."""
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": self.raw_arguments,
            },
        }


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """Normalized response returned by a Model implementation."""

    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()

    def to_assistant_message(self) -> Message:
        """Convert to a standard assistant message dict for global conversation history."""
        msg: Message = {
            "role": "assistant",
            "content": self.content,
        }
        if self.tool_calls:
            msg["tool_calls"] = [call.to_openai_dict() for call in self.tool_calls]
        return msg


@dataclass(frozen=True, slots=True)
class AgentResult:
    """Final result produced by a single BasaltAgent.run() invocation."""

    content: str
    steps: int
    stop_reason: StopReason
    messages: list[Message]
