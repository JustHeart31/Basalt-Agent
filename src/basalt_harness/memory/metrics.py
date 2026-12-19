"""上下文管理对比所需的轨迹指标、Prefix-Reuse FLOPs 计算与模型包装追踪器。"""

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from basalt_harness.context import estimate_message_tokens, estimate_messages_tokens
from basalt_harness.protocols import Model
from basalt_harness.types import Message, ModelResponse, TokenUsage, ToolSchema

MessageKey = tuple[str, str, str, str]
CallRole = Literal["agent", "summarizer"]


@dataclass(frozen=True, slots=True)
class ModelFlopProfile:
    """用于估算 Prefix-Reuse FLOPs 的模型结构参数配置（对应论文 Appendix C 公式 7-9）。"""

    name: str
    num_layers: int
    hidden_size: int
    mlp_width: int
    full_attn_layers: int
    num_query_heads: int
    num_kv_heads: int
    head_dim: int
    linear_attn_layers: int = 0
    linear_key_heads: int = 0
    linear_value_heads: int = 0
    linear_key_dim: int = 0
    linear_value_dim: int = 0

    @property
    def c_token(self) -> float:
        """每 Token 线性投影与 MLP 计算开销（FLOPs / token，按乘加 2 FLOPs 计）。"""
        mlp = 6.0 * self.num_layers * self.hidden_size * self.mlp_width
        full_proj = self.full_attn_layers * (
            2.0
            * self.hidden_size
            * (2.0 * self.num_query_heads * self.head_dim + 2.0 * self.num_kv_heads * self.head_dim)
            + 2.0 * self.num_query_heads * self.head_dim * self.hidden_size
        )
        lin_proj = self.linear_attn_layers * (
            2.0
            * self.hidden_size
            * (
                2.0 * self.linear_key_heads * self.linear_key_dim
                + 2.0 * self.linear_value_heads * self.linear_value_dim
                + 2.0 * self.linear_value_heads
            )
            + 2.0 * self.linear_value_heads * self.linear_value_dim * self.hidden_size
        )
        return mlp + full_proj + lin_proj

    @property
    def c_attn(self) -> float:
        """全注意力层每个 Query-Key 对的计算开销（FLOPs / pair）。"""
        return 4.0 * self.full_attn_layers * self.num_query_heads * self.head_dim


QWEN3_6_27B_PROFILE = ModelFlopProfile(
    name="Qwen3.6-27B",
    num_layers=64,
    hidden_size=5120,
    mlp_width=17_408,
    full_attn_layers=16,
    num_query_heads=24,
    num_kv_heads=4,
    head_dim=256,
    linear_attn_layers=48,
    linear_key_heads=16,
    linear_value_heads=48,
    linear_key_dim=128,
    linear_value_dim=128,
)


def compute_turn_flops(
    prompt_tokens: int,
    reused_prefix_tokens: int,
    generated_tokens: int,
    profile: ModelFlopProfile = QWEN3_6_27B_PROFILE,
) -> float:
    """依据论文公式 (9) 计算单轮推理在标准前缀缓存复用下的 FLOPs。"""
    p = max(0, prompt_tokens)
    r = max(0, min(reused_prefix_tokens, p))
    g = max(0, generated_tokens)
    u = p - r
    linear_term = profile.c_token * (u + g)
    attn_term = profile.c_attn * (0.5 * (p * p - r * r) + g * p + 0.5 * g * g)
    return linear_term + attn_term


