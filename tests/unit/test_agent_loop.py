"""BasaltAgent 主循环的离线单元测试。"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from basalt_agent import (
    BasaltAgent,
    BashTool,
    HookRegistry,
    ModelResponse,
    OutputFormatPostToolHook,
    PermissionPreToolHook,
    StopContext,
    StopDecision,
    TodoStopHook,
    TodoStore,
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
    assert [t.name for t in model.calls[0][1]] == [
        "bash",
        "read_file",
        "write_file",
        "edit_file",
        "todo_write",
    ]
    assert "2: gamma" in agent.messages[-2]["content"]
    assert (tmp_path / "notes/todo.txt").read_text(encoding="utf-8") == "alpha\ngamma\n"


def test_hooks_enforce_permissions_normalize_output_and_control_stop(tmp_path: Path) -> None:
    """PreHook 权限拦截、PostHook 格式清洗与 StopHook 打回续跑应协同工作。"""
    stop_attempts = 0

    def require_verification(ctx: StopContext) -> StopDecision:
        nonlocal stop_attempts
        stop_attempts += 1
        if stop_attempts == 1:
            return StopDecision.continue_with("Please confirm the safe command output.")
        return StopDecision.stop()

    hooks = HookRegistry(
        pre_tool=[PermissionPreToolHook(denied_tools=frozenset({"write_file"}))],
        post_tool=[OutputFormatPostToolHook()],
        stop=[require_verification],
    )
    model = FakeModel(
        [
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="c_denied",
                        name="write_file",
                        arguments={"path": "a.txt", "content": "x"},
                        raw_arguments='{"path": "a.txt", "content": "x"}',
                    ),
                )
            ),
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="c_ansi",
                        name="bash",
                        arguments={"command": r"printf '\033[32mgreen\033[0m\r\n'"},
                        raw_arguments=r'{"command": "printf \'\033[32mgreen\033[0m\r\n\'"}',
                    ),
                )
            ),
            ModelResponse(content="initial summary"),
            ModelResponse(content="verified final answer"),
        ]
    )
    handler = create_default_tool_handler(workspace=tmp_path, hooks=hooks)
    agent = BasaltAgent(model=model, tool_handler=handler, system_prompt=None)

    result = agent.run("test hooks")

    assert result.stop_reason == "completed"
    assert result.steps == 4
    assert result.content == "verified final answer"
    assert not (tmp_path / "a.txt").exists()
    assert "Permission denied" in agent.messages[2]["content"]
    assert "\x1b" not in agent.messages[4]["content"]
    assert "\r\n" not in agent.messages[4]["content"]
    assert "green" in agent.messages[4]["content"]
    assert agent.messages[6] == {
        "role": "user",
        "content": "Please confirm the safe command output.",
    }
    assert stop_attempts == 2


def test_stop_hook_cannot_bypass_max_steps_guardrail() -> None:
    """StopHook 即使始终要求继续，也不能绕过 max_steps 硬性停机护栏。"""
    seen_stop_reasons: list[str] = []

    def always_continue(ctx: StopContext) -> StopDecision:
        seen_stop_reasons.append(ctx.stop_reason)
        return StopDecision.continue_with("keep going")

    hooks = HookRegistry(stop=[always_continue])
    model = FakeModel(
        [
            ModelResponse(content="step 1 done"),
            ModelResponse(content="step 2 done"),
        ]
    )
    agent = BasaltAgent(model=model, hooks=hooks, max_steps=2, system_prompt=None)

    result = agent.run("try stopping")

    assert result.stop_reason == "max_steps"
    assert result.steps == 2
    assert result.content == "step 2 done"
    assert seen_stop_reasons == ["completed", "completed", "max_steps"]


def test_todo_write_and_todo_stop_hook_enforce_task_completion(tmp_path: Path) -> None:
    """TodoWriteTool 与 TodoStopHook 联动应在存在未完成任务时打回模型，直到全部完成。"""
    store = TodoStore()
    hooks = HookRegistry(stop=[TodoStopHook(store)])
    handler = create_default_tool_handler(workspace=tmp_path, hooks=hooks, todo_store=store)

    model = FakeModel(
        [
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="t1",
                        name="todo_write",
                        arguments={
                            "todos": [
                                {"id": "1", "content": "create file", "status": "completed"},
                                {"id": "2", "content": "verify output", "status": "in_progress"},
                            ]
                        },
                        raw_arguments=(
                            '{"todos": [{"id": "1", "content": "create file", "status": "completed"}, '
                            '{"id": "2", "content": "verify output", "status": "in_progress"}]}'
                        ),
                    ),
                )
            ),
            # 尝试提前结束，应被 TodoStopHook 打回
            ModelResponse(content="I am done early."),
            # 根据反馈将所有任务标为 completed
            ModelResponse(
                tool_calls=(
                    ToolCall(
                        id="t2",
                        name="todo_write",
                        arguments={
                            "todos": [
                                {"id": "1", "content": "create file", "status": "completed"},
                                {"id": "2", "content": "verify output", "status": "completed"},
                            ]
                        },
                        raw_arguments=(
                            '{"todos": [{"id": "1", "content": "create file", "status": "completed"}, '
                            '{"id": "2", "content": "verify output", "status": "completed"}]}'
                        ),
                    ),
                )
            ),
            ModelResponse(content="All tasks completed."),
        ]
    )
    agent = BasaltAgent(model=model, tool_handler=handler, system_prompt=None)

    result = agent.run("finish two tasks")

    assert result.stop_reason == "completed"
    assert result.steps == 4
    assert result.content == "All tasks completed."
    assert store.is_all_completed()
    assert "Todos (1/2 completed):" in agent.messages[2]["content"]
    assert "unfinished todo items" in agent.messages[4]["content"]
    assert "2: verify output" in agent.messages[4]["content"]
    assert "Todos (2/2 completed):" in agent.messages[6]["content"]
