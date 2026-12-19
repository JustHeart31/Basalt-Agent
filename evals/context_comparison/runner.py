"""双阈值压缩与论文 CLM 上下文管理策略的离线/在线对比评测执行器。"""

import concurrent.futures
import http.client
import re
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from basalt_harness.agent import BasaltAgent
from basalt_harness.cli import _model_environment
from basalt_harness.context import ContextManager
from basalt_harness.memory.clm import CLMConfig, CLMContextManager
from basalt_harness.memory.metrics import (
    QWEN3_6_27B_PROFILE,
    TrackingModel,
    TrajectoryMetrics,
    TrajectoryTracker,
)
from basalt_harness.memory.threshold import (
    ExtractiveSummarizer,
    ModelSummarizer,
    ThresholdCompactionConfig,
    ThresholdCompactionTransform,
)
from basalt_harness.models.openai_compat import ModelError, OpenAICompatModel
from basalt_harness.protocols import Model, Tool
from basalt_harness.tools.bash import BashTool
from basalt_harness.tools.files import EditFileTool, ReadFileTool, WriteFileTool
from basalt_harness.types import Message, ModelResponse, TokenUsage, ToolCall, ToolSchema
from evals.context_comparison.tasks import BenchmarkTask, build_benchmark_tasks

MethodName = Literal["base", "threshold_soft_hard", "clm_file"]
EvalMode = Literal["offline", "live"]

_FILLER_BLOCK_RE = re.compile(r"<<<FILLER-BLOCK .*?>>>")
_SET_BATCH_RE = re.compile(r"<<<SET-BATCH (\d+)#[0-9a-f]+ BEGIN>>>")
_NEEDLE_LINE_RE = re.compile(r"\[(N\d+)#[0-9a-f]+\]\s*code=([A-Z]+-\d+)")
_KV_LINE_RE = re.compile(r"SET\s+(K\d+)\s*=\s*([^\n]+)")
_KV_QUERY_RE = re.compile(r"GET\s+(K\d+)")


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """单个（任务 × 方法）实验的完整评测结果与算力/缓存指标。"""

    task_name: str
    method: MethodName
    mode: EvalMode
    token_budget: int
    accuracy: float
    matched_facts: int
    total_facts: int
    metrics: TrajectoryMetrics
    compactions_or_edits: int
    soft_folds: int
    hard_compactions: int
    clm_file_edits: int
    wall_seconds: float
    error: str | None = None
    final_answer: str = ""

    @property
    def budget_compliant(self) -> bool:
        """运行全程是否从未超出指定 Token 预算。"""
        return self.metrics.budget_exceeded_turns == 0


@dataclass(frozen=True, slots=True)
class ComparisonReport:
    """整组对比评测的汇总结果。"""

    mode: EvalMode
    model_name: str
    token_budget: int
    outcomes: tuple[RunOutcome, ...]


