"""Minimal command-line entry point for BasaltAgent."""

import argparse
import os
from collections.abc import Sequence
from pathlib import Path

from basalt_agent.agent import BasaltAgent
from basalt_agent.models.openai_compat import OpenAICompatModel
from basalt_agent.tools.bash import BashTool


def load_dotenv(path: Path) -> None:
    """Load simple KEY=VALUE lines from `.env` without overriding existing env vars."""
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
    """Run BasaltAgent with BashTool from the command line."""
    parser = argparse.ArgumentParser(description="Run BasaltAgent with the bash tool.")
    parser.add_argument(
        "prompt", nargs="?", help="Single prompt to run; omit for interactive mode."
    )
    parser.add_argument("--max-steps", type=int, default=20, help="Maximum LLM turns per run.")
    parser.add_argument("--cwd", type=Path, default=None, help="Working directory for bash tool.")
    args = parser.parse_args(argv)

    load_dotenv(Path(".env"))
    model = OpenAICompatModel.from_env()
    agent = BasaltAgent(
        model=model,
        tools=[BashTool(cwd=args.cwd)],
        max_steps=args.max_steps,
    )

    if args.prompt:
        result = agent.run(args.prompt)
        print(result.content)
        return 0 if result.stop_reason == "completed" else 1

    print("BasaltAgent interactive mode (type 'exit' or Ctrl-D to quit).")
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
