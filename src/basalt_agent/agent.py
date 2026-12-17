"""Minimal agent loop driven by global message history and tool calls."""

from collections.abc import Sequence

from basalt_agent.protocols import Model, Tool
from basalt_agent.types import AgentResult, Message, ToolCall

DEFAULT_SYSTEM_PROMPT = (
    "You are Basalt, a concise and reliable assistant. "
    "Use the bash tool when you need to inspect or modify the environment, "
    "and answer directly once no more tool calls are needed."
)


class BasaltAgent:
    """Simple agent loop using a shared global `messages` list.

    The loop stops when the model returns a response with no tool calls,
    or when `max_steps` is reached as a safety guardrail.
    """

    def __init__(
        self,
        model: Model,
        tools: Sequence[Tool] = (),
        *,
        system_prompt: str | None = DEFAULT_SYSTEM_PROMPT,
        messages: list[Message] | None = None,
        max_steps: int | None = 20,
    ) -> None:
        if max_steps is not None and max_steps <= 0:
            raise ValueError("max_steps must be positive or None")

        self.model = model
        self.max_steps = max_steps
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            name = tool.schema.name
            if name in self._tools:
                raise ValueError(f"Duplicate tool name: {name}")
            self._tools[name] = tool
        self._tool_schemas = tuple(tool.schema for tool in tools)

        if messages is not None:
            self.messages = messages
        elif system_prompt:
            self.messages = [{"role": "system", "content": system_prompt}]
        else:
            self.messages = []

    def run(self, prompt: str) -> AgentResult:
        """Append a user prompt to `self.messages` and loop until no tool calls remain."""
        self.messages.append({"role": "user", "content": prompt})

        steps = 0
        last_content = ""
        while True:
            if self.max_steps is not None and steps >= self.max_steps:
                return AgentResult(
                    content=last_content,
                    steps=steps,
                    stop_reason="max_steps",
                    messages=self.messages,
                )

            steps += 1
            response = self.model.generate(self.messages, tools=self._tool_schemas)
            self.messages.append(response.to_assistant_message())
            last_content = response.content or ""

            if not response.tool_calls:
                return AgentResult(
                    content=last_content,
                    steps=steps,
                    stop_reason="completed",
                    messages=self.messages,
                )

            for call in response.tool_calls:
                output = self._execute_tool_call(call)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": output,
                    }
                )

    def _execute_tool_call(self, call: ToolCall) -> str:
        if call.parse_error is not None:
            return f"Error: {call.parse_error}"

        tool = self._tools.get(call.name)
        if tool is None:
            available = ", ".join(sorted(self._tools)) or "(none)"
            return f"Error: unknown tool '{call.name}'. Available tools: {available}."

        try:
            return tool.execute(call.arguments)
        except Exception as exc:  # Keep loop resilient to unexpected tool failures
            return f"Error executing tool '{call.name}': {exc}"
