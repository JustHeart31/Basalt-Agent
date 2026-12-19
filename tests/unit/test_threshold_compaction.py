"""双阈值（软阈值折叠 + 硬阈值摘要压缩）策略的离线单元测试。"""

from collections.abc import Sequence

import pytest

from basalt_harness import (
    BasaltAgent,
    ContextManager,
    ExtractiveSummarizer,
    ModelError,
    ModelResponse,
    ModelSummarizer,
    ThresholdCompactionConfig,
    ThresholdCompactionTransform,
    TokenUsage,
    ToolSchema,
)
from basalt_harness.types import Message


class _SpySummarizer:
    """记录摘要调用次数与入参的测试替身。"""

    def __init__(self, reply: str = "SUMMARY_CHECKPOINT") -> None:
        self.reply = reply
        self.calls: list[tuple[str | None, list[Message]]] = []

    def summarize(self, previous_summary: str | None, messages: Sequence[Message]) -> str:
        self.calls.append((previous_summary, [dict(m) for m in messages]))
        return self.reply


class _FailingModel:
    """总是抛出 ModelError 的假模型，用于验证摘要降级路径。"""

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        del messages, tools
        raise ModelError("network error")


class _ScriptedAgentModel:
    """返回预设序列的假模型，同时记录收到的上下文快照。"""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.seen_messages: list[list[Message]] = []

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        del tools
        self.seen_messages.append([dict(m) for m in messages])
        return self._responses.pop(0)


def _assistant_tool_call(call_id: str, name: str = "read_file") -> Message:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": "{}"},
            }
        ],
    }


def test_threshold_config_validation() -> None:
    """非法阈值或参数应立即抛出 ValueError。"""
    with pytest.raises(ValueError, match="Thresholds"):
        ThresholdCompactionConfig(soft_threshold=0.8, hard_threshold=0.7)
    with pytest.raises(ValueError, match="keep_recent_messages"):
        ThresholdCompactionConfig(keep_recent_messages=0)
    with pytest.raises(ValueError, match="token_budget"):
        ThresholdCompactionConfig(token_budget=0)


def test_below_soft_threshold_passes_through_without_modification() -> None:
    """未达到软阈值时应原样透传消息，不触发折叠或摘要。"""
    spy = _SpySummarizer()
    transform = ThresholdCompactionTransform(
        ThresholdCompactionConfig(token_budget=1000, soft_threshold=0.6, hard_threshold=0.85),
        summarizer=spy,
    )
    ctx = ContextManager(system_prompt="sys", transforms=[transform], token_budget=1000)
    ctx.add_user("hello")
    ctx.add_tool("c1", "short output")

    built = ctx.build_messages()
    assert len(built) == 3
    assert transform.compaction_stats.soft_triggers == 0
    assert transform.compaction_stats.hard_triggers == 0
    assert spy.calls == []


def test_soft_threshold_folds_old_tools_and_protects_recent_group() -> None:
    """处于软阈值与硬阈值之间时，仅折叠保护窗口外的大块工具输出，绝不破坏近期完整调用组。"""
    spy = _SpySummarizer()
    transform = ThresholdCompactionTransform(
        ThresholdCompactionConfig(
            token_budget=500,
            soft_threshold=0.50,
            hard_threshold=0.95,
            keep_recent_messages=2,
            soft_tool_preview_chars=60,
        ),
        summarizer=spy,
    )
    ctx = ContextManager(system_prompt="S" * 40, transforms=[transform], token_budget=500)
    ctx.add_message(_assistant_tool_call("c1"))
    ctx.add_tool("c1", "OLD_HEAD_" + ("X" * 900) + "_OLD_TAIL")  # ~230 tokens
    ctx.add_message(_assistant_tool_call("c2"))
    ctx.add_tool("c2", "RECENT_" + ("Y" * 300))  # ~77 tokens -> total ~320/500 = 0.64

    built = ctx.build_messages()
    assert transform.compaction_stats.soft_triggers == 1
    assert transform.compaction_stats.soft_folded_messages == 1
    assert transform.compaction_stats.hard_triggers == 0
    assert "[soft-compacted tool output:" in str(built[2]["content"])
    assert "OLD_HEAD_" in str(built[2]["content"])
    assert "_OLD_TAIL" in str(built[2]["content"])
    # 近期工具消息保持原文
    assert str(built[4]["content"]).startswith("RECENT_")
    # 原始历史账本绝对不被污染
    assert len(str(ctx.messages[2]["content"])) > 900


