"""基于全局对话历史（messages）与工具调用的最简 Agent 主循环。"""

from collections.abc import Sequence

from basalt_agent.protocols import Model, Tool
from basalt_agent.types import AgentResult, Message, ToolCall

DEFAULT_SYSTEM_PROMPT = (
    "You are Basalt, a concise and reliable assistant. "
    "Use the bash tool when you need to inspect or modify the environment, "
    "and answer directly once no more tool calls are needed."
)


class BasaltAgent:
    """以共享全局 `messages` 列表驱动的最简 Agent Loop。

    终止条件：当模型返回结果不再包含任何工具调用时自然结束；
    同时提供 `max_steps` 上限作为防死循环安全护栏。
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

        # 支持直接复用外部传入的全局 messages，或在初始化时创建新的对话列表
        if messages is not None:
            self.messages = messages
        elif system_prompt:
            self.messages = [{"role": "system", "content": system_prompt}]
        else:
            self.messages = []

    def run(self, prompt: str) -> AgentResult:
        """将用户输入追加到全局 `self.messages`，循环执行直至模型不再发起工具调用。"""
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

            # 终止条件：LLM 返回结果不再包含工具调用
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
        """执行单次工具调用；参数解析或工具异常会转为文本错误返回给模型。"""
        if call.parse_error is not None:
            return f"Error: {call.parse_error}"

        tool = self._tools.get(call.name)
        if tool is None:
            available = ", ".join(sorted(self._tools)) or "(none)"
            return f"Error: unknown tool '{call.name}'. Available tools: {available}."

        try:
            return tool.execute(call.arguments)
        except Exception as exc:  # 捕获工具意外异常，避免单步失败直接中断主循环
            return f"Error executing tool '{call.name}': {exc}"
