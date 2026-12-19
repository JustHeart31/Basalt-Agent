"""可扩展的 Agent Hook 机制：PreToolHook、PostToolHook、StopHook 及内置检查器。"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from basalt_harness.types import Message, StopReason, ToolCall

DEFAULT_BLOCKED_BASH_PATTERNS: tuple[str, ...] = (
    r"\brm\s+-[^\n]*(?:rf|fr)[^\n]*\s+/(?:\s|$)",
    r"\bmkfs(?:\.[a-z0-9_+-]+)?\b",
    r"\bdd\s+if=",
    r":\(\)\s*\{",
    r"\b(?:shutdown|reboot)\b",
)

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_DEFAULT_STOP_FEEDBACK = "Please continue and complete the remaining checks before stopping."


def _truncate(text: str, max_chars: int) -> str:
    """超过字符上限时保留首尾片段，避免输出格式检查后仍撑爆上下文。"""
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    head = max_chars // 2
    tail = max_chars - head
    return f"{text[:head]}\n... [truncated {omitted} chars] ...\n{text[-tail:]}"


@dataclass(frozen=True, slots=True)
class PreToolContext:
    """工具执行前 Hook 的只读上下文。"""

    call: ToolCall


@dataclass(frozen=True, slots=True)
class PreToolDecision:
    """工具执行前 Hook 的检查决策。"""

    allow: bool = True
    reason: str | None = None

    @classmethod
    def permit(cls) -> "PreToolDecision":
        """构造放行决策。"""
        return cls(allow=True, reason=None)

    @classmethod
    def deny(cls, reason: str) -> "PreToolDecision":
        """构造拒绝决策并附带原因说明。"""
        return cls(allow=False, reason=reason)


@dataclass(frozen=True, slots=True)
class PostToolContext:
    """工具执行后 Hook 的上下文。"""

    call: ToolCall
    output: str
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class PostToolDecision:
    """工具执行后 Hook 的输出改写决策；`output=None` 表示保持原样。"""

    output: str | None = None


@dataclass(frozen=True, slots=True)
class StopContext:
    """Agent 准备停止时的只读上下文。"""

    content: str
    steps: int
    stop_reason: StopReason
    messages: Sequence[Message]


@dataclass(frozen=True, slots=True)
class StopDecision:
    """StopHook 返回的控制决策；`allow_stop=False` 可要求模型继续执行。"""

    allow_stop: bool = True
    feedback: str | None = None

    @classmethod
    def stop(cls) -> "StopDecision":
        """允许 Agent 正常结束本轮运行。"""
        return cls(allow_stop=True, feedback=None)

    @classmethod
    def continue_with(cls, feedback: str) -> "StopDecision":
        """阻止停止，并注入反馈提示推动模型继续执行。"""
        return cls(allow_stop=False, feedback=feedback)


class PreToolHook(Protocol):
    """工具执行前 Hook 协议：可用于权限校验、危险命令拦截或人工确认。"""

    def __call__(self, context: PreToolContext, /) -> PreToolDecision | None:
        """返回 `PreToolDecision`；返回 `None` 等同于放行。"""
        ...


class PostToolHook(Protocol):
    """工具执行后 Hook 协议：可用于输出格式检查、清洗或脱敏。"""

    def __call__(self, context: PostToolContext, /) -> PostToolDecision | None:
        """返回 `PostToolDecision` 改写输出，或返回 `None` 保持原样。"""
        ...


class StopHook(Protocol):
    """Agent 结束前 Hook 协议：可用于收尾校验或打回续跑。"""

    def __call__(self, context: StopContext, /) -> StopDecision | None:
        """返回 `StopDecision`；返回 `None` 等同于允许停止。"""
        ...


class HookRegistry:
    """集中管理并按顺序调度 PreToolHook、PostToolHook 与 StopHook。"""

    def __init__(
        self,
        *,
        pre_tool: Sequence[PreToolHook] = (),
        post_tool: Sequence[PostToolHook] = (),
        stop: Sequence[StopHook] = (),
    ) -> None:
        self._pre_tool: list[PreToolHook] = list(pre_tool)
        self._post_tool: list[PostToolHook] = list(post_tool)
        self._stop: list[StopHook] = list(stop)

    def add_pre_tool(self, hook: PreToolHook) -> None:
        """追加一个工具执行前 Hook。"""
        self._pre_tool.append(hook)

    def add_post_tool(self, hook: PostToolHook) -> None:
        """追加一个工具执行后 Hook。"""
        self._post_tool.append(hook)

    def add_stop(self, hook: StopHook) -> None:
        """追加一个结束前 Hook。"""
        self._stop.append(hook)

    @property
    def pre_tool_hooks(self) -> tuple[PreToolHook, ...]:
        """返回已注册的 PreToolHook 只读元组。"""
        return tuple(self._pre_tool)

    @property
    def post_tool_hooks(self) -> tuple[PostToolHook, ...]:
        """返回已注册的 PostToolHook 只读元组。"""
        return tuple(self._post_tool)

    @property
    def stop_hooks(self) -> tuple[StopHook, ...]:
        """返回已注册的 StopHook 只读元组。"""
        return tuple(self._stop)

    def run_pre_tool(self, context: PreToolContext) -> PreToolDecision:
        """按顺序执行 PreToolHook；任一拒绝立即短路，异常采用 fail-closed 拦截。"""
        for hook in self._pre_tool:
            try:
                decision = hook(context)
            except Exception as exc:
                return PreToolDecision.deny(f"Pre-tool hook failed: {exc}")
            if decision is not None and not decision.allow:
                reason = decision.reason or f"Tool '{context.call.name}' blocked by pre-tool hook."
                return PreToolDecision.deny(reason)
        return PreToolDecision.permit()

    def run_post_tool(self, context: PostToolContext) -> str:
        """按顺序链式执行 PostToolHook，将上一跳输出传递给下一跳检查器。"""
        current_output = context.output
        for hook in self._post_tool:
            current_context = PostToolContext(
                call=context.call,
                output=current_output,
                is_error=context.is_error,
            )
            decision = hook(current_context)
            if decision is not None and decision.output is not None:
                current_output = decision.output
        return current_output

    def run_stop(self, context: StopContext) -> StopDecision:
        """按顺序执行 StopHook；达到 `max_steps` 时仍通知所有 Hook 但禁止阻止停机。"""
        if context.stop_reason == "max_steps":
            for hook in self._stop:
                hook(context)
            return StopDecision.stop()

        for hook in self._stop:
            decision = hook(context)
            if decision is not None and not decision.allow_stop:
                feedback = (decision.feedback or "").strip() or _DEFAULT_STOP_FEEDBACK
                return StopDecision.continue_with(feedback)
        return StopDecision.stop()


@dataclass(slots=True)
class PermissionPreToolHook:
    """基于黑白名单、高危命令拦截与可选确认回调的权限检查 PreHook。"""

    allowed_tools: frozenset[str] | None = None
    denied_tools: frozenset[str] = frozenset()
    blocked_bash_patterns: tuple[str, ...] = DEFAULT_BLOCKED_BASH_PATTERNS
    require_confirmation_tools: frozenset[str] = frozenset()
    confirm_callback: Callable[[ToolCall], bool] | None = None
    _compiled_bash_patterns: tuple[re.Pattern[str], ...] = field(default=(), init=False, repr=False)

    def __post_init__(self) -> None:
        self._compiled_bash_patterns = tuple(
            re.compile(pattern, re.IGNORECASE) for pattern in self.blocked_bash_patterns
        )

    def __call__(self, context: PreToolContext) -> PreToolDecision:
        """执行多层权限检查；未通过时返回明确的拒绝决策。"""
        call = context.call
        if call.name in self.denied_tools:
            return PreToolDecision.deny(f"Permission denied: tool '{call.name}' is disabled.")

        if self.allowed_tools is not None and call.name not in self.allowed_tools:
            return PreToolDecision.deny(f"Permission denied: tool '{call.name}' is not allowed.")

        if call.name == "bash":
            command = call.arguments.get("command")
            if isinstance(command, str):
                for pattern in self._compiled_bash_patterns:
                    if pattern.search(command):
                        return PreToolDecision.deny(
                            "Permission denied: bash command matched blocked safety pattern."
                        )

        if call.name in self.require_confirmation_tools:
            if self.confirm_callback is None:
                return PreToolDecision.deny(
                    f"Permission denied: tool '{call.name}' requires confirmation, "
                    "but no confirm_callback is configured."
                )
            if not self.confirm_callback(call):
                return PreToolDecision.deny(
                    f"Permission denied: execution of '{call.name}' was rejected."
                )

        return PreToolDecision.permit()


@dataclass(slots=True)
class OutputFormatPostToolHook:
    """规范化工具返回文本格式（ANSI 清理、换行符统一、非空兜底与长度截断）。"""

    max_chars: int = 12_000
    strip_ansi: bool = True
    normalize_newlines: bool = True
    ensure_non_empty: bool = True
    prefix_tool_name: bool = False

    def __post_init__(self) -> None:
        if self.max_chars <= 0:
            raise ValueError("max_chars must be positive")

    def __call__(self, context: PostToolContext) -> PostToolDecision | None:
        """对工具输出执行格式检查与规范化，内容无变化时返回 None。"""
        normalized = context.output
        if self.strip_ansi:
            normalized = _ANSI_ESCAPE_RE.sub("", normalized)
        if self.normalize_newlines:
            normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
        if self.ensure_non_empty and not normalized.strip():
            normalized = "(no output)"

        if self.prefix_tool_name:
            prefix = f"[tool:{context.call.name}]"
            if not normalized.startswith(prefix):
                normalized = f"{prefix}\n{normalized}"

        normalized = _truncate(normalized, self.max_chars)
        if normalized == context.output:
            return None
        return PostToolDecision(output=normalized)
