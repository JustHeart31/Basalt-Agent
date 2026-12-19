"""论文 CLM（Context as a File）上下文管理器的离线单元测试。"""

from collections.abc import Sequence
from pathlib import Path

from basalt_harness import (
    BasaltAgent,
    BashTool,
    CLMConfig,
    CLMContextManager,
    EditFileTool,
    ModelResponse,
    ToolCall,
    ToolSchema,
    parse_context_file_to_messages,
    sanitize_openai_messages,
    serialize_messages_to_context_file,
)
from basalt_harness.types import Message


class _RecordingScriptedModel:
    """记录每轮实际接收到的 messages，并按顺序输出预设回复。"""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[list[Message]] = []

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        del tools
        self.calls.append([dict(m) for m in messages])
        return self._responses.pop(0)


def test_serialize_and_parse_roundtrip_with_tool_calls_and_custom_role() -> None:
    """序列化与解析应对标准角色、tool_calls 及模型自创角色（如 notes）保持无损往返。"""
    original: list[Message] = [
        {"role": "system", "content": "sys prompt"},
        {"role": "user", "content": "line 1\nline 2"},
        {
            "role": "assistant",
            "content": "running tool",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "bash", "arguments": '{"command":"ls"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "exit_code: 0\nstdout:\na.txt"},
        {"role": "notes", "content": "KEY_FACT = 42"},
    ]

    text = serialize_messages_to_context_file(original)
    parsed = parse_context_file_to_messages(text)
    assert parsed == original

    # 校验无 [[CTX_TURN]] 标记时的纯文本兜底解析
    raw_fallback = parse_context_file_to_messages("just a plain summary note")
    assert raw_fallback == [{"role": "user", "content": "just a plain summary note"}]


def test_sanitize_openai_messages_repairs_broken_edits() -> None:
    """模型删改文件破坏 tool_calls 配对或新增自定义角色后，应清洗为合法 OpenAI 消息序列。"""
    broken: list[Message] = [
        {"role": "system", "content": "sys"},
        {"role": "notes", "content": "my internal scratchpad"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "bash", "arguments": "{}"}},
            ],
        },
        # 仅保留 c2 的回复，c1 被模型删掉了
        {"role": "tool", "tool_call_id": "c2", "content": "ok c2"},
        # 孤立的 tool 消息（前面的 assistant 已被删）
        {"role": "user", "content": "next"},
        {"role": "tool", "tool_call_id": "c_orphan", "content": "orphan payload"},
    ]

    clean = sanitize_openai_messages(broken)
    assert clean[0] == {"role": "system", "content": "sys"}
    assert clean[1] == {"role": "user", "content": "[role=notes]\nmy internal scratchpad"}
    assert clean[2]["role"] == "assistant"
    assert [tc["id"] for tc in clean[2]["tool_calls"]] == ["c2"]
    assert clean[3] == {"role": "tool", "tool_call_id": "c2", "content": "ok c2"}
    assert clean[4] == {"role": "user", "content": "next"}
    assert clean[5] == {"role": "user", "content": "[tool_result c_orphan]\norphan payload"}


def test_clm_end_to_end_live_file_edit_syncs_and_preserves_raw_ledger(tmp_path: Path) -> None:
    """Agent 通过 bash 修改上下文文件后，下一轮模型应立即看到编辑后视图，同时原始账本保持完整。"""
    ctx_file = tmp_path / ".live_ctx" / "LIVE_CTX_MAIN.txt"
    clm = CLMContextManager(
        CLMConfig(
            context_file=ctx_file,
            inject_context_gauge=True,
            reminder_margin_tokens=200,
            extra_skill_instruction="Keep needle=ALPHA99 and delete NOISY_FILLER.",
        ),
        system_prompt="You are a test agent.",
        token_budget=600,
    )
    assert ctx_file.is_file()
    initial_text = ctx_file.read_text(encoding="utf-8")
    assert "Keep needle=ALPHA99" in initial_text

    # 预先塞入一条带噪音的长消息
    clm.add_user("KEEP: needle=ALPHA99\n" + ("NOISY_FILLER " * 120))

    # 模型第 1 步调用 bash 用 Python 改写 LIVE_CTX_MAIN.txt：删除 NOISY_FILLER 并写入 role=notes
    py_edit = (
        f'python3 -c \'from pathlib import Path; p = Path("{ctx_file}"); '
        "txt = p.read_text(); "
        'txt = txt.replace("NOISY_FILLER " * 120, "[filler removed]\\n"); '
        'txt += "\\n[[CTX_TURN 99 role=notes]]\\nSAVED: needle=ALPHA99\\n"; '
        "p.write_text(txt)'"
    )
    model = _RecordingScriptedModel(
        [
            ModelResponse(
                content="compacting context file",
                tool_calls=(
                    ToolCall(
                        id="call_edit",
                        name="bash",
                        arguments={"command": py_edit},
                        raw_arguments=f'{{"command": "{py_edit}"}}',
                    ),
                ),
            ),
            ModelResponse(content="ANSWER: ALPHA99", tool_calls=()),
        ]
    )

    agent = BasaltAgent(
        model=model,
        tools=[BashTool(cwd=tmp_path), EditFileTool(workspace=tmp_path)],
        context_manager=clm,
    )
    result = agent.run("Report the needle.")

    assert result.stop_reason == "completed"
    assert result.content == "ANSWER: ALPHA99"
    assert clm.clm_stats.file_edits >= 1
    assert clm.clm_stats.total_tokens_removed > 0

    # 第 2 轮发给模型的消息中不应再包含 120 次 NOISY_FILLER，且包含自创 notes 与上下文读数
    second_call_messages = model.calls[1]
    joined_second_prompt = "\n".join(str(m.get("content") or "") for m in second_call_messages)
    assert "NOISY_FILLER NOISY_FILLER" not in joined_second_prompt
    assert "[role=notes]\nSAVED: needle=ALPHA99" in joined_second_prompt
    assert "[context: ~" in joined_second_prompt

    # 原始只追加账本（agent.messages）必须完整保留 NOISY_FILLER
    joined_raw_ledger = "\n".join(str(m.get("content") or "") for m in agent.messages)
    assert "NOISY_FILLER " * 120 in joined_raw_ledger
