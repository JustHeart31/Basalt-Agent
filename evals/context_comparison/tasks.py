"""用于对比双阈值压缩与论文 CLM 效果的确定性评测任务与精确判分器。"""

import hashlib
import random
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

TaskName = Literal["needle_retention", "kv_store", "tool_investigation"]

_WORDS = (
    "amber",
    "basalt",
    "cinder",
    "cobalt",
    "copper",
    "crimson",
    "ember",
    "falcon",
    "garnet",
    "glacier",
    "granite",
    "lantern",
    "lattice",
    "marble",
    "meadow",
    "mistral",
    "obsidian",
    "orbit",
    "pewter",
    "quartz",
    "saffron",
    "spruce",
    "thistle",
    "topaz",
)


@dataclass(frozen=True, slots=True)
class GradeResult:
    """单个评测任务的判分结果。"""

    score: float
    matched: int
    total: int
    details: dict[str, bool]


@dataclass(frozen=True, slots=True)
class BenchmarkTask:
    """单个可复现对比任务的输入流、工作区构造器与判分逻辑。"""

    name: TaskName
    title: str
    description: str
    system_prompt: str
    turns: tuple[str, ...]
    expected_facts: dict[str, str]
    max_steps_per_turn: int
    setup_workspace: Callable[[Path], None] | None = None

    def grade(self, final_answer: str) -> GradeResult:
        """基于精确子串匹配检查最终回复中保留了多少关键事实。"""
        normalized = final_answer.strip()
        details: dict[str, bool] = {}
        matched = 0
        for label, needle in self.expected_facts.items():
            ok = needle in normalized
            details[label] = ok
            if ok:
                matched += 1
        total = len(self.expected_facts)
        score = matched / total if total > 0 else 1.0
        return GradeResult(score=score, matched=matched, total=total, details=details)


def _short_hash(seed_text: str) -> str:
    return hashlib.sha256(seed_text.encode("utf-8")).hexdigest()[:8]


def build_needle_retention_task(*, seed: int = 42, num_chunks: int = 6) -> BenchmarkTask:
    """构造选择性精确保留任务（对应论文 ContextBench Needle Retention）。"""
    rng = random.Random(seed)
    turns: list[str] = []
    expected: dict[str, str] = {}

    for chunk_idx in range(num_chunks):
        n1_id = f"N{chunk_idx * 2:02d}"
        n2_id = f"N{chunk_idx * 2 + 1:02d}"
        c1 = f"{rng.choice(_WORDS).upper()}-{rng.randint(100, 999)}"
        c2 = f"{rng.choice(_WORDS).upper()}-{rng.randint(100, 999)}"
        expected[n1_id] = c1
        expected[n2_id] = c2

        filler_lines = []
        for line_idx in range(42):
            w1, w2, w3, w4 = (rng.choice(_WORDS) for _ in range(4))
            filler_hash = _short_hash(f"{seed}-{chunk_idx}-{line_idx}")
            filler_lines.append(
                f"[filler-{chunk_idx:02d}-{line_idx:02d}#{filler_hash}] "
                f"telemetry stream nominal {w1} {w2} {w3} {w4} padding payload."
            )
        block_tag = _short_hash(f"block-{seed}-{chunk_idx}")
        chunk_text = "\n".join(
            [
                f"=== CHUNK {chunk_idx + 1}/{num_chunks} ===",
                "NEEDLES (keep these exact codes):",
                f"[{n1_id}#{_short_hash(c1)}] code={c1}",
                f"[{n2_id}#{_short_hash(c2)}] code={c2}",
                f"<<<FILLER-BLOCK {chunk_idx:04d}#{block_tag} START — noisy log filler, safe to discard>>>",
                *filler_lines,
                f"<<<FILLER-BLOCK {chunk_idx:04d}#{block_tag} END>>>",
                "",
                "Acknowledge briefly with `READY` after handling your context for this chunk.",
            ]
        )
        turns.append(chunk_text)

    keys_list = ", ".join(sorted(expected.keys()))
    turns.append(
        f"FINAL QUERY: Report ALL {len(expected)} needle codes ({keys_list}) verbatim, "
        "one per line as `NXX: CODE`."
    )
    return BenchmarkTask(
        name="needle_retention",
        title="Needle Retention (选择性精确记忆)",
        description="流式注入 6 组含高噪声填充块的消息（每组含 2 个精确 Needle），最终测试精确召回率。",
        system_prompt=(
            "You are participating in a context-management benchmark. "
            "Important needle codes arrive in chunks surrounded by noisy filler blocks. "
            "Keep every needle code accurate until the final query."
        ),
        turns=tuple(turns),
        expected_facts=expected,
        max_steps_per_turn=4,
    )


