"""Agent 运行期结构化事件契约，用于解耦主循环控制流与终端/UI 展示。"""

from dataclasses import dataclass
from typing import Protocol, TypeAlias

from basalt_harness.types import AgentResult, ModelResponse, ToolCall


@dataclass(frozen=True, slots=True)
class RunStartedEvent:
    """单次 `BasaltAgent.run()` 开始执行时触发。"""

    prompt: str


@dataclass(frozen=True, slots=True)
class StepStartedEvent:
    """新一轮模型推理步开始前触发。"""

    step: int
    max_steps: int | None


@dataclass(frozen=True, slots=True)
class ModelCallStartedEvent:
    """即将向模型发起请求时触发。"""

    step: int


@dataclass(frozen=True, slots=True)
class ModelCallCompletedEvent:
    """模型单轮响应返回并解析完成后触发。"""

    step: int
    response: ModelResponse
    elapsed_seconds: float


@dataclass(frozen=True, slots=True)
class ToolCallStartedEvent:
    """即将调度执行单个工具前触发。"""

    step: int
    call: ToolCall


@dataclass(frozen=True, slots=True)
class ToolCallCompletedEvent:
    """单个工具执行完成（含 Hook 处理）后触发。"""

    step: int
    call: ToolCall
    output: str
    elapsed_seconds: float
    is_error: bool


@dataclass(frozen=True, slots=True)
class StopHookContinuedEvent:
    """StopHook 阻止提前停机并注入续跑反馈时触发。"""

    step: int
    feedback: str


@dataclass(frozen=True, slots=True)
class RunCompletedEvent:
    """单次 `BasaltAgent.run()` 结束（自然完成或触发 max_steps）时触发。"""

    result: AgentResult


AgentEvent: TypeAlias = (
    RunStartedEvent
    | StepStartedEvent
    | ModelCallStartedEvent
    | ModelCallCompletedEvent
    | ToolCallStartedEvent
    | ToolCallCompletedEvent
    | StopHookContinuedEvent
    | RunCompletedEvent
)


class EventHandler(Protocol):
    """Agent 运行期事件订阅者协议。"""

    def __call__(self, event: AgentEvent, /) -> None:
        """接收并处理一条结构化运行事件。"""
        ...
