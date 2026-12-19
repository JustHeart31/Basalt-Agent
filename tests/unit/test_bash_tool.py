"""BashTool 执行与护栏边界的离线单元测试。"""

from pathlib import Path

import pytest

from basalt_harness import BashTool


def test_runs_command_and_captures_stdout(tmp_path: Path) -> None:
    """正常命令应返回退出码 0、工作目录与标准输出。"""
    tool = BashTool(cwd=tmp_path)
    out = tool.execute({"command": "pwd && echo hello"})

    assert "exit_code: 0" in out
    assert str(tmp_path) in out
    assert "hello" in out


def test_captures_nonzero_exit_code_and_stderr() -> None:
    """失败命令应保留真实退出码与 stderr 内容。"""
    tool = BashTool()
    out = tool.execute({"command": "echo oops >&2; exit 3"})

    assert "exit_code: 3" in out
    assert "stderr:\noops" in out


def test_enforces_timeout() -> None:
    """超时命令应被终止并返回明确的超时提示。"""
    tool = BashTool(timeout_seconds=0.1)
    out = tool.execute({"command": "sleep 2"})

    assert "timed out after 0.1s" in out


def test_truncates_long_output() -> None:
    """超过输出上限时应按配置截断并注明省略字符数。"""
    tool = BashTool(max_output_chars=50)
    out = tool.execute({"command": "python3 -c 'print(chr(120) * 200)'"})

    assert "truncated 150 chars" in out


def test_rejects_invalid_arguments_and_config() -> None:
    """非法参数应返回错误文本，非法构造参数应抛出 ValueError。"""
    tool = BashTool()
    assert "Error:" in tool.execute({})
    assert "Error:" in tool.execute({"command": "   "})

    with pytest.raises(ValueError, match="timeout_seconds"):
        BashTool(timeout_seconds=0)
    with pytest.raises(ValueError, match="max_output_chars"):
        BashTool(max_output_chars=0)