def _canonical_json(value: Any) -> str:
    """将消息字段规范化为确定性字符串，用于前缀匹配判等。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except TypeError:
        return str(value)


def canonicalize_message(message: Message) -> MessageKey:
    """提取单条消息的可哈希规范键，用于模拟 Radix-Tree 消息前缀复用。"""
    role = str(message.get("role", ""))
    content = _canonical_json(message.get("content"))
    tool_calls = _canonical_json(message.get("tool_calls"))
    tool_call_id = str(message.get("tool_call_id") or "")
    return (role, content, tool_calls, tool_call_id)


def compute_prefix_reuse_tokens(
    history_prompts: Sequence[tuple[MessageKey, ...]],
    current_messages: Sequence[Message],
) -> tuple[int, int, int]:
    """计算当前消息序列与历史所有提示词的最长公共消息前缀。

    返回 `(匹配的消息条数, 匹配前缀的估算 Token 数, 当前消息总估算 Token 数)`。
    """
    current_est = estimate_messages_tokens(current_messages)
    if not current_messages or not history_prompts:
        return 0, 0, current_est

    current_keys = tuple(canonicalize_message(msg) for msg in current_messages)
    best_match_count = 0
    for past_keys in history_prompts:
        limit = min(len(past_keys), len(current_keys))
        matched = 0
        while matched < limit and past_keys[matched] == current_keys[matched]:
            matched += 1
        if matched > best_match_count:
            best_match_count = matched

    if best_match_count == 0:
        return 0, 0, current_est

    reused_est = sum(estimate_message_tokens(msg) for msg in current_messages[:best_match_count])
    reused_est = min(reused_est, current_est)
    return best_match_count, reused_est, current_est


@dataclass(frozen=True, slots=True)
class TurnMetrics:
    """单次模型调用的上下文规模、前缀复用与算力开销记录。"""

    turn_index: int
    role: CallRole
    message_count: int
    matched_prefix_messages: int
    estimated_prompt_tokens: int
    prompt_tokens: int
    reused_prefix_tokens: int
    prefill_tokens: int
    completion_tokens: int
    flops: float
    elapsed_seconds: float
    budget_exceeded: bool


@dataclass(frozen=True, slots=True)
class TrajectoryMetrics:
    """整条 Agent 轨迹的汇总效率与上下文指标。"""

    agent_turns: int
    summarizer_calls: int
    peak_prompt_tokens: int
    final_prompt_tokens: int
    agent_prompt_tokens: int
    summarizer_prompt_tokens: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_prefill_tokens: int
    total_reused_prefix_tokens: int
    prefix_cache_hit_rate: float
    prefix_reuse_flops: float
    agent_flops: float
    summarizer_flops: float
    budget_exceeded_turns: int
    elapsed_seconds: float


@dataclass
class TrajectoryTracker:
    """按论文 Appendix C 规范记录整条轨迹的 Prefix-Reuse FLOPs 与上下文指标。"""

    profile: ModelFlopProfile = QWEN3_6_27B_PROFILE
    token_budget: int | None = None
    _agent_prompt_history: list[tuple[MessageKey, ...]] = field(default_factory=list, init=False)
    _turns: list[TurnMetrics] = field(default_factory=list, init=False)

    @property
    def turns(self) -> tuple[TurnMetrics, ...]:
        """返回按时间顺序记录的每轮调用指标。"""
        return tuple(self._turns)

    def record_call(
        self,
        *,
        role: CallRole,
        messages: Sequence[Message],
        response: ModelResponse,
        elapsed_seconds: float,
        token_budget: int | None = None,
    ) -> TurnMetrics:
        """记录一次模型调用的 Token 用量、前缀命中情况与 FLOPs。"""
        matched_msgs = 0
        reused_est = 0
        curr_est = estimate_messages_tokens(messages)
        if role == "agent":
            matched_msgs, reused_est, curr_est = compute_prefix_reuse_tokens(
                self._agent_prompt_history, messages
            )
            self._agent_prompt_history.append(tuple(canonicalize_message(msg) for msg in messages))

        usage: TokenUsage | None = response.usage
        if usage is not None and usage.prompt_tokens > 0:
            prompt_tokens = usage.prompt_tokens
        else:
            prompt_tokens = curr_est

        if usage is not None and usage.completion_tokens > 0:
            completion_tokens = usage.completion_tokens
        else:
            completion_tokens = _estimate_response_tokens(response)

        if role == "agent" and curr_est > 0 and reused_est > 0:
            reused_tokens = round(prompt_tokens * (reused_est / curr_est))
            reused_tokens = max(0, min(prompt_tokens, reused_tokens))
        else:
            reused_tokens = 0

        prefill_tokens = max(0, prompt_tokens - reused_tokens)
        flops = compute_turn_flops(
            prompt_tokens=prompt_tokens,
            reused_prefix_tokens=reused_tokens,
            generated_tokens=completion_tokens,
            profile=self.profile,
        )
        effective_budget = token_budget if token_budget is not None else self.token_budget
        budget_exceeded = effective_budget is not None and prompt_tokens > effective_budget

        turn = TurnMetrics(
            turn_index=len(self._turns) + 1,
            role=role,
            message_count=len(messages),
            matched_prefix_messages=matched_msgs,
            estimated_prompt_tokens=curr_est,
            prompt_tokens=prompt_tokens,
            reused_prefix_tokens=reused_tokens,
            prefill_tokens=prefill_tokens,
            completion_tokens=completion_tokens,
            flops=flops,
            elapsed_seconds=elapsed_seconds,
            budget_exceeded=budget_exceeded,
        )
        self._turns.append(turn)
        return turn

    def summary(self) -> TrajectoryMetrics:
        """汇总所有主循环与摘要调用的指标快照。"""
        agent_turns = [t for t in self._turns if t.role == "agent"]
        sum_turns = [t for t in self._turns if t.role == "summarizer"]

        agent_prompt_tokens = sum(t.prompt_tokens for t in agent_turns)
        summarizer_prompt_tokens = sum(t.prompt_tokens for t in sum_turns)
        total_prompt_tokens = agent_prompt_tokens + summarizer_prompt_tokens
        total_completion_tokens = sum(t.completion_tokens for t in self._turns)
        total_prefill_tokens = sum(t.prefill_tokens for t in self._turns)
        total_reused_prefix_tokens = sum(t.reused_prefix_tokens for t in agent_turns)

        hit_rate = (
            total_reused_prefix_tokens / agent_prompt_tokens if agent_prompt_tokens > 0 else 0.0
        )
        agent_flops = sum(t.flops for t in agent_turns)
        summarizer_flops = sum(t.flops for t in sum_turns)

        return TrajectoryMetrics(
            agent_turns=len(agent_turns),
            summarizer_calls=len(sum_turns),
            peak_prompt_tokens=max((t.prompt_tokens for t in agent_turns), default=0),
            final_prompt_tokens=agent_turns[-1].prompt_tokens if agent_turns else 0,
            agent_prompt_tokens=agent_prompt_tokens,
            summarizer_prompt_tokens=summarizer_prompt_tokens,
            total_prompt_tokens=total_prompt_tokens,
            total_completion_tokens=total_completion_tokens,
            total_prefill_tokens=total_prefill_tokens,
            total_reused_prefix_tokens=total_reused_prefix_tokens,
            prefix_cache_hit_rate=hit_rate,
            prefix_reuse_flops=agent_flops + summarizer_flops,
            agent_flops=agent_flops,
            summarizer_flops=summarizer_flops,
            budget_exceeded_turns=sum(1 for t in agent_turns if t.budget_exceeded),
            elapsed_seconds=sum(t.elapsed_seconds for t in self._turns),
        )


def _estimate_response_tokens(response: ModelResponse) -> int:
    """当模型未返回 completion_tokens 时，估算单次输出长度。"""
    chars = len(response.content or "")
    if response.reasoning_content:
        chars += len(response.reasoning_content)
    for call in response.tool_calls:
        chars += len(call.name) + len(call.raw_arguments)
    return 0 if chars == 0 else max(1, chars // 4)


@dataclass(slots=True)
class TrackingModel:
    """透明代理任意 `Model`，在不侵入主循环的前提下采集每次调用的轨迹指标。"""

    model: Model
    tracker: TrajectoryTracker
    role: CallRole = "agent"
    token_budget: int | None = None

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        """透传调用底层模型并自动记录该轮上下文规模与 FLOPs。"""
        started = time.perf_counter()
        response = self.model.generate(messages, tools=tools)
        elapsed = (
            response.elapsed_seconds
            if response.elapsed_seconds is not None
            else (time.perf_counter() - started)
        )
        self.tracker.record_call(
            role=self.role,
            messages=messages,
            response=response,
            elapsed_seconds=elapsed,
            token_budget=self.token_budget,
        )
        return response