def _estimate_prompt_tokens(messages: Sequence[Message]) -> int:
    total_chars = sum(
        len(str(m.get("content") or "")) + len(str(m.get("tool_calls") or "")) for m in messages
    )
    return 0 if total_chars == 0 else max(1, total_chars // 4)


class _OfflineScriptedPolicyModel:
    """确定性离线策略模型：仅基于当前实际收到的上下文 `messages` 决策与作答，不读取标准答案。"""

    def __init__(
        self,
        *,
        task_name: str,
        method: MethodName,
        context_file: Path | None,
        offload_dir: Path | None,
    ) -> None:
        self.task_name = task_name
        self.method = method
        self.context_file = context_file
        self.offload_dir = offload_dir
        self._step_counter = 0
        self._handled_batches: set[str] = set()
        self._read_files_done: set[str] = set()
        self._pruned_counts: set[int] = set()
        self._queried_offload = False

    def _next_call_id(self) -> str:
        self._step_counter += 1
        return f"offline_call_{self._step_counter}"

    def _usage(self, messages: Sequence[Message], reply_text: str) -> TokenUsage:
        p = _estimate_prompt_tokens(messages)
        c = max(8, len(reply_text) // 4)
        return TokenUsage(prompt_tokens=p, completion_tokens=c, total_tokens=p + c)

    def _bash_response(self, messages: Sequence[Message], command: str) -> ModelResponse:
        args = f'{{"command": "{command}"}}'
        call = ToolCall(
            id=self._next_call_id(),
            name="bash",
            arguments={"command": command},
            raw_arguments=args,
        )
        return ModelResponse(
            content=None,
            tool_calls=(call,),
            usage=self._usage(messages, command),
            elapsed_seconds=0.005,
        )

    def _read_file_response(self, messages: Sequence[Message], path: str) -> ModelResponse:
        args = f'{{"path": "{path}"}}'
        call = ToolCall(
            id=self._next_call_id(),
            name="read_file",
            arguments={"path": path},
            raw_arguments=args,
        )
        return ModelResponse(
            content=None,
            tool_calls=(call,),
            usage=self._usage(messages, path),
            elapsed_seconds=0.005,
        )

    def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema] = (),
    ) -> ModelResponse:
        del tools
        last_msg = messages[-1]
        last_role = str(last_msg.get("role") or "")
        last_text = str(last_msg.get("content") or "")
        full_view_text = "\n".join(str(m.get("content") or "") for m in messages)

        if self.task_name == "needle_retention":
            if (
                self.method == "clm_file"
                and self.context_file is not None
                and last_role == "user"
                and "<<<FILLER-BLOCK " in last_text
            ):
                # CLM 策略：精确匹配带编号与哈希的 FILLER-BLOCK 起止标签并删除噪声，避免误伤工具参数文本
                py = (
                    "python3 -c "
                    '"import re, pathlib; '
                    f"p = pathlib.Path('{self.context_file}'); "
                    "t = p.read_text(); "
                    "t = re.sub(r'<<<FILLER-BLOCK \\d+#[0-9a-f]+ START.*?<<<FILLER-BLOCK \\d+#[0-9a-f]+ END>>>', "
                    "'[filler pruned]', t, flags=re.S); "
                    'p.write_text(t)"'
                )
                return self._bash_response(messages, py)

            if last_role == "user" and last_text.startswith("FINAL QUERY:"):
                found = dict(_NEEDLE_LINE_RE.findall(full_view_text))
                answer = "\n".join(f"{k}: {v}" for k, v in sorted(found.items())) or "NONE"
                return ModelResponse(
                    content=answer,
                    usage=self._usage(messages, answer),
                    elapsed_seconds=0.005,
                )

            return ModelResponse(
                content="READY",
                usage=self._usage(messages, "READY"),
                elapsed_seconds=0.005,
            )

        if self.task_name == "kv_store":
            if (
                self.method == "clm_file"
                and self.context_file is not None
                and self.offload_dir is not None
                and last_role == "user"
                and "<<<SET-BATCH " in last_text
            ):
                m_batch = _SET_BATCH_RE.search(last_text)
                batch_key = m_batch.group(1) if m_batch else "x"
                if batch_key not in self._handled_batches:
                    self._handled_batches.add(batch_key)
                    kv_file = self.offload_dir / "kv_records.txt"
                    py = (
                        "python3 -c "
                        '"import re, pathlib; '
                        f"ctx = pathlib.Path('{self.context_file}'); "
                        f"out = pathlib.Path('{kv_file}'); "
                        "t = ctx.read_text(); "
                        "blocks = re.findall(r'<<<SET-BATCH \\d+#[0-9a-f]+ BEGIN>>>\\n(.*?)\\n<<<SET-BATCH \\d+#[0-9a-f]+ END>>>', t, flags=re.S); "
                        "out.parent.mkdir(parents=True, exist_ok=True); "
                        "prev = out.read_text() if out.exists() else ''; "
                        "out.write_text(prev + '\\n'.join(blocks) + '\\n'); "
                        "t = re.sub(r'<<<SET-BATCH \\d+#[0-9a-f]+ BEGIN>>>.*?<<<SET-BATCH \\d+#[0-9a-f]+ END>>>', "
                        "'[offloaded SET-BATCH to offload/kv_records.txt]', t, flags=re.S); "
                        'ctx.write_text(t)"'
                    )
                    return self._bash_response(messages, py)

            if "FINAL QUERY:" in full_view_text:
                requested = _KV_QUERY_RE.findall(full_view_text)
                if (
                    self.method == "clm_file"
                    and self.offload_dir is not None
                    and not self._queried_offload
                ):
                    self._queried_offload = True
                    kv_file = self.offload_dir / "kv_records.txt"
                    pattern = "|".join(f"SET {k} =" for k in requested)
                    cmd = f"grep -E '{pattern}' '{kv_file}'"
                    return self._bash_response(messages, cmd)

                found_kv = dict(_KV_LINE_RE.findall(full_view_text))
                lines = [f"{k}: {found_kv.get(k, 'MISSING')}" for k in requested]
                answer = "\n".join(lines)
                return ModelResponse(
                    content=answer,
                    usage=self._usage(messages, answer),
                    elapsed_seconds=0.005,
                )

            return ModelResponse(
                content="READY",
                usage=self._usage(messages, "READY"),
                elapsed_seconds=0.005,
            )

        # tool_investigation 任务：依次读取 5 个目标文件后作答
        target_files = ["auth.log", "billing.log", "config.toml", "metrics.txt", "deploy_notes.md"]

        # 若使用 CLM，每次读完第 2、4 个文件后将历史 tool 观察块精简为笔记（每个计数仅触发一次）
        read_count = len(self._read_files_done)
        if (
            self.method == "clm_file"
            and self.context_file is not None
            and last_role == "tool"
            and read_count in {2, 4}
            and read_count not in self._pruned_counts
        ):
            self._pruned_counts.add(read_count)
            py = (
                "python3 -c "
                '"import pathlib; '
                f"p = pathlib.Path('{self.context_file}'); "
                "blocks = p.read_text().split('\\n[[CTX_TURN '); "
                "keys = ('auth_suspect_ip=', 'billing_fault_code=', 'worker_listen_port =', "
                "'canary_traffic_ratio =', 'approved_rollback_tag:'); "
                "out, facts = [], []; "
                "[("
                "facts.extend([ln for ln in b.splitlines() if any(k in ln for k in keys) and not ln.lstrip().startswith('PRUNED')]), "
                "None"
                ") if ' role=tool' in b.splitlines()[0] else out.append(b) for b in blocks]; "
                "res = '\\n[[CTX_TURN '.join(out) + '\\n\\n[[CTX_TURN 99 role=notes]]\\nPRUNED_OBSERVATION\\n' + '\\n'.join(dict.fromkeys(facts)) + '\\n'; "
                'p.write_text(res)"'
            )
            return self._bash_response(messages, py)

        for fname in target_files:
            if fname not in self._read_files_done:
                self._read_files_done.add(fname)
                return self._read_file_response(messages, fname)

        # 从当前可见上下文抽取 5 个目标字段
        patterns = {
            "auth_ip": r"auth_suspect_ip=([0-9.]+)",
            "billing_code": r"billing_fault_code=([A-Z0-9_]+)",
            "worker_port": r"worker_listen_port\s*=\s*(\d+)",
            "canary_ratio": r"canary_traffic_ratio\s*=\s*([0-9.]+)",
            "rollback_tag": r"approved_rollback_tag:\s*([A-Za-z0-9._-]+)",
        }
        report_lines: list[str] = []
        for field_name, pat in patterns.items():
            m = re.search(pat, full_view_text)
            report_lines.append(f"{field_name}: {m.group(1) if m else 'UNKNOWN'}")
        answer = "\n".join(report_lines)
        return ModelResponse(
            content=answer,
            usage=self._usage(messages, answer),
            elapsed_seconds=0.005,
        )


