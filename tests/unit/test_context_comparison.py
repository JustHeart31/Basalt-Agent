"""上下文管理对比评测套件的离线端到端冒烟测试。"""

from evals.context_comparison import (
    format_markdown_report,
    run_comparison_suite,
)


def test_offline_comparison_suite_runs_all_tasks_and_methods() -> None:
    """离线对比套件应跑通 3 类任务 × 3 种策略，并生成有效指标与对比表格。"""
    report = run_comparison_suite(mode="offline", token_budget=2600, selected_tasks="all")
    assert len(report.outcomes) == 9

    by_key = {(o.task_name, o.method): o for o in report.outcomes}

    # Base 无压缩在高压预算下应触发多次超预算，而 CLM 通过编辑/卸载保持在预算内且满分
    assert by_key[("needle_retention", "base")].metrics.budget_exceeded_turns > 0
    assert by_key[("needle_retention", "clm_file")].accuracy == 1.0
    assert by_key[("needle_retention", "clm_file")].clm_file_edits >= 1
    assert by_key[("needle_retention", "clm_file")].metrics.budget_exceeded_turns == 0

    # KV Store 下双阈值摘要会丢失海量明细键，CLM 外存卸载+grep 保持 100% 精确召回
    assert by_key[("kv_store", "threshold_soft_hard")].accuracy < 1.0
    assert by_key[("kv_store", "clm_file")].accuracy == 1.0
    assert by_key[("kv_store", "clm_file")].metrics.budget_exceeded_turns == 0

    # Tool Investigation 下双阈值与 CLM 均显著压缩峰值上下文
    assert (
        by_key[("tool_investigation", "threshold_soft_hard")].soft_folds
        + by_key[("tool_investigation", "threshold_soft_hard")].hard_compactions
        >= 1
    )
    assert by_key[("tool_investigation", "clm_file")].accuracy == 1.0

    markdown = format_markdown_report(report)
    assert "Per-Task Results" in markdown
    assert "Aggregate Summary by Method" in markdown
    assert "threshold_soft_hard" in markdown
    assert "clm_file" in markdown
