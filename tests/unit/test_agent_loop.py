"""BasaltAgent 主循环的离线单元测试。"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from basalt_agent import (
    BasaltAgent,
    BashTool,
    ModelResponse,
    ToolCall,
    ToolSchema,
    create_default_tool_handler,
)
from basalt_agent.types import Message


class FakeModel:
    """脚本化假模型：按预设序列返回响应，并记录每轮收到的 messages 与 tools 快照。"""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[list[Message], list[ToolSchema]]] = []

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        # 保存拷贝，避免后续追加消息影响历史快照断言
        snapshot = [dict(msg) for msg in messages]
        self.calls.append((snapshot, list(tools)))
        if not self._responses:
            raise AssertionError("FakeModel 预设响应已耗尽")
        return self._responses.pop(0)


def test_stops_immediately_when_no_tool_calls() -> None:
    """模型未返回工具调用时，应立即在 1 步后正常结束。"""
    model = FakeModel([ModelResponse(content="direct answer", tool_calls=())])
    agent = BasaltAgent(model=model, tools=[BashTool()])

    result = agent.run("hi")

    assert result.stop_reason == "completed"
    assert result.steps == 1
    assert result.content == "direct answer"
    assert [msg["role"] for msg in agent.messages] == ["system", "user", "assistant"]
    assert len(model.calls) == 1
    assert [t.name for t in model.calls[0][1]] == ["bash"]


def test_executes_bash_tool_until_model_stops_calling_tools(tmp_path: Path) -> None:
    """模型调用 bash 后应将观察结果写入 messages，直到不再调用工具为止。"""
    model = FakeModel(
        [
            ModelResponse(
                content=None,
                tool_calls=(
                    ToolCall(
                        id="call_1",
                        name="bash",
                        arguments={"command": "echo basalt_ready"},
                        raw_arguments='{"command": "echo basalt_ready"}',
                    ),
                ),
            ),
            ModelResponse(content="Command printed basalt_ready.", tool_calls=()),
        ]
    )
    agent = BasaltAgent(model=model, tools=[BashTool(cwd=tmp_path)])

    result = agent.run("run echo")

    assert result.stop_reason == "completed"
    assert result.steps == 2
    assert result.content == "Command printed basalt_ready."
    assert [msg["role"] for msg in agent.messages] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    tool_msg = agent.messages[3]
    assert tool_msg["tool_call_id"] == "call_1"
    assert "exit_code: 0" in tool_msg["content"]
    assert "basalt_ready" in tool_msg["content"]
    assert len(model.calls[1][0]) == 4


def test_preserves_global_messages_across_consecutive_runs() -> None:
    """连续调用 run() 时，应复用同一份全局 messages 保留多轮上下文。"""
    model = FakeModel(
        [
            ModelResponse(content="first reply"),
            ModelResponse(content="second reply"),
        ]
    )
    shared_messages: list[dict[str, Any]] = []
    agent = BasaltAgent(model=model, tools=[BashTool()], messages=shared_messages)

    first = agent.run("turn one")
    second = agent.run("turn two")

    assert first.content == "first reply"
    assert second.content == "second reply"
    assert len(shared_messages) == 4
    assert [msg["content"] for msg in model.calls[1][0]] == [
        "turn one",
        "first reply",
        "turn two",
    ]


def test_handles_multiple_tool_calls_in_one_turn() -> None:
    """单轮回复包含多个工具调用时，应按顺序执行并全部写入 tool 消息。"""
    model = FakeModel(
        [
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="c1",
                        name="bash",
                        arguments={"command": "echo one"},
                        raw_arguments='{"command": "echo one"}',
                    ),
                    ToolCall(
                        id="c2",
                        name="bash",
                        arguments={"command": "echo two"},
                        raw_arguments='{"command": "echo two"}',
                    ),
                )
            ),
            ModelResponse(content="both done"),
        ]
    )
    agent = BasaltAgent(model=model, tools=[BashTool()], system_prompt=None)

    result = agent.run("run two commands")

    assert result.steps == 2
    assert result.content == "both done"
    assert [msg["role"] for msg in agent.messages] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "assistant",
    ]
    assert "one" in agent.messages[2]["content"]
    assert "two" in agent.messages[3]["content"]


def test_recovers_from_unknown_tool_and_parse_error() -> None:
    """遇到未知工具或参数 JSON 解析错误时，应将错误作为观察反馈给模型。"""
    model = FakeModel(
        [
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="bad_json",
                        name="bash",
                        raw_arguments="{not valid",
                        parse_error="invalid JSON arguments: Expecting property name",
                    ),
                    ToolCall(
                        id="missing_tool",
                        name="read_file",
                        arguments={"path": "README.md"},
                        raw_arguments='{"path": "README.md"}',
                    ),
                )
            ),
            ModelResponse(content="recovered cleanly"),
        ]
    )
    agent = BasaltAgent(model=model, tools=[BashTool()], system_prompt=None)

    result = agent.run("try bad calls")

    assert result.stop_reason == "completed"
    assert result.content == "recovered cleanly"
    assert "invalid JSON arguments" in agent.messages[2]["content"]
    assert "unknown tool 'read_file'" in agent.messages[3]["content"]


def test_enforces_max_steps_guardrail_and_validates_config() -> None:
    """应拦截非法初始化参数，并在达到 max_steps 时安全停机。"""
    looping_call = ModelResponse(
        content="still working",
        tool_calls=(
            ToolCall(
                id="c1",
                name="bash",
                arguments={"command": "echo loop"},
                raw_arguments='{"command": "echo loop"}',
            ),
        ),
    )
    model = FakeModel([looping_call, looping_call])
    agent = BasaltAgent(model=model, tools=[BashTool()], max_steps=2, system_prompt=None)

    result = agent.run("loop forever")

    assert result.stop_reason == "max_steps"
    assert result.steps == 2
    assert result.content == "still working"

    with pytest.raises(ValueError, match="max_steps"):
        BasaltAgent(model=model, max_steps=0)

    with pytest.raises(ValueError, match="Duplicate tool name"):
        BasaltAgent(model=model, tools=[BashTool(), BashTool()])


def test_default_tool_handler_file_workflow_in_agent_loop(tmp_path: Path) -> None:
    """通过 create_default_tool_handler 在主循环中完成 write -> edit -> read 闭环。"""
    model = FakeModel(
        [
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="c_write",
                        name="write_file",
                        arguments={"path": "notes/todo.txt", "content": "alpha\nbeta\n"},
                        raw_arguments='{"path": "notes/todo.txt", "content": "alpha\\nbeta\\n"}',
                    ),
                )
            ),
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="c_edit",
                        name="edit_file",
                        arguments={
                            "path": "notes/todo.txt",
                            "old_text": "beta",
                            "new_text": "gamma",
                        },
                        raw_arguments='{"path": "notes/todo.txt", "old_text": "beta", "new_text": "gamma"}',
                    ),
                )
            ),
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="c_read",
                        name="read_file",
                        arguments={"path": "notes/todo.txt"},
                        raw_arguments='{"path": "notes/todo.txt"}',
                    ),
                )
            ),
            ModelResponse(content="updated file verified"),
        ]
    )
    handler = create_default_tool_handler(workspace=tmp_path)
    agent = BasaltAgent(model=model, tool_handler=handler, system_prompt=None)

    result = agent.run("create, edit, and verify todo.txt")

    assert result.stop_reason == "completed"
    assert result.steps == 4
    assert result.content == "updated file verified"
    assert [t.name for t in model.calls[0][1]] == ["bash", "read_file", "write_file", "edit_file"]
    assert "2: gamma" in agent.messages[-2]["content"]
    assert (tmp_path / "notes/todo.txt").read_text(encoding="utf-8") == "alpha\ngamma\n"
