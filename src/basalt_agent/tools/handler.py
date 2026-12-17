"""工具注册与统一调用分发器。"""

from collections.abc import Sequence

from basalt_agent.protocols import Tool
from basalt_agent.types import ToolCall, ToolSchema


class ToolHandler:
    """集中管理已注册工具，负责 Schema 导出与工具调用统一分发。"""

    def __init__(self, tools: Sequence[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        """注册单个工具实例；拒绝空名称或重复名称。"""
        name = tool.schema.name.strip()
        if not name:
            raise ValueError("Tool name must be non-empty")
        if name in self._tools:
            raise ValueError(f"Duplicate tool name: {name}")
        self._tools[name] = tool

    def get(self, name: str) -> Tool | None:
        """按工具名查找已注册的工具实例。"""
        return self._tools.get(name)

    @property
    def names(self) -> tuple[str, ...]:
        """按注册顺序返回已注册的工具名称列表。"""
        return tuple(self._tools.keys())

    @property
    def schemas(self) -> tuple[ToolSchema, ...]:
        """按注册顺序返回所有工具的 Schema，用于提供给模型。"""
        return tuple(tool.schema for tool in self._tools.values())

    def handle(self, call: ToolCall) -> str:
        """分发并执行单次工具调用，将错误统一转化为纯文本观察结果。"""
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
