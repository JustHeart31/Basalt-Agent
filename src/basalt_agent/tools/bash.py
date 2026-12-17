"""Minimal bash execution tool with timeout and output truncation guardrails."""

import os
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from basalt_agent.types import ToolSchema

_BASH_SCHEMA = ToolSchema(
    name="bash",
    description="Execute a shell command via bash and return its exit code, stdout, and stderr.",
    parameters={
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "The bash command to execute.",
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    },
)


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    head = max_chars // 2
    tail = max_chars - head
    return f"{text[:head]}\n... [truncated {omitted} chars] ...\n{text[-tail:]}"


def _format_output(exit_code: int, stdout: str, stderr: str, max_output_chars: int) -> str:
    parts = [f"exit_code: {exit_code}"]
    if stdout:
        parts.append(f"stdout:\n{_truncate(stdout.rstrip(), max_output_chars)}")
    if stderr:
        parts.append(f"stderr:\n{_truncate(stderr.rstrip(), max_output_chars)}")
    if not stdout and not stderr:
        parts.append("(no output)")
    return "\n".join(parts)


@dataclass(slots=True)
class BashTool:
    """Executes single bash commands in a fresh subprocess with timeout protection."""

    cwd: Path | None = None
    timeout_seconds: float = 30.0
    max_output_chars: int = 12_000
    _schema: ToolSchema = field(default=_BASH_SCHEMA, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_output_chars <= 0:
            raise ValueError("max_output_chars must be positive")

    @property
    def schema(self) -> ToolSchema:
        """Return the bash tool schema."""
        return self._schema

    def execute(self, arguments: dict[str, Any]) -> str:
        """Run `bash -c <command>` and format exit code and output for the model."""
        command = arguments.get("command")
        if not isinstance(command, str) or not command.strip():
            return "Error: 'command' must be a non-empty string."

        proc = subprocess.Popen(
            ["bash", "-c", command],
            cwd=str(self.cwd) if self.cwd is not None else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=self.timeout_seconds)
            return _format_output(proc.returncode, stdout, stderr, self.max_output_chars)
        except subprocess.TimeoutExpired:
            self._terminate_process_group(proc)
            stdout, stderr = proc.communicate()
            details = _format_output(-1, stdout, stderr, self.max_output_chars)
            return f"Error: command timed out after {self.timeout_seconds}s.\n{details}"

    @staticmethod
    def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            proc.kill()