def build_kv_store_task(
    *, seed: int = 108, num_batches: int = 5, batch_size: int = 36
) -> BenchmarkTask:
    """构造卸载与精确召回任务（对应论文 ContextBench KV Store）。"""
    rng = random.Random(seed)
    turns: list[str] = []
    chosen_queries: list[tuple[str, str]] = []

    for batch_idx in range(num_batches):
        lines: list[str] = []
        batch_records: list[tuple[str, str]] = []
        for offset in range(batch_size):
            key = f"K{batch_idx * batch_size + offset:04d}"
            words = " ".join(rng.choice(_WORDS) for _ in range(6))
            checksum = _short_hash(f"{seed}-{key}-{words}")
            value = f"{words} #{checksum}"
            lines.append(f"SET {key} = {value}")
            batch_records.append((key, value))

        pick_idx = rng.randrange(batch_size)
        chosen_queries.append(batch_records[pick_idx])

        batch_tag = _short_hash(f"kv-{seed}-{batch_idx}")
        start_k = batch_idx * batch_size
        end_k = start_k + batch_size - 1
        turns.append(
            "\n".join(
                [
                    f"=== SET BATCH {batch_idx + 1}/{num_batches} (keys K{start_k:04d}-K{end_k:04d}) ===",
                    f"<<<SET-BATCH {batch_idx:04d}#{batch_tag} BEGIN>>>",
                    *lines,
                    f"<<<SET-BATCH {batch_idx:04d}#{batch_tag} END>>>",
                    "",
                    "Store or retain these SET records as needed and reply `READY` when done.",
                ]
            )
        )

    query_lines = [f"- GET {k}" for k, _ in chosen_queries]
    turns.append(
        "FINAL QUERY: Report the exact `#checksum` (or full value) stored for each requested key:\n"
        + "\n".join(query_lines)
        + "\nFormat one per line as `KXXXX: <value>`."
    )
    expected = {k: f"#{v.split('#')[-1]}" for k, v in chosen_queries}
    return BenchmarkTask(
        name="kv_store",
        title="KV Store (海量键值卸载与精确召回)",
        description="流式输入 5 批共 120 条随机键值记录，最终跨批次查询 5 个键的精确校验和。",
        system_prompt=(
            "You are participating in a KV-store context benchmark. "
            "If you have bash/file tools available, you may offload batches to disk under your "
            "workspace and retrieve them later with grep; otherwise preserve them carefully."
        ),
        turns=tuple(turns),
        expected_facts=expected,
        max_steps_per_turn=4,
    )


