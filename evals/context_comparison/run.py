"""命令行入口：运行双阈值压缩与 CLM Context-as-a-File 对比评测。"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from evals.context_comparison.runner import (
    EvalMode,
    format_markdown_report,
    run_comparison_suite,
)


def main(argv: Sequence[str] | None = None) -> int:
    """解析参数并输出 Markdown 格式的对比评测报告。"""
    parser = argparse.ArgumentParser(
        description="对比 Soft/Hard 双阈值压缩与论文 CLM (Context as a File) 效果。"
    )
    parser.add_argument(
        "--mode",
        choices=("offline", "live"),
        default="offline",
        help="offline 使用确定性策略桩离线复现；live 调用当前配置的大模型执行。",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=3200,
        help="上下文 Token 预算上限（默认 3200，用于制造高上下文压力对比）。",
    )
    parser.add_argument(
        "--tasks",
        default="all",
        help="逗号分隔的任务名（needle_retention,kv_store,tool_investigation）或 all。",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="可选：将 Markdown 对比报告写入指定路径。",
    )
    args = parser.parse_args(argv)
    mode: EvalMode = "live" if args.mode == "live" else "offline"

    report = run_comparison_suite(
        mode=mode,
        token_budget=args.budget,
        selected_tasks=args.tasks,
    )
    markdown = format_markdown_report(report)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown, encoding="utf-8")
    sys.stdout.write(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
