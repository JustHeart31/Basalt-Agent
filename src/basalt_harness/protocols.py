"""用于隔离 Agent 主循环与具体模型、工具实现的抽象协议。"""

from collections.abc import Sequence
from typing import Any, Protocol

from basalt_harness.types import Message, ModelResponse, ToolSchema


class Model(Protocol):
    """语言模型调用协议：负责根据全局消息历史生成下一轮回复。"""

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        """根据当前对话历史和可用工具列表生成下一轮 assistant 响应。"""
        ...


class Tool(Protocol):
    """可执行工具协议：由 Agent 主循环按名称调度执行。"""

    @property
    def schema(self) -> ToolSchema:
        """返回暴露给模型的工具 Schema。"""
        ...

    def execute(self, arguments: dict[str, Any]) -> str:
        """使用解析后的参数执行工具，返回纯文本观察结果。"""
        ...
