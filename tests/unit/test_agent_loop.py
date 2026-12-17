from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from basalt_agent import BasaltAgent, BashTool, ModelResponse, ToolCall, ToolSchema
from basalt_agent.types import Message


class FakeModel:
    """Deterministic scripted model recording exact messages and tools per turn."""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[list[Message], list[ToolSchema]]] = []

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        snapshot = [dict(msg) for msg in messages]
        self.calls.append((snapshot, list(tools)))
        if not self._responses:
            raise AssertionError("FakeModel ran out of scripted responses")
        return self._responses.pop(0)


def test_stops_immediately_when_no_tool_calls() -> None:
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