def test_hard_threshold_checkpoints_and_avoids_repeated_resummarization() -> None:
    """触发硬阈值后应生成并缓存检查点，下一轮即使原始账本已超预算也不应重复触发摘要。"""
    spy = _SpySummarizer(reply="NEEDLE_42_OK")
    transform = ThresholdCompactionTransform(
        ThresholdCompactionConfig(
            token_budget=300,
            soft_threshold=0.50,
            hard_threshold=0.80,
            keep_recent_messages=2,
            soft_tool_preview_chars=80,
            soft_fold_old_user_chars=None,
        ),
        summarizer=spy,
    )
    ctx = ContextManager(system_prompt="S" * 40, transforms=[transform], token_budget=300)
    ctx.add_user("U1 " + ("A" * 500))  # ~125 tokens
    ctx.add_user("U2 " + ("B" * 500))  # ~125 tokens
    ctx.add_user("U3 " + ("C" * 320))  # ~80 tokens -> total ~340 > 240 (0.80)

    view1 = ctx.build_messages()
    assert transform.compaction_stats.hard_triggers == 1
    assert transform.compaction_stats.summarizer_calls == 1
    assert len(spy.calls) == 1
    assert any("NEEDLE_42_OK" in str(m.get("content")) for m in view1)

    # 追加一条小消息：此时原始账本仍 > 300 tokens，但编译后的活跃视图远低于硬阈值，不应再摘要
    ctx.add_user("small follow-up")
    view2 = ctx.build_messages()
    assert transform.compaction_stats.hard_triggers == 1
    assert len(spy.calls) == 1
    assert str(view2[-1]["content"]) == "small follow-up"

    # 继续大量增长使活跃视图再次超过硬阈值，触发第二次硬压缩并合并前次摘要
    ctx.add_user("U4 " + ("D" * 900))
    view3 = ctx.build_messages()
    assert transform.compaction_stats.hard_triggers == 2
    assert len(spy.calls) == 2
    assert spy.calls[1][0] == "NEEDLE_42_OK"
    assert len(view3) < len(ctx.messages)


def test_hard_split_never_breaks_assistant_tool_group() -> None:
    """硬阈值切分点对齐时不得切断 assistant(tool_calls) 与后续 tool 观察消息。"""
    spy = _SpySummarizer(reply="COMPACTED")
    transform = ThresholdCompactionTransform(
        ThresholdCompactionConfig(
            token_budget=250,
            soft_threshold=0.50,
            hard_threshold=0.75,
            keep_recent_messages=1,
            soft_tool_preview_chars=80,
            soft_fold_old_user_chars=None,
        ),
        summarizer=spy,
    )
    ctx = ContextManager(system_prompt="sys", transforms=[transform], token_budget=250)
    ctx.add_user("Q1 " + ("A" * 500))
    ctx.add_message(_assistant_tool_call("c_recent"))
    ctx.add_tool("c_recent", "T " + ("B" * 400))

    built = ctx.build_messages()
    # keep_recent=1 原本会落在最后一个 tool 消息上，安全对齐必须回退到包含其 assistant 调用消息
    assert built[2]["role"] == "assistant"
    assert built[3]["role"] == "tool"
    assert built[3]["tool_call_id"] == "c_recent"


def test_model_summarizer_falls_back_to_extractive_on_error() -> None:
    """ModelSummarizer 在底层模型报错时应降级到 ExtractiveSummarizer。"""
    fallback = ExtractiveSummarizer(max_chars=500)
    summarizer = ModelSummarizer(model=_FailingModel(), fallback=fallback)
    out = summarizer.summarize(
        "Earlier fact: KEY=99",
        [{"role": "user", "content": "noise\nNEEDLE code=ALPHA77\nmore noise"}],
    )
    assert "KEY=99" in out
    assert "NEEDLE code=ALPHA77" in out


def test_threshold_compaction_end_to_end_with_basalt_harness() -> None:
    """与 BasaltAgent 集成时，模型看到压缩后视图，同时完整历史保持不变。"""
    spy = _SpySummarizer(reply="PRESERVED_FACT=XYZ")
    transform = ThresholdCompactionTransform(
        ThresholdCompactionConfig(
            token_budget=200,
            soft_threshold=0.50,
            hard_threshold=0.80,
            keep_recent_messages=2,
            soft_fold_old_user_chars=None,
        ),
        summarizer=spy,
    )
    ctx = ContextManager(system_prompt="sys", transforms=[transform], token_budget=200)
    ctx.add_user("old huge chunk " + ("Z" * 800))
    ctx.add_assistant(ModelResponse(content="ack"))

    model = _ScriptedAgentModel(
        [
            ModelResponse(
                content="done",
                tool_calls=(),
                usage=TokenUsage(prompt_tokens=90, completion_tokens=10, total_tokens=100),
            )
        ]
    )
    agent = BasaltAgent(model=model, context_manager=ctx)
    result = agent.run("final question")

    assert result.content == "done"
    assert transform.compaction_stats.hard_triggers == 1
    assert any("PRESERVED_FACT=XYZ" in str(m.get("content")) for m in model.seen_messages[0])
    assert "old huge chunk" in str(agent.messages[1]["content"])