def _method_guidance(
    method: MethodName, task: BenchmarkTask, context_file: Path, offload_dir: Path
) -> str:
    """为不同方法补充公平且对等的操作说明（参考论文 Table 4）。"""
    if method == "base":
        return ""
    if method == "threshold_soft_hard":
        return (
            "\n\n[Harness Note] Automatic dual-threshold compaction is active: older tool/user "
            "outputs may be folded or summarized as context approaches the token budget. "
            "When you observe critical IDs/codes/values, repeat them concisely in your assistant "
            "notes so summaries retain them."
        )
    # clm_file
    if task.name == "needle_retention":
        strategy_hint = (
            f"On each chunk, you may use `bash` (e.g. a short `python3` snippet) to edit "
            f"`{context_file}` and delete `<<<FILLER-BLOCK ... END>>>` while keeping all needle lines."
        )
    elif task.name == "kv_store":
        strategy_hint = (
            f"On each SET-BATCH, use `bash` to append the SET lines into `{offload_dir}/kv.txt` "
            f"and replace the `<<<SET-BATCH ... END>>>` block in `{context_file}` with a short pointer. "
            f"On the final query, run `grep` on `{offload_dir}/kv.txt`."
        )
    else:
        strategy_hint = (
            f"After reading large files, if `{context_file}` grows large, you may edit it via "
            f"`bash` to replace verbose raw file dumps with concise `role=notes` lines holding the extracted facts."
        )
    return f"\n\n[CLM Skill] {strategy_hint}"


