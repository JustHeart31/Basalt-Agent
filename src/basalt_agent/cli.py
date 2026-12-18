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
from basalt_agent.skills import SkillLoader, resolve_skill_slash_command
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
    """加载环境配置并启动配置好默认工具集、Hook 与可选技能索引的 BasaltAgent。"""
    parser = argparse.ArgumentParser(description="使用基础工具集运行 BasaltAgent。")
    parser.add_argument("prompt", nargs="?", help="单次运行的任务指令；留空则进入交互对话模式。")
    parser.add_argument("--max-steps", type=int, default=20, help="单次运行允许的最大模型轮数。")
    parser.add_argument(
        "--cwd",
        type=Path,
        default=None,
        help="工具执行与文件访问的工作区目录。",
    )
    parser.add_argument(
        "--skills-dir",
        action="append",
        type=Path,
        default=None,
        help="技能目录（可重复指定）；未指定时自动探测工作区下的 skills/ 目录。",
    )
    args = parser.parse_args(argv)

    load_dotenv(Path(".env"))
    model = OpenAICompatModel.from_env()
    todo_store = TodoStore()

    skill_dirs = (
        args.skills_dir if args.skills_dir is not None else [(args.cwd or Path.cwd()) / "skills"]
    )
    candidate_loader = SkillLoader(directories=skill_dirs)
    active_skill_loader = (
        candidate_loader
        if (args.skills_dir is not None or candidate_loader.list_skills())
        else None
    )

    hooks = HookRegistry(
        pre_tool=[PermissionPreToolHook()],
        post_tool=[OutputFormatPostToolHook()],
        stop=[TodoStopHook(todo_store)],
    )
    tool_handler = create_default_tool_handler(
        workspace=args.cwd,
        hooks=hooks,
        todo_store=todo_store,
        skill_loader=active_skill_loader,
    )
    agent = BasaltAgent(
        model=model,
        tool_handler=tool_handler,
        skill_loader=active_skill_loader,
        max_steps=args.max_steps,
    )

    if args.prompt:
        resolution = resolve_skill_slash_command(args.prompt, active_skill_loader)
        if resolution.action == "local_reply":
            print(resolution.text)
            return 1 if resolution.is_error else 0
        result = agent.run(resolution.text)
        print(result.content)
        return 0 if result.stop_reason == "completed" else 1

    print("BasaltAgent 交互模式（输入 /skills 查看技能，exit/quit 或 Ctrl-D 退出）。")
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
        resolution = resolve_skill_slash_command(user_input, active_skill_loader)
        if resolution.action == "local_reply":
            print(resolution.text)
            continue
        if resolution.action == "run_prompt" and resolution.skill_id is not None:
            print(f"[skill:{resolution.skill_id}]")
        result = agent.run(resolution.text)
        print(f"basalt [{result.stop_reason}, steps={result.steps}]> {result.content}")
    return 0
