"""Prefix-Reuse FLOPs 计算与轨迹效率指标的离线单元测试。"""

from collections.abc import Sequence

import pytest

from basalt_harness import (
    QWEN3_6_27B_PROFILE,
    ModelResponse,
    TokenUsage,
    ToolSchema,
    TrackingModel,
    TrajectoryTracker,
    compute_prefix_reuse_tokens,
    compute_turn_flops,
)
from basalt_harness.types import Message


class _StubModel:
    """按固定响应序列返回的测试桩模型。"""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        del messages, tools
        return self._responses.pop(0)


def test_qwen3_6_27b_flops_matches_paper_figure_14() -> None:
    """Qwen3.6-27B 的单轮 FLOPs 应与论文 Figure 14 示例数值一致。"""
    assert QWEN3_6_27B_PROFILE.c_token == pytest.approx(48.70e9, rel=1e-3)
    assert QWEN3_6_27B_PROFILE.c_attn == pytest.approx(3.932e5, rel=1e-3)

    append_only = compute_turn_flops(20_000, 18_000, 500, QWEN3_6_27B_PROFILE)
    mid_edit = compute_turn_flops(20_000, 10_000, 500, QWEN3_6_27B_PROFILE)
    no_cache = compute_turn_flops(20_000, 0, 500, QWEN3_6_27B_PROFILE)

    assert append_only == pytest.approx(1.41e14, rel=0.01)
    assert mid_edit == pytest.approx(5.74e14, rel=0.01)
    assert no_cache == pytest.approx(10.81e14, rel=0.01)


def test_compute_prefix_reuse_tokens_across_append_and_mid_edit() -> None:
    """前缀匹配应在只追加时复用前缀、在中间修改时回退到修改点之前。"""
    sys_msg: Message = {"role": "system", "content": "S" * 400}
    u1: Message = {"role": "user", "content": "U" * 400}
    a1: Message = {"role": "assistant", "content": "A" * 400}
    u2: Message = {"role": "user", "content": "N" * 400}

    prompt1 = [sys_msg, u1]
    prompt2 = [sys_msg, u1, a1, u2]
    prompt3_mid_edit = [sys_msg, {"role": "user", "content": "EDITED"}, a1, u2]
    prompt4_new_sys = [{"role": "system", "content": "CHANGED"}, u1, a1, u2]

    from basalt_harness.memory.metrics import canonicalize_message

    history = [tuple(canonicalize_message(m) for m in prompt1)]
    matched, reused_est, curr_est = compute_prefix_reuse_tokens(history, prompt2)
    assert matched == 2
    assert reused_est == 200
    assert curr_est == 400

    history.append(tuple(canonicalize_message(m) for m in prompt2))
    matched_mid, reused_mid, _ = compute_prefix_reuse_tokens(history, prompt3_mid_edit)
    assert matched_mid == 1
    assert reused_mid == 100

    matched_none, reused_none, _ = compute_prefix_reuse_tokens(history, prompt4_new_sys)
    assert matched_none == 0
    assert reused_none == 0


def test_tracking_model_separates_agent_and_summarizer_metrics() -> None:
    """TrackingModel 应区分主循环与摘要调用，并准确统计命中率与超预算轮次。"""
    tracker = TrajectoryTracker(token_budget=150)
    stub = _StubModel(
        [
            ModelResponse(
                content="step1",
                usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
                elapsed_seconds=0.1,
            ),
            ModelResponse(
                content="summary",
                usage=TokenUsage(prompt_tokens=80, completion_tokens=15, total_tokens=95),
                elapsed_seconds=0.2,
            ),
            ModelResponse(
                content="step2",
                usage=TokenUsage(prompt_tokens=180, completion_tokens=30, total_tokens=210),
                elapsed_seconds=0.15,
            ),
        ]
    )
    agent_model = TrackingModel(model=stub, tracker=tracker, role="agent")
    sum_model = TrackingModel(model=stub, tracker=tracker, role="summarizer")

    sys_msg: Message = {"role": "system", "content": "sys " * 40}
    u1: Message = {"role": "user", "content": "task " * 40}
    u2: Message = {"role": "user", "content": "next " * 40}

    agent_model.generate([sys_msg, u1])
    sum_model.generate([{"role": "user", "content": "summarize this"}])
    agent_model.generate([sys_msg, u1, u2])

    summary = tracker.summary()
    assert summary.agent_turns == 2
    assert summary.summarizer_calls == 1
    assert summary.peak_prompt_tokens == 180
    assert summary.final_prompt_tokens == 180
    assert summary.agent_prompt_tokens == 280
    assert summary.summarizer_prompt_tokens == 80
    assert summary.total_prompt_tokens == 360
    assert summary.total_completion_tokens == 65
    assert summary.budget_exceeded_turns == 1
    assert summary.total_reused_prefix_tokens > 0
    assert 0.0 < summary.prefix_cache_hit_rate < 1.0
    assert summary.prefix_reuse_flops == pytest.approx(
        summary.agent_flops + summary.summarizer_flops
    )
