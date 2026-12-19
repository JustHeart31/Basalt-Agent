"""ContextManager 统筹骨架、统计快照与 Transform 管线的离线单元测试。"""

from collections.abc import Sequence

import pytest

from basalt_harness import (
    ContextManager,
    ContextStats,
    Model,
    ModelResponse,
    TokenUsage,
    ToolCall,
    estimate_messages_tokens,
)
from basalt_harness.types import Message


def test_context_manager_init_and_message_appending() -> None:
    """应支持空初始化、system_prompt 初始化、外部 messages 复用与语义化追加。"""
    empty = ContextManager()
    assert empty.messages == []
    assert empty.token_budget is None
    assert empty.transforms == ()

    with_sys = ContextManager(system_prompt="sys prompt", token_budget=1000)
    assert with_sys.messages == [{"role": "system", "content": "sys prompt"}]
    assert with_sys.token_budget == 1000

    external: list[Message] = [{"role": "user", "content": "existing"}]
    reused = ContextManager(system_prompt="ignored", messages=external)
    reused.add_user("hello")
    reused.add_assistant(
        ModelResponse(
            content="checking",
            tool_calls=(
                ToolCall(
                    id="c1",
                    name="bash",
                    arguments={"command": "ls"},
                    raw_arguments='{"command": "ls"}',
                ),
            ),
        )
    )
    reused.add_tool("c1", "file.py")
    reused.add_message({"role": "assistant", "content": "done"})

    assert reused.messages is external
    assert [m["role"] for m in external] == ["user", "user", "assistant", "tool", "assistant"]
    assert external[3] == {"role": "tool", "tool_call_id": "c1", "content": "file.py"}

    with pytest.raises(ValueError, match="token_budget"):
        ContextManager(token_budget=0)


def test_context_stats_and_token_estimation() -> None:
    """stats() 与 estimate_messages_tokens() 应准确统计字符数、估算 Token 与预算比例。"""
    assert estimate_messages_tokens([]) == 0
    assert estimate_messages_tokens([{"role": "user", "content": "hi"}]) == 1

    ctx = ContextManager(token_budget=100)
    ctx.add_user("a" * 40)  # 40 chars -> 10 estimated tokens
    snap1 = ctx.stats()
    assert snap1.message_count == 1
    assert snap1.total_chars == 40
    assert snap1.estimated_tokens == 10
    assert snap1.last_prompt_tokens is None
    assert snap1.usage_ratio == pytest.approx(0.1)

    ctx.record_usage(TokenUsage(prompt_tokens=65, completion_tokens=10, total_tokens=75))
    snap2 = ctx.stats()
    assert snap2.last_prompt_tokens == 65
    assert snap2.usage_ratio == pytest.approx(0.65)

    no_budget = ContextManager()
    assert no_budget.stats().usage_ratio is None


def test_build_messages_runs_transforms_without_mutating_raw_history() -> None:
    """build_messages() 应按顺序执行 Transform 管线，且绝不污染原始 messages 账本。"""
    observed_stats: list[ContextStats] = []

    def mask_user(messages: list[Message], stats: ContextStats) -> list[Message]:
        observed_stats.append(stats)
        for msg in messages:
            if msg.get("role") == "user":
                msg["content"] = f"[masked] {msg['content']}"
        return messages

    def append_hint(messages: list[Message], stats: ContextStats) -> list[Message]:
        observed_stats.append(stats)
        return [*messages, {"role": "system", "content": f"count={stats.message_count}"}]

    ctx = ContextManager(system_prompt="base")
    ctx.add_user("secret input")

    # 无 transform 时返回浅拷贝
    plain = ctx.build_messages()
    assert plain == [
        {"role": "system", "content": "base"},
        {"role": "user", "content": "secret input"},
    ]
    plain[0]["content"] = "mutated"
    assert ctx.messages[0]["content"] == "base"

    # 挂载多级 transform 后顺序流转，原始历史保持干净
    ctx.add_transform(mask_user)
    ctx.add_transform(append_hint)
    compiled = ctx.build_messages()

    assert [m["content"] for m in compiled] == [
        "base",
        "[masked] secret input",
        "count=2",
    ]
    assert [m["content"] for m in ctx.messages] == ["base", "secret input"]
    assert len(observed_stats) == 2
    assert observed_stats[0].message_count == 2


def test_pinned_constraints_deduplicate_validate_and_forward_to_prepare() -> None:
    """pin_constraint 应去重保序、不污染消息字典，并自动透传给 compactor.prepare()。"""
    captured_constraints: list[tuple[str, ...]] = []

    class _RecordingCompactor:
        def prepare(
            self,
            messages: list[Message],
            *,
            model: Model | None = None,
            current_user_prompt: str | None = None,
            pinned_constraints: Sequence[str] = (),
        ) -> str:
            captured_constraints.append(tuple(pinned_constraints))
            return "ok"

    ctx = ContextManager(
        system_prompt="base",
        compactor=_RecordingCompactor(),
        pinned_constraints=("  keep public api  ", "no third-party deps", "keep public api"),
    )
    ctx.pin_constraint("always run check.sh")
    ctx.pin_constraint("  no third-party deps ")

    assert ctx.pinned_constraints == (
        "keep public api",
        "no third-party deps",
        "always run check.sh",
    )
    # 绝不向 OpenAI Message 字典写入非标准字段
    assert all(
        set(msg.keys()) <= {"role", "content", "tool_calls", "tool_call_id"} for msg in ctx.messages
    )

    result = ctx.prepare(current_user_prompt="do work")
    assert result == "ok"
    assert captured_constraints == [
        ("keep public api", "no third-party deps", "always run check.sh")
    ]

    with pytest.raises(ValueError, match="non-empty"):
        ctx.pin_constraint("   ")