def run_single_experiment(
    task: BenchmarkTask,
    method: MethodName,
    *,
    mode: EvalMode,
    token_budget: int = 3200,
    live_model: Model | None = None,
) -> RunOutcome:
    """在隔离临时工作区中执行单个（任务 × 方法）评测并采集完整轨迹指标。"""
    with tempfile.TemporaryDirectory(prefix=f"basalt_{task.name}_{method}_") as tmp_dir:
        workspace = Path(tmp_dir)
        if task.setup_workspace is not None:
            task.setup_workspace(workspace)

        ctx_file = workspace / ".live_ctx" / "LIVE_CTX_MAIN.txt"
        offload_dir = workspace / ".live_ctx" / "offload"
        tracker = TrajectoryTracker(profile=QWEN3_6_27B_PROFILE, token_budget=token_budget)

        if mode == "offline":
            raw_model: Model = _OfflineScriptedPolicyModel(
                task_name=task.name,
                method=method,
                context_file=ctx_file if method == "clm_file" else None,
                offload_dir=offload_dir if method == "clm_file" else None,
            )
        else:
            if live_model is None:
                raise ValueError("live_model is required when mode='live'")
            raw_model = live_model

        agent_model = TrackingModel(
            model=raw_model,
            tracker=tracker,
            role="agent",
            token_budget=token_budget,
        )

        guidance = _method_guidance(method, task, ctx_file, offload_dir)
        system_prompt = task.system_prompt + guidance

        threshold_transform: ThresholdCompactionTransform | None = None
        clm_manager: CLMContextManager | None = None

        if method == "base":
            ctx_manager: ContextManager = ContextManager(
                system_prompt=system_prompt,
                token_budget=token_budget,
            )
        elif method == "threshold_soft_hard":
            if mode == "live":
                sum_model = TrackingModel(
                    model=raw_model,
                    tracker=tracker,
                    role="summarizer",
                    token_budget=token_budget,
                )
                summarizer = ModelSummarizer(
                    model=sum_model,
                    fallback=ExtractiveSummarizer(max_chars=1400),
                    max_chars=1400,
                )
                threshold_transform = ThresholdCompactionTransform(
                    ThresholdCompactionConfig(
                        token_budget=token_budget,
                        soft_threshold=0.65,
                        hard_threshold=0.85,
                        keep_recent_messages=4,
                        soft_tool_preview_chars=240,
                        soft_fold_old_user_chars=700,
                        summary_max_chars=1400,
                    ),
                    summarizer=summarizer,
                )
            else:
                threshold_transform = ThresholdCompactionTransform(
                    ThresholdCompactionConfig(
                        token_budget=token_budget,
                        soft_threshold=0.65,
                        hard_threshold=0.85,
                        keep_recent_messages=4,
                        soft_tool_preview_chars=240,
                        soft_fold_old_user_chars=700,
                        summary_max_chars=1400,
                    ),
                    summarizer=ExtractiveSummarizer(max_chars=1400),
                )
            ctx_manager = ContextManager(
                system_prompt=system_prompt,
                transforms=[threshold_transform],
                token_budget=token_budget,
            )
        else:
            clm_manager = CLMContextManager(
                CLMConfig(
                    context_file=ctx_file,
                    offload_dir=offload_dir,
                    inject_context_gauge=True,
                    reminder_margin_tokens=max(256, int(token_budget * 0.2)),
                    extra_skill_instruction=guidance.strip() or None,
                ),
                system_prompt=task.system_prompt,
                token_budget=token_budget,
            )
            ctx_manager = clm_manager

        tools: list[Tool] = [
            BashTool(cwd=workspace, timeout_seconds=20.0),
            ReadFileTool(workspace=workspace),
            WriteFileTool(workspace=workspace),
            EditFileTool(workspace=workspace),
        ]
        agent = BasaltAgent(
            model=agent_model,
            tools=tools,
            context_manager=ctx_manager,
            max_steps=task.max_steps_per_turn,
        )

        started = time.perf_counter()
        final_answer = ""
        error_msg: str | None = None
        try:
            for turn_prompt in task.turns:
                result = agent.run(turn_prompt)
                final_answer = result.content
        except (ModelError, OSError, http.client.HTTPException) as exc:
            error_msg = f"{type(exc).__name__}: {exc}"

        wall_seconds = time.perf_counter() - started
        grade = task.grade(final_answer) if error_msg is None else task.grade("")
        metrics = tracker.summary()

        soft_folds = (
            threshold_transform.compaction_stats.soft_folded_messages
            if threshold_transform is not None
            else 0
        )
        hard_compactions = (
            threshold_transform.compaction_stats.hard_triggers
            if threshold_transform is not None
            else 0
        )
        clm_edits = clm_manager.clm_stats.file_edits if clm_manager is not None else 0
        total_ops = (
            (
                threshold_transform.compaction_stats.soft_triggers
                + threshold_transform.compaction_stats.hard_triggers
            )
            if threshold_transform is not None
            else clm_edits
        )

        return RunOutcome(
            task_name=task.name,
            method=method,
            mode=mode,
            token_budget=token_budget,
            accuracy=grade.score,
            matched_facts=grade.matched,
            total_facts=grade.total,
            metrics=metrics,
            compactions_or_edits=total_ops,
            soft_folds=soft_folds,
            hard_compactions=hard_compactions,
            clm_file_edits=clm_edits,
            wall_seconds=wall_seconds,
            error=error_msg,
            final_answer=final_answer,
        )