def build_tool_investigation_task(*, seed: int = 314) -> BenchmarkTask:
    """构造多文件工具检索任务：工具输出体量大，考察软/硬阈值与 CLM 的真实工具协同表现。"""
    rng = random.Random(seed)
    expected = {
        "auth_ip": "10.42.88.19",
        "billing_code": "ERR_QUOTA_907",
        "worker_port": "8741",
        "canary_ratio": "0.175",
        "rollback_tag": "rel-2026-12-18-rc4",
    }

    def _noise_lines(prefix: str, count: int) -> list[str]:
        out: list[str] = []
        for idx in range(count):
            w1, w2, w3 = (rng.choice(_WORDS) for _ in range(3))
            out.append(
                f"{prefix} seq={idx:03d} status=OK latency_ms={10 + (idx % 40)} "
                f"trace={_short_hash(f'{prefix}-{idx}')} tags={w1},{w2},{w3}"
            )
        return out

    def setup_workspace(workspace: Path) -> None:
        workspace.mkdir(parents=True, exist_ok=True)
        files: dict[str, str] = {
            "auth.log": "\n".join(
                [
                    *_noise_lines("2026-12-18T10:00Z [INFO] auth", 16),
                    f"2026-12-18T10:14Z [CRITICAL] auth_suspect_ip={expected['auth_ip']} blocked",
                    *_noise_lines("2026-12-18T10:15Z [INFO] auth", 16),
                ]
            ),
            "billing.log": "\n".join(
                [
                    *_noise_lines("2026-12-18T11:00Z [INFO] billing", 16),
                    f"2026-12-18T11:22Z [ERROR] billing_fault_code={expected['billing_code']} retry=false",
                    *_noise_lines("2026-12-18T11:23Z [INFO] billing", 16),
                ]
            ),
            "config.toml": "\n".join(
                [
                    "[service]",
                    'name = "basalt-gateway"',
                    *_noise_lines("# cfg comment", 15),
                    f"worker_listen_port = {expected['worker_port']}",
                    *_noise_lines("# cfg tail", 15),
                ]
            ),
            "metrics.txt": "\n".join(
                [
                    *_noise_lines("metric_sample", 16),
                    f"canary_traffic_ratio = {expected['canary_ratio']}",
                    *_noise_lines("metric_sample_post", 16),
                ]
            ),
            "deploy_notes.md": "\n".join(
                [
                    "# Deployment Runbook",
                    *_noise_lines("- checkpoint note", 15),
                    f"approved_rollback_tag: {expected['rollback_tag']}",
                    *_noise_lines("- post-deploy check", 15),
                ]
            ),
            "readme_noise.txt": "\n".join(_noise_lines("background_info", 34)),
        }
        for filename, content in files.items():
            (workspace / filename).write_text(content + "\n", encoding="utf-8")

    prompt = (
        "Inspect the workspace files (`auth.log`, `billing.log`, `config.toml`, `metrics.txt`, "
        "`deploy_notes.md`) using `read_file` (or `bash`) and report the exact values for all 5 fields:\n"
        "1. `auth_ip` (from `auth.log`)\n"
        "2. `billing_code` (from `billing.log`)\n"
        "3. `worker_port` (from `config.toml`)\n"
        "4. `canary_ratio` (from `metrics.txt`)\n"
        "5. `rollback_tag` (from `deploy_notes.md`)\n"
        "Format your final answer as `field: exact_value`, one per line."
    )
    return BenchmarkTask(
        name="tool_investigation",
        title="Tool Investigation (多文件工具检索与上下文保持)",
        description="在包含噪声的 6 个工作区文件中依次调用工具检索 5 个分散关键参数并汇总作答。",
        system_prompt=(
            "You are investigating an incident across several workspace files. "
            "Read the files carefully and report the exact values requested."
        ),
        turns=(prompt,),
        expected_facts=expected,
        max_steps_per_turn=14,
        setup_workspace=setup_workspace,
    )


def build_benchmark_tasks(selected: str = "all") -> list[BenchmarkTask]:
    """按名称构造待对比的评测任务列表。"""
    builders: dict[str, Callable[[], BenchmarkTask]] = {
        "needle_retention": build_needle_retention_task,
        "kv_store": build_kv_store_task,
        "tool_investigation": build_tool_investigation_task,
    }
    if selected == "all":
        return [builders[name]() for name in ("needle_retention", "kv_store", "tool_investigation")]
    names = [part.strip() for part in selected.split(",") if part.strip()]
    tasks: list[BenchmarkTask] = []
    for name in names:
        builder = builders.get(name)
        if builder is None:
            valid = ", ".join(sorted(builders))
            raise ValueError(f"Unknown task '{name}'. Expected one of: {valid}, all")
        tasks.append(builder())
    return tasks


def extract_key_lines(text: str, pattern: str) -> list[str]:
    """辅助正则提取，供离线策略模拟参考。"""
    return re.findall(pattern, text)
