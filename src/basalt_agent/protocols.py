"""Structural contracts decoupling the agent loop from models and tools."""

from collections.abc import Sequence
from typing import Any, Protocol

from basalt_agent.types import Message, ModelResponse, ToolSchema


class Model(Protocol):
    """Language model contract used by agent control loops."""

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        """Generate the next assistant turn given conversation history and available tools."""
        ...


class Tool(Protocol):
    """Executable tool contract invoked by the agent loop."""

    @property
    def schema(self) -> ToolSchema:
        """Return the tool schema advertised to the model."""
        ...

    def execute(self, arguments: dict[str, Any]) -> str:
        """Run the tool with parsed arguments and return a plain-text observation."""
        ...
