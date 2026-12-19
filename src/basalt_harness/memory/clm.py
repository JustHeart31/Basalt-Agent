"""论文 Context Language Models (CLM) 的 Context-as-a-File 上下文管理实现。"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from basalt_harness.context import (
    ContextManager,
    ContextStats,
    ContextTransform,
    _message_char_count,
)
from basalt_harness.types import Message, ModelResponse

_TURN_HEADER_RE = re.compile(r"^\[\[CTX_TURN\s+\S+(?:\s+(.*?))?\]\]\s*$")
_ATTR_RE = re.compile(r"([a-zA-Z_][a-zA-Z0-9_]*)=([^\s\]]+)")
_TOOL_CALLS_START = "[[TOOL_CALLS_JSON]]"
_TOOL_CALLS_END = "[[/TOOL_CALLS_JSON]]"
_STANDARD_ROLES = frozenset({"system", "user", "assistant", "tool"})


@dataclass(frozen=True, slots=True)
class CLMConfig:
    """CLM（Context as a File）镜像同步与引导配置。"""

    context_file: Path
    offload_dir: Path | None = None
    protect_system_prompt: bool = True
    inject_context_gauge: bool = True
    reminder_margin_tokens: int = 512
    extra_skill_instruction: str | None = None

    def __post_init__(self) -> None:
        if self.reminder_margin_tokens < 0:
            raise ValueError("reminder_margin_tokens must be non-negative")

    @property
    def resolved_offload_dir(self) -> Path:
        """返回用于外存卸载的大块文本目录路径。"""
        return (
            self.offload_dir
            if self.offload_dir is not None
            else self.context_file.parent / "offload"
        )


@dataclass
class CLMStats:
    """CLM 文件编辑与上下文裁剪观测指标。"""

    sync_checks: int = 0
    file_edits: int = 0
    total_tokens_removed: int = 0
    last_edit_tokens_before: int = 0
    last_edit_tokens_after: int = 0
    edit_history: list[tuple[int, int]] = field(default_factory=list)


def serialize_messages_to_context_file(messages: Sequence[Message]) -> str:
    """将对话消息列表序列化为可供模型用 bash/文件工具自由编辑的 `[[CTX_TURN ...]]` 文本格式。"""
    blocks: list[str] = []
    for idx, msg in enumerate(messages):
        role = str(msg.get("role") or "user")
        attrs = [f"role={role}"]
        tool_call_id = msg.get("tool_call_id")
        if tool_call_id:
            attrs.append(f"tool_call_id={tool_call_id}")
        header = f"[[CTX_TURN {idx} {' '.join(attrs)}]]"

        lines = [header]
        content = msg.get("content")
        if content is not None and str(content) != "":
            lines.append(str(content))

        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            lines.append(_TOOL_CALLS_START)
            lines.append(json.dumps(tool_calls, ensure_ascii=False))
            lines.append(_TOOL_CALLS_END)

        blocks.append("\n".join(lines))

    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


def _parse_block_body(role: str, attrs: dict[str, str], body_lines: list[str]) -> Message:
    """解析单个 `[[CTX_TURN ...]]` 块的正文与可选 `[[TOOL_CALLS_JSON]]` 负载。"""
    # 剥离末尾多余空行，保留正文内部结构
    trimmed = list(body_lines)
    while trimmed and trimmed[-1] == "":
        trimmed.pop()
    while trimmed and trimmed[0] == "":
        trimmed.pop(0)

    tool_calls: list[dict[str, Any]] | None = None
    content_lines = trimmed

    if _TOOL_CALLS_START in trimmed:
        start_idx = trimmed.index(_TOOL_CALLS_START)
        end_idx = (
            trimmed.index(_TOOL_CALLS_END, start_idx + 1)
            if _TOOL_CALLS_END in trimmed[start_idx + 1 :]
            else len(trimmed)
        )
        json_text = "\n".join(trimmed[start_idx + 1 : end_idx]).strip()
        if json_text:
            try:
                loaded = json.loads(json_text)
                if isinstance(loaded, list):
                    tool_calls = [item for item in loaded if isinstance(item, dict)]
            except json.JSONDecodeError:
                tool_calls = None
        content_lines = trimmed[:start_idx]
        while content_lines and content_lines[-1] == "":
            content_lines.pop()

    text = "\n".join(content_lines)
    msg: Message = {"role": role}
    if role == "tool" and "tool_call_id" in attrs:
        msg["tool_call_id"] = attrs["tool_call_id"]

    if tool_calls:
        msg["content"] = text if text != "" else None
        msg["tool_calls"] = tool_calls
    else:
        msg["content"] = text
    return msg


def parse_context_file_to_messages(raw_text: str) -> list[Message]:
    """容错解析被模型修改后的上下文文件，还原为消息列表。

    若模型移除了所有 `[[CTX_TURN ...]]` 标记而直接写入纯文本笔记，则自动包装为单条 `user` 消息。
    """
    if not raw_text.strip():
        return []

    parsed: list[Message] = []
    current_attrs: dict[str, str] | None = None
    current_lines: list[str] = []

    for line in raw_text.splitlines():
        match = _TURN_HEADER_RE.match(line)
        if match:
            if current_attrs is not None:
                role = current_attrs.get("role", "user")
                parsed.append(_parse_block_body(role, current_attrs, current_lines))
            attr_str = match.group(1) or ""
            current_attrs = dict(_ATTR_RE.findall(attr_str))
            current_lines = []
        elif current_attrs is not None:
            current_lines.append(line)

    if current_attrs is not None:
        role = current_attrs.get("role", "user")
        parsed.append(_parse_block_body(role, current_attrs, current_lines))
        return parsed

    # 模型直接覆写为无头标记的纯文本摘要时，整体保留为工作笔记消息
    return [{"role": "user", "content": raw_text.strip()}]


def sanitize_openai_messages(messages: Sequence[Message]) -> list[Message]:
    """修复任意上下文编辑后可能出现的非法 OpenAI 消息序列，确保接口调用恒合法。

    处理规则：
    1. 模型自创角色（如 `role=notes`）转为 `user` 消息并保留 `[role=...]` 标注。
    2. `assistant(tool_calls)` 仅保留在紧随其后的连续 `tool` 消息中存在对应回复的调用。
    3. 孤立或失配的 `tool` 消息转为 `user` 观察笔记，避免触发接口 400 校验错误。
    """
    normalized: list[Message] = []
    for raw in messages:
        msg = dict(raw)
        role = str(msg.get("role") or "user")
        if role not in _STANDARD_ROLES:
            body = str(msg.get("content") or "")
            msg = {"role": "user", "content": f"[role={role}]\n{body}".strip()}
        normalized.append(msg)

    sanitized: list[Message] = []
    i = 0
    total = len(normalized)
    while i < total:
        msg = dict(normalized[i])
        role = str(msg.get("role") or "user")

        if role == "assistant" and isinstance(msg.get("tool_calls"), list) and msg["tool_calls"]:
            j = i + 1
            following_tools: list[Message] = []
            while j < total and normalized[j].get("role") == "tool":
                following_tools.append(dict(normalized[j]))
                j += 1

            responded_ids = {
                str(t.get("tool_call_id") or "") for t in following_tools if t.get("tool_call_id")
            }
            kept_calls = [
                tc
                for tc in msg["tool_calls"]
                if isinstance(tc, dict) and str(tc.get("id") or "") in responded_ids
            ]

            if kept_calls:
                msg["tool_calls"] = kept_calls
                sanitized.append(msg)
                valid_ids = {str(tc["id"]) for tc in kept_calls}
                seen_ids: set[str] = set()
                for tool_msg in following_tools:
                    tc_id = str(tool_msg.get("tool_call_id") or "")
                    if tc_id in valid_ids and tc_id not in seen_ids:
                        seen_ids.add(tc_id)
                        if tool_msg.get("content") is None:
                            tool_msg["content"] = ""
                        sanitized.append(tool_msg)
                    else:
                        sanitized.append(
                            {
                                "role": "user",
                                "content": (
                                    f"[tool_result {tc_id or 'unknown'}]\n"
                                    f"{tool_msg.get('content') or ''}"
                                ).strip(),
                            }
                        )
            else:
                msg.pop("tool_calls", None)
                if msg.get("content") is None or str(msg.get("content")) == "":
                    msg["content"] = "(assistant turn retained after context edit)"
                sanitized.append(msg)
                for tool_msg in following_tools:
                    tc_id = str(tool_msg.get("tool_call_id") or "unknown")
                    sanitized.append(
                        {
                            "role": "user",
                            "content": (
                                f"[tool_result {tc_id}]\n{tool_msg.get('content') or ''}"
                            ).strip(),
                        }
                    )
            i = j
            continue

        if role == "tool":
            tc_id = str(msg.get("tool_call_id") or "unknown")
            sanitized.append(
                {
                    "role": "user",
                    "content": f"[tool_result {tc_id}]\n{msg.get('content') or ''}".strip(),
                }
            )
            i += 1
            continue

        if role == "assistant":
            msg.pop("tool_calls", None)
        if msg.get("content") is None:
            msg["content"] = ""
        sanitized.append(msg)
        i += 1

    return sanitized


def _build_clm_system_instruction(config: CLMConfig, token_budget: int | None) -> str:
    """生成 CLM Context-as-a-File 的系统引导提示词（对应论文 Section 4.1 & 4.2）。"""
    budget_line = (
        f"- Token budget: {token_budget} tokens. Keep your live context well below this limit.\n"
        if token_budget is not None
        else ""
    )
    parts = [
        "## Live Context as a File (CLM)",
        f"Your live conversation context is mirrored to `{config.context_file}`.",
        "Every turn, edits you make to this file (via `bash`, `edit_file`, or `write_file`) are "
        "automatically synchronized back into your live context for the next model call.",
        "- Format: blocks starting with `[[CTX_TURN <idx> role=<role> ...]]`.",
        "- You may delete obsolete filler turns, replace verbose blocks with compact summaries or "
        f"notes (e.g. `role=notes`), or offload large raw payloads into `{config.resolved_offload_dir}/` "
        "using `bash` / Python and keep only concise pointers in the context file.",
        budget_line.rstrip(),
        "- Keep turn 0 (`role=system`) intact, and preserve exact facts/IDs/paths you still need.",
    ]
    instruction = "\n".join(line for line in parts if line)
    if config.extra_skill_instruction:
        instruction = f"{instruction}\n\n{config.extra_skill_instruction.strip()}"
    return instruction


def _sha256_text(text: str) -> str:
    """计算文本的 SHA-256 十六进制摘要，用于检测文件是否被模型修改。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _estimate_messages_tokens(messages: Sequence[Message]) -> int:
    """统计消息列表的估算 Token 数。"""
    total_chars = sum(_message_char_count(msg) for msg in messages)
    return 0 if total_chars == 0 else max(1, total_chars // 4)


class CLMContextManager(ContextManager):
    """实现论文 Context Language Models (CLM) 的双向同步上下文管理器。

    - `self._messages`（继承自 `ContextManager`）保持完整只追加原始账本，用于评测审计与复盘。
    - `self._live_messages` 镜像到 `config.context_file`；每次工具调用完成后及每次构建模型输入前，
      均会检查磁盘文件是否发生变更并立即同步回 `_live_messages`。
    """

    def __init__(
        self,
        config: CLMConfig,
        *,
        system_prompt: str | None = None,
        messages: list[Message] | None = None,
        transforms: Sequence[ContextTransform] = (),
        token_budget: int | None = None,
    ) -> None:
        self.config = config
        clm_guide = _build_clm_system_instruction(config, token_budget)

        if messages is None:
            combined_sys = f"{system_prompt}\n\n{clm_guide}" if system_prompt else clm_guide
            super().__init__(
                system_prompt=combined_sys,
                messages=None,
                transforms=transforms,
                token_budget=token_budget,
            )
            self._live_messages: list[Message] = [dict(m) for m in self._messages]
        else:
            super().__init__(
                system_prompt=None,
                messages=messages,
                transforms=transforms,
                token_budget=token_budget,
            )
            self._live_messages = [dict(m) for m in self._messages]
            if self._live_messages and self._live_messages[0].get("role") == "system":
                existing = str(self._live_messages[0].get("content") or "")
                if str(config.context_file) not in existing:
                    self._live_messages[0]["content"] = (
                        f"{existing}\n\n{clm_guide}" if existing else clm_guide
                    )
            else:
                self._live_messages.insert(0, {"role": "system", "content": clm_guide})

        self._protected_system_message: Message | None = (
            dict(self._live_messages[0])
            if (
                config.protect_system_prompt
                and self._live_messages
                and self._live_messages[0].get("role") == "system"
            )
            else None
        )
        self._clm_stats = CLMStats()
        self._last_written_hash = ""
        config.context_file.parent.mkdir(parents=True, exist_ok=True)
        config.resolved_offload_dir.mkdir(parents=True, exist_ok=True)
        self._write_live_file()

    @property
    def live_messages(self) -> list[Message]:
        """返回当前活跃上下文消息列表的拷贝。"""
        return [dict(m) for m in self._live_messages]

    @property
    def clm_stats(self) -> CLMStats:
        """返回 CLM 文件编辑与同步统计。"""
        return self._clm_stats

    def live_stats(self) -> ContextStats:
        """返回当前活跃上下文（而非完整账本）的规模快照。"""
        total_chars = sum(_message_char_count(msg) for msg in self._live_messages)
        estimated = 0 if total_chars == 0 else max(1, total_chars // 4)
        return ContextStats(
            message_count=len(self._live_messages),
            total_chars=total_chars,
            estimated_tokens=estimated,
            last_prompt_tokens=self._last_prompt_tokens,
            token_budget=self._token_budget,
        )

    def _write_live_file(self) -> None:
        """将 `_live_messages` 序列化写入磁盘并记录内容哈希。"""
        serialized = serialize_messages_to_context_file(self._live_messages)
        self.config.context_file.parent.mkdir(parents=True, exist_ok=True)
        self.config.context_file.write_text(serialized, encoding="utf-8")
        self._last_written_hash = _sha256_text(serialized)

    def sync_from_file(self) -> bool:
        """检查磁盘上下文文件是否被修改；若有修改则解析同步到 `_live_messages`。"""
        self._clm_stats.sync_checks += 1
        if not self.config.context_file.is_file():
            self._write_live_file()
            return False

        raw_text = self.config.context_file.read_text(encoding="utf-8", errors="replace")
        current_hash = _sha256_text(raw_text)
        if current_hash == self._last_written_hash:
            return False

        parsed = parse_context_file_to_messages(raw_text)
        if self.config.protect_system_prompt and self._protected_system_message is not None:
            if not parsed or parsed[0].get("role") != "system":
                parsed.insert(0, dict(self._protected_system_message))
            elif not str(parsed[0].get("content") or "").strip():
                parsed[0] = dict(self._protected_system_message)

        tokens_before = _estimate_messages_tokens(self._live_messages)
        tokens_after = _estimate_messages_tokens(parsed)
        self._live_messages = parsed
        self._clm_stats.file_edits += 1
        self._clm_stats.last_edit_tokens_before = tokens_before
        self._clm_stats.last_edit_tokens_after = tokens_after
        self._clm_stats.total_tokens_removed += max(0, tokens_before - tokens_after)
        self._clm_stats.edit_history.append((tokens_before, tokens_after))
        self._write_live_file()
        return True

    def add_message(self, message: Message) -> None:
        """追加消息到完整账本与活跃上下文，并立即刷新镜像文件。"""
        super().add_message(message)
        self._live_messages.append(dict(message))
        self._write_live_file()

    def add_user(self, content: str) -> None:
        """追加 user 消息到完整账本与活跃上下文，并刷新镜像文件。"""
        super().add_user(content)
        self._live_messages.append({"role": "user", "content": content})
        self._write_live_file()

    def add_assistant(self, response: ModelResponse) -> None:
        """追加 assistant 响应到完整账本与活跃上下文，并刷新镜像文件。"""
        super().add_assistant(response)
        self._live_messages.append(response.to_assistant_message())
        self._write_live_file()

    def _has_open_tool_call(self, tool_call_id: str) -> bool:
        """检查当前活跃上下文末尾对应的 assistant 回合是否仍声明了 `tool_call_id`。"""
        idx = len(self._live_messages) - 1
        while idx >= 0 and self._live_messages[idx].get("role") == "tool":
            idx -= 1
        if idx < 0 or self._live_messages[idx].get("role") != "assistant":
            return False
        calls = self._live_messages[idx].get("tool_calls")
        if not isinstance(calls, list):
            return False
        return any(isinstance(tc, dict) and tc.get("id") == tool_call_id for tc in calls)

    def _format_tool_content_with_gauge(self, content: str) -> str:
        """按需向工具输出末尾附加上下文占用读数与接近预算提醒（对应论文 Appendix E & G）。"""
        if not self.config.inject_context_gauge:
            return content
        projected = _estimate_messages_tokens(self._live_messages) + (
            0 if not content else max(1, len(content) // 4)
        )
        budget = self._token_budget
        if budget is not None:
            pct = round((projected / budget) * 100)
            lines = [f"[context: ~{projected}/{budget} tokens ({pct}%)]"]
            if projected >= max(0, budget - self.config.reminder_margin_tokens):
                lines.append(
                    f"[CONTEXT WARNING: approaching {budget} token budget; edit "
                    f"`{self.config.context_file}` to compact or offload obsolete turns now.]"
                )
        else:
            lines = [f"[context: ~{projected} tokens]"]
        return f"{content}\n\n" + "\n".join(lines)

    def add_tool(self, tool_call_id: str, content: str) -> None:
        """追加 tool 观察结果：先从磁盘同步模型刚刚对上下文文件的修改，再写入新结果。"""
        super().add_tool(tool_call_id, content)
        self.sync_from_file()
        live_content = self._format_tool_content_with_gauge(content)
        if self._has_open_tool_call(tool_call_id):
            self._live_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": live_content,
                }
            )
        else:
            # 模型在本轮工具执行中删除了对应 assistant 调用块时，转为合法 user 观察消息
            self._live_messages.append(
                {
                    "role": "user",
                    "content": f"[tool_result {tool_call_id}]\n{live_content}",
                }
            )
        self._write_live_file()

    def build_messages(self) -> list[Message]:
        """同步磁盘文件修改，经序列合法化校验与额外 Transform 管线后返回模型输入视图。"""
        self.sync_from_file()
        working = sanitize_openai_messages(self._live_messages)
        if not self._transforms:
            return working
        snapshot = self.live_stats()
        for transform in self._transforms:
            working = transform(working, snapshot)
        return working