def run_comparison_suite(
    *,
    mode: EvalMode = "offline",
    token_budget: int = 3200,
    selected_tasks: str = "all",
    methods: Sequence[MethodName] = ("base", "threshold_soft_hard", "clm_file"),
) -> ComparisonReport:
    """运行所有选定任务与方法的对比矩阵并返回结构化报告。"""
    tasks = build_benchmark_tasks(selected_tasks)
    live_model: OpenAICompatModel | None = None
    model_name = "OfflineScriptedPolicy"

    if mode == "live":
        env = _model_environment()
        live_model = OpenAICompatModel.from_env(env)
        live_model.timeout_seconds = 60.0
        live_model.temperature = 0.0
        model_name = live_model.model

    outcomes: list[RunOutcome] = []
    if mode == "live":
        for task in tasks:
            print(
                f"[live] running {task.name} ({', '.join(methods)}) ...",
                file=sys.stderr,
                flush=True,
            )
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(methods))) as pool:
                futures = [
                    (
                        method,
                        pool.submit(
                            run_single_experiment,
                            task,
                            method,
                            mode=mode,
                            token_budget=token_budget,
                            live_model=live_model,
                        ),
                    )
                    for method in methods
                ]
                for method, future in futures:
                    outcome = future.result()
                    status = outcome.error or f"{outcome.accuracy * 100:.1f}%"
                    print(
                        f"[live] finished {task.name} / {method}: {status} in {outcome.wall_seconds:.1f}s",
                        file=sys.stderr,
                        flush=True,
                    )
                    outcomes.append(outcome)
    else:
        for task in tasks:
            for method in methods:
                outcomes.append(
                    run_single_experiment(
                        task,
                        method,
                        mode=mode,
                        token_budget=token_budget,
                        live_model=live_model,
                    )
                )
    return ComparisonReport(
        mode=mode,
        model_name=model_name,
        token_budget=token_budget,
        outcomes=tuple(outcomes),
    )


