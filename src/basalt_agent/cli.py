"""BasaltAgent 命令行入口。"""

import argparse
import os
from collections.abc import Sequence
from pathlib import Path

from basalt_agent.agent import BasaltAgent
from basalt_agent.hooks import (
    HookRegistry,
    OutputFormatPostToolHook,
    PermissionPreToolHook,
)
from basalt_agent.models.openai_compat import OpenAICompatModel
from basalt_agent.todo import TodoStopHook, TodoStore
from basalt_agent.tools import create_default_tool_handler


def load_dotenv(path: Path) -> None:
    """从 `.env` 文件读取简单 KEY=VALUE 配置，不覆盖进程中已有的环境变量。"""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def main(argv: Sequence[str] | None = None) -> int:
    """加载环境配置并启动配置好默认工具集与 Hook 的 BasaltAgent。"""
    parser = argparse.ArgumentParser(description="使用基础工具集运行 BasaltAgent。")
    parser.add_argument("prompt", nargs="?", help="单次运行的任务指令；留空则进入交互对话模式。")
    parser.add_argument("--max-steps", type=int, default=20, help="单次运行允许的最大模型轮数。")
    parser.add_argument(
        "--cwd",
        type=Path,
        default=None,
        help="工具执行与文件访问的工作区目录。",
    )
    args = parser.parse_args(argv)

    load_dotenv(Path(".env"))
    model = OpenAICompatModel.from_env()
    todo_store = TodoStore()
    hooks = HookRegistry(
        pre_tool=[PermissionPreToolHook()],
        post_tool=[OutputFormatPostToolHook()],
        stop=[TodoStopHook(todo_store)],
    )
    tool_handler = create_default_tool_handler(
        workspace=args.cwd,
        hooks=hooks,
        todo_store=todo_store,
    )
    agent = BasaltAgent(
        model=model,
        tool_handler=tool_handler,
        max_steps=args.max_steps,
    )

    if args.prompt:
        result = agent.run(args.prompt)
        print(result.content)
        return 0 if result.stop_reason == "completed" else 1

    print("BasaltAgent 交互模式（输入 exit/quit 或 Ctrl-D 退出）。")
    while True:
        try:
            user_input = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            break
        result = agent.run(user_input)
        print(f"basalt [{result.stop_reason}, steps={result.steps}]> {result.content}")
    return 0
