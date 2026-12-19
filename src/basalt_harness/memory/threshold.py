"""双阈值（软阈值折叠 + 硬阈值摘要压缩）上下文管理策略实现。"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from basalt_harness.context import ContextStats, estimate_messages_tokens
from basalt_harness.models.openai_compat import ModelError
from basalt_harness.protocols import Model
from basalt_harness.types import Message

_SOFT_FOLD_PREFIX = "[soft-compacted "
_HARD_SUMMARY_PREFIX = "[CONVERSATION SUMMARY — earlier turns compacted]"

_IMPORTANT_LINE_RE = re.compile(
    r"(NEEDLE|SET\s+K\d+|ANSWER|KEY|ERROR|WARN|TODO|STATUS|VERSION|FILE:|===|<<<|>>>|#[0-9a-f]{4,}|code=)",
    re.IGNORECASE,
)

_DEFAULT_SUMMARY_PROMPT = (
    "You are a precise conversation compactor for an AI coding and research agent. "
    "Compress the provided conversation segment into a concise, high-signal working summary "
    "that replaces the compacted turns.\n"
    "Rules:\n"
    "1. Preserve EVERY exact identifier, key-value fact, needle/code token, checksum, file path, "
    "command, error message, and numerical result verbatim.\n"
    "2. Preserve user goals, key decisions, verified findings, and remaining TODOs.\n"
    "3. Drop verbose filler, raw log noise, and superseded intermediate retries.\n"
    "4. If an earlier summary is provided, merge its surviving facts with the new turns cleanly.\n"
    "5. Output plain text/markdown only, under 1200 characters when possible."
)


class CompactionSummarizer(Protocol):
    """硬阈值压缩所使用的摘要生成器协议。"""

    def summarize(self, previous_summary: str | None, messages: Sequence[Message]) -> str:
        """将旧摘要与即将被替换的一段对话消息合并压缩为新的摘要文本。"""
        ...


def _truncate_text(text: str, max_chars: int) -> str:
    """将长文本截断至上限以内，保留首尾上下文。"""
    if len(text) <= max_chars:
        return text
    if max_chars <= 24:
        return text[:max_chars]
    omitted = len(text) - max_chars
    head = max_chars // 2
    tail = max_chars - head
    return f"{text[:head]}\n... [{omitted} chars omitted] ...\n{text[-tail:]}"


@dataclass(frozen=True, slots=True)
class ExtractiveSummarizer:
    """零依赖确定性抽取式摘要器，适用于离线测试及模型摘要失败时的兜底。"""

    max_chars: int = 1600

    def __post_init__(self) -> None:
        if self.max_chars < 100:
            raise ValueError("max_chars must be at least 100")

    def summarize(self, previous_summary: str | None, messages: Sequence[Message]) -> str:
        """抽取关键标识行与首尾摘要，保证确定性与高信息保留率。"""
        lines: list[str] = []
        if previous_summary:
            lines.append("Earlier summary:")
            lines.append(_truncate_text(previous_summary.strip(), max(120, self.max_chars // 2)))

        for msg in messages:
            role = str(msg.get("role", "unknown"))
            raw_content = msg.get("content")
            content = str(raw_content).strip() if raw_content is not None else ""
            if not content:
                tool_calls = msg.get("tool_calls")
                if isinstance(tool_calls, list) and tool_calls:
                    names = [
                        str(tc.get("function", {}).get("name", "?"))
                        for tc in tool_calls
                        if isinstance(tc, dict)
                    ]
                    lines.append(f"- {role} called tools: {', '.join(names)}")
                continue

            msg_lines = [line.strip() for line in content.splitlines() if line.strip()]
            key_lines = [line for line in msg_lines if _IMPORTANT_LINE_RE.search(line)]
            if key_lines:
                lines.append(f"- {role} key lines:")
                for kl in key_lines[:16]:
                    lines.append(f"  {kl[:240]}")
            elif msg_lines:
                first_line = msg_lines[0][:180]
                lines.append(f"- {role}: {first_line}")

        combined = "\n".join(lines).strip() or "(empty history)"
        return _truncate_text(combined, self.max_chars)


@dataclass(slots=True)
class ModelSummarizer:
    """调用大模型生成硬阈值压缩摘要的摘要器（支持异常时自动降级）。"""

    model: Model
    system_prompt: str = _DEFAULT_SUMMARY_PROMPT
    fallback: CompactionSummarizer | None = None
    max_chars: int = 1600

    def summarize(self, previous_summary: str | None, messages: Sequence[Message]) -> str:
        """请求模型将旧摘要与历史片段整合为紧凑摘要。"""
        sections: list[str] = []
        if previous_summary:
            sections.append(f"## Previous Summary\n{previous_summary.strip()}")
        sections.append("## Conversation Segment to Compact")
        for idx, msg in enumerate(messages, start=1):
            role = str(msg.get("role", "unknown"))
            content = msg.get("content")
            text = str(content) if content is not None else ""
            tool_calls = msg.get("tool_calls")
            header = f"[{idx}] role={role}"
            if msg.get("tool_call_id"):
                header += f" tool_call_id={msg['tool_call_id']}"
            if isinstance(tool_calls, list) and tool_calls:
                names = [
                    str(tc.get("function", {}).get("name", "?"))
                    for tc in tool_calls
                    if isinstance(tc, dict)
                ]
                header += f" tool_calls={','.join(names)}"
            sections.append(f"{header}\n{_truncate_text(text, 2400)}")

        prompt_messages: list[Message] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": "\n\n".join(sections)},
        ]
        try:
            response = self.model.generate(prompt_messages, tools=())
            summary = (response.content or "").strip()
            if summary:
                return _truncate_text(summary, self.max_chars)
        except ModelError:
            if self.fallback is None:
                raise
        if self.fallback is not None:
            return self.fallback.summarize(previous_summary, messages)
        return "(summary unavailable)"


@dataclass(frozen=True, slots=True)
class ThresholdCompactionConfig:
    """软阈值与硬阈值压缩策略配置。"""

    token_budget: int | None = None
    soft_threshold: float = 0.65
    hard_threshold: float = 0.85
    keep_recent_messages: int = 6
    soft_tool_preview_chars: int = 240
    soft_fold_old_user_chars: int | None = 800
    summary_max_chars: int = 1600

    def __post_init__(self) -> None:
        if self.token_budget is not None and self.token_budget <= 0:
            raise ValueError("token_budget must be positive or None")
        if not (0.0 < self.soft_threshold < self.hard_threshold <= 1.0):
            raise ValueError("Thresholds must satisfy 0 < soft_threshold < hard_threshold <= 1.0")
        if self.keep_recent_messages < 1:
            raise ValueError("keep_recent_messages must be at least 1")
        if self.soft_tool_preview_chars < 20:
            raise ValueError("soft_tool_preview_chars must be at least 20")
        if self.soft_fold_old_user_chars is not None and self.soft_fold_old_user_chars < 40:
            raise ValueError("soft_fold_old_user_chars must be at least 40 or None")
        if self.summary_max_chars < 100:
            raise ValueError("summary_max_chars must be at least 100")


@dataclass
class ThresholdCompactionStats:
    """双阈值压缩管线的运行时观测统计。"""

    soft_triggers: int = 0
    hard_triggers: int = 0
    soft_folded_messages: int = 0
    hard_compacted_messages: int = 0
    summarizer_calls: int = 0
    tokens_saved_estimate: int = 0
    last_view_tokens: int = 0
    compacted_until_index: int = 0


def _fold_content(text: str, preview_chars: int, *, label: str) -> str:
    """对旧消息执行确定性的软阈值折叠，保留头尾关键片段。"""
    head = preview_chars // 2
    tail = preview_chars - head
    omitted = len(text) - preview_chars
    return (
        f"{_SOFT_FOLD_PREFIX}{label}: {len(text)} chars, {omitted} omitted]\n"
        f"{text[:head]}\n...\n{text[-tail:]}"
    )


def _format_summary_message(summary: str) -> str:
    """将硬阈值摘要格式化为可注入模型上下文的统一消息文本。"""
    return f"{_HARD_SUMMARY_PREFIX}\n{summary}"


def _leading_system_end(messages: Sequence[Message]) -> int:
    """返回开头的连续 system 消息结束索引。"""
    idx = 0
    while idx < len(messages) and messages[idx].get("role") == "system":
        idx += 1
    return idx


def _find_safe_protected_start(
    messages: Sequence[Message],
    *,
    min_start: int,
    keep_recent: int,
) -> int:
    """计算受保护的近期消息起始索引，确保不切断 assistant(tool_calls) 与其 tool 观察结果。"""
    if len(messages) <= min_start:
        return len(messages)
    candidate = max(min_start, len(messages) - keep_recent)
    while candidate > min_start and messages[candidate].get("role") == "tool":
        candidate -= 1
    return candidate


def _prefix_signature(messages: Sequence[Message]) -> tuple[tuple[str, str], ...]:
    """生成消息前缀的轻量签名，用于检测外部账本是否被清空或改写。"""
    return tuple((str(m.get("role", "")), str(m.get("content") or "")[:64]) for m in messages)


class ThresholdCompactionTransform:
    """基于软/硬双阈值的两级上下文压缩变换器（实现 `ContextTransform` 协议）。

    - **软阈值阶段（`soft_threshold`）**：不调用额外模型，先对保护窗口之外的较早 `tool` 输出
      （以及可选的超大历史 `user` 消息）执行零成本头尾折叠，尽量保留精确前缀缓存。
    - **硬阈值阶段（`hard_threshold`）**：当折叠后仍超过硬阈值时，调用 `CompactionSummarizer`
      将保护窗口之前的对话段压缩为一条检查点摘要并缓存；后续轮次直接复用该检查点，
      直到新增长的尾部再次触发硬阈值，避免对只追加账本反复重摘要。
    """

    def __init__(
        self,
        config: ThresholdCompactionConfig | None = None,
        *,
        summarizer: CompactionSummarizer | None = None,
    ) -> None:
        self.config = config or ThresholdCompactionConfig()
        self._summarizer: CompactionSummarizer = (
            summarizer
            if summarizer is not None
            else ExtractiveSummarizer(max_chars=self.config.summary_max_chars)
        )
        self._stats = ThresholdCompactionStats()
        self._compacted_until: int = 0
        self._compacted_summary: str | None = None
        self._checkpoint_signature: tuple[tuple[str, str], ...] = ()
        self._last_emitted_est_tokens: int = 0

    @property
    def compaction_stats(self) -> ThresholdCompactionStats:
        """返回压缩器的统计快照引用。"""
        return self._stats

    def _effective_scale(self, stats: ContextStats) -> float:
        """结合最近一次真实 prompt_tokens 校准字符估算与真实 Tokenizer 间的倍率。"""
        if stats.last_prompt_tokens is None or self._last_emitted_est_tokens <= 0:
            return 1.0
        raw_scale = stats.last_prompt_tokens / self._last_emitted_est_tokens
        return max(0.5, min(3.0, raw_scale))

    def _ratio_for_view(self, messages: Sequence[Message], budget: int, scale: float) -> float:
        """计算当前编译视图在预算下的估算占用率。"""
        est = estimate_messages_tokens(messages)
        return (est * scale) / budget

    def __call__(self, messages: list[Message], stats: ContextStats, /) -> list[Message]:
        """按软阈值折叠、硬阈值检查点摘要的顺序加工模型输入视图。"""
        budget = (
            self.config.token_budget if self.config.token_budget is not None else stats.token_budget
        )
        sys_end = _leading_system_end(messages)

        # 校验既有硬阈值检查点是否仍与当前账本前缀一致
        if self._compacted_until > sys_end and (
            len(messages) < self._compacted_until
            or _prefix_signature(messages[: self._compacted_until]) != self._checkpoint_signature
        ):
            self._compacted_until = 0
            self._compacted_summary = None
            self._checkpoint_signature = ()

        if self._compacted_summary is not None and self._compacted_until > sys_end:
            working: list[Message] = [
                *[dict(m) for m in messages[:sys_end]],
                {"role": "user", "content": _format_summary_message(self._compacted_summary)},
                *[dict(m) for m in messages[self._compacted_until :]],
            ]
            orig_indices: list[int | None] = [
                *range(sys_end),
                None,
                *range(self._compacted_until, len(messages)),
            ]
            content_start = sys_end + 1
        else:
            working = [dict(m) for m in messages]
            orig_indices = list(range(len(messages)))
            content_start = sys_end

        if budget is None:
            est = estimate_messages_tokens(working)
            self._last_emitted_est_tokens = est
            self._stats.last_view_tokens = est
            return working

        scale = self._effective_scale(stats)
        est_before = estimate_messages_tokens(working)
        ratio = (est_before * scale) / budget

        # 1) 软阈值阶段：优先对保护窗口外的旧工具观察与超大旧用户输入执行轻量折叠
        if ratio >= self.config.soft_threshold and len(working) > content_start:
            protected_start = _find_safe_protected_start(
                working,
                min_start=content_start,
                keep_recent=self.config.keep_recent_messages,
            )
            folded_now = 0
            for idx in range(content_start, protected_start):
                msg = working[idx]
                if msg.get("role") != "tool":
                    continue
                text = str(msg.get("content") or "")
                if len(text) > self.config.soft_tool_preview_chars and not text.startswith(
                    _SOFT_FOLD_PREFIX
                ):
                    msg["content"] = _fold_content(
                        text, self.config.soft_tool_preview_chars, label="tool output"
                    )
                    folded_now += 1

            ratio = self._ratio_for_view(working, budget, scale)
            if (
                ratio >= self.config.soft_threshold
                and self.config.soft_fold_old_user_chars is not None
            ):
                for idx in range(content_start, protected_start):
                    msg = working[idx]
                    if msg.get("role") != "user":
                        continue
                    text = str(msg.get("content") or "")
                    if (
                        len(text) > self.config.soft_fold_old_user_chars
                        and not text.startswith(_SOFT_FOLD_PREFIX)
                        and not text.startswith(_HARD_SUMMARY_PREFIX)
                    ):
                        msg["content"] = _fold_content(
                            text, self.config.soft_fold_old_user_chars, label="user message"
                        )
                        folded_now += 1

            if folded_now > 0:
                est_after_soft = estimate_messages_tokens(working)
                self._stats.soft_triggers += 1
                self._stats.soft_folded_messages += folded_now
                self._stats.tokens_saved_estimate += max(0, est_before - est_after_soft)

        # 2) 硬阈值阶段：折叠后仍超硬阈值时，生成摘要检查点并缓存断点
        est_pre_hard = estimate_messages_tokens(working)
        ratio = (est_pre_hard * scale) / budget
        if ratio >= self.config.hard_threshold and len(working) > content_start:
            split_idx = _find_safe_protected_start(
                working,
                min_start=content_start,
                keep_recent=self.config.keep_recent_messages,
            )
            if split_idx <= content_start:
                split_idx = _find_safe_protected_start(
                    working,
                    min_start=content_start,
                    keep_recent=1,
                )

            if split_idx > content_start and split_idx < len(working):
                raw_split = orig_indices[split_idx]
                if raw_split is not None:
                    to_compact = working[content_start:split_idx]
                    new_summary = self._summarizer.summarize(self._compacted_summary, to_compact)
                    self._compacted_summary = new_summary
                    self._compacted_until = raw_split
                    self._checkpoint_signature = _prefix_signature(messages[:raw_split])

                    working = [
                        *working[:sys_end],
                        {"role": "user", "content": _format_summary_message(new_summary)},
                        *working[split_idx:],
                    ]
                    est_after_hard = estimate_messages_tokens(working)
                    self._stats.hard_triggers += 1
                    self._stats.summarizer_calls += 1
                    self._stats.hard_compacted_messages += len(to_compact)
                    self._stats.compacted_until_index = raw_split
                    self._stats.tokens_saved_estimate += max(0, est_pre_hard - est_after_hard)

        final_est = estimate_messages_tokens(working)
        self._last_emitted_est_tokens = final_est
        self._stats.last_view_tokens = final_est
        return working