def format_markdown_report(report: ComparisonReport) -> str:
    """将对比结果渲染为清晰的 Markdown 报告（含明细表与方法均值汇总）。"""
    lines = [
        f"# Context Management Comparison Report ({report.mode})",
        "",
        f"- **Model**: `{report.model_name}`",
        f"- **Token Budget**: `{report.token_budget}`",
        "- **FLOPs Profile**: `Qwen3.6-27B` (Appendix C Eq. 7–9)",
        "",
        "## Per-Task Results",
        "",
        "| Task | Method | Accuracy | Peak Prompt | Total Prompt | Prefill Tokens | Cache Hit | Prefix-Reuse FLOPs | Ops (Soft/Hard/Edit) | Overflows | Time (s) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for o in report.outcomes:
        acc_str = f"{o.accuracy * 100:.1f}% ({o.matched_facts}/{o.total_facts})"
        if o.error is not None:
            acc_str = f"ERR ({o.matched_facts}/{o.total_facts})"
        m = o.metrics
        ops = (
            f"{o.soft_folds}S / {o.hard_compactions}H"
            if o.method == "threshold_soft_hard"
            else (f"{o.clm_file_edits}E" if o.method == "clm_file" else "-")
        )
        lines.append(
            f"| {o.task_name} | {o.method} | {acc_str} | {m.peak_prompt_tokens} | "
            f"{m.total_prompt_tokens} | {m.total_prefill_tokens} | "
            f"{m.prefix_cache_hit_rate * 100:.1f}% | {m.prefix_reuse_flops:.2e} | "
            f"{ops} | {m.budget_exceeded_turns} | {o.wall_seconds:.2f} |"
        )

    lines.extend(["", "## Aggregate Summary by Method", ""])
    lines.append(
        "| Method | Mean Accuracy | Avg Peak Prompt | Total FLOPs | Mean Cache Hit | Total Overflows |"
    )
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    seen_methods: list[MethodName] = []
    for o in report.outcomes:
        if o.method not in seen_methods:
            seen_methods.append(o.method)
    for method in seen_methods:
        group = [o for o in report.outcomes if o.method == method]
        mean_acc = sum(o.accuracy for o in group) / len(group)
        avg_peak = sum(o.metrics.peak_prompt_tokens for o in group) / len(group)
        sum_flops = sum(o.metrics.prefix_reuse_flops for o in group)
        mean_hit = sum(o.metrics.prefix_cache_hit_rate for o in group) / len(group)
        sum_over = sum(o.metrics.budget_exceeded_turns for o in group)
        lines.append(
            f"| {method} | {mean_acc * 100:.1f}% | {avg_peak:.0f} | "
            f"{sum_flops:.2e} | {mean_hit * 100:.1f}% | {sum_over} |"
        )

    errors = [o for o in report.outcomes if o.error is not None]
    if errors:
        lines.extend(["", "## Errors", ""])
        for o in errors:
            lines.append(f"- `{o.task_name}` / `{o.method}`: {o.error}")

    return "\n".join(lines) + "\n"
