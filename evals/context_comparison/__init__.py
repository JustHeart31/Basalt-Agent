"""上下文管理对比评测基准套件（双阈值压缩 vs 论文 CLM Context-as-a-File）。"""

from evals.context_comparison.runner import (
    ComparisonReport,
    MethodName,
    RunOutcome,
    format_markdown_report,
    run_comparison_suite,
)
from evals.context_comparison.tasks import (
    BenchmarkTask,
    TaskName,
    build_benchmark_tasks,
)

__all__ = [
    "BenchmarkTask",
    "ComparisonReport",
    "MethodName",
    "RunOutcome",
    "TaskName",
    "build_benchmark_tasks",
    "format_markdown_report",
    "run_comparison_suite",
]
