# ADR-011: 双阈值上下文压缩与论文 CLM（Context as a File）对比实现

- **日期**：2026-12-18
- **状态**：Accepted

## 背景与思路

在 [ADR-010](010-context-manager-skeleton.md) 建立 `ContextManager`（原始只追加账本与模型视图解耦）之后，我们需要在真实长程上下文压力下评估两类代表性上下文管理方案的效果差异：

1. **双阈值压缩（Soft/Hard Threshold Compression）**：工程中最稳妥的 Harness 调度策略——先在软阈值（默认 `65%` 预算）触发零模型成本的旧工具输出/长用户输入头尾折叠；若仍超过硬阈值（默认 `85%` 预算），再触发摘要器将保护窗口之前的历史压缩为检查点摘要。
2. **论文 Context Language Models（CLM, arXiv:2609.37725v1）**：将上下文管理内化为模型原生能力——把活跃上下文镜像为磁盘文件（`[[CTX_TURN ...]]` 格式），模型通过 `bash` / `edit_file` / `write_file` 自主决定删除噪声、修改中间状态、记录 `role=notes` 或卸载到外部目录，并在每次工具执行后及下次模型调用前自动双向同步。

## 决策方案

1. **轨迹算力与前缀缓存指标（`src/basalt_harness/memory/metrics.py`）**：
   - 按论文 Appendix C 公式 (7)–(9) 实现 `ModelFlopProfile`（内置 `QWEN3_6_27B_PROFILE`）、`compute_turn_flops()`、`compute_prefix_reuse_tokens()`、`TrajectoryTracker` 与透明代理 `TrackingModel`。
   - 将主循环调用（`role="agent"`）与硬阈值摘要器调用（`role="summarizer"`）分别记录并汇总，避免摘要请求污染主对话前缀缓存统计，同时真实计入总 Token 与总 FLOPs。
2. **双阈值压缩变换器（`src/basalt_harness/memory/threshold.py`）**：
   - `ThresholdCompactionTransform` 实现 `ContextTransform` 协议，无侵入接入 `ContextManager` 管线。
   - **关键边界处理**：
     - 检查点缓存（`_compacted_until` + `_compacted_summary`）：硬压缩后在后续轮次直接复用检查点，避免因原始账本持续超预算而每轮重复触发重摘要。
     - 原子工具调用组保护（`_find_safe_protected_start`）：绝不在 `assistant(tool_calls)` 与其 `tool` 观察消息之间切分。
     - 提供 `ExtractiveSummarizer`（离线确定性抽取及失败兜底）与 `ModelSummarizer`（调用大模型生成 Codex 风格保留精确标识的摘要）。
3. **CLM 双向同步上下文管理器（`src/basalt_harness/memory/clm.py`）**：
   - `CLMContextManager` 继承自 `ContextManager`：父类 `self._messages` 依然作为只追加原始事实账本；子类维护 `self._live_messages` 并与 `CLMConfig.context_file` 通过 SHA-256 变更检测双向同步。
   - 提供 `sanitize_openai_messages()`，在模型对上下文文件执行任意删除/重排/自创角色（如 `role=notes`）后自动修复缺失配对的 `tool_calls` 或孤立 `tool` 消息，确保 OpenAI 兼容接口恒合法。
   - 支持上下文占用读数注入（`[context: ~X/Y tokens (Z%)]`）与接近预算提醒（`reminder_margin_tokens`），以及通过 `extra_skill_instruction` 进行论文 Section 4.2 的自然语言策略引导。
4. **可复现对比评测套件（`evals/context_comparison/`）**：
   - 构造 3 类典型任务：`needle_retention`（选择性精确保留）、`kv_store`（海量键值外存卸载与精确召回）、`tool_investigation`（多文件工具输出检索与压缩）。
   - 同时支持 `--mode offline`（确定性离线策略验证）与 `--mode live`（真实模型端到端运行），输出准确率、峰值/总 Prompt Token、Prefill Token、前缀缓存命中率、Prefix-Reuse FLOPs 与预算溢出次数对比表。

## 备选方案与取舍

- **直接修改 `BasaltAgent` 主循环硬编码压缩逻辑**：会导致控制流与记忆策略紧耦合；通过 `ContextTransform`（双阈值）和 `ContextManager` 子类（CLM）接入，`BasaltAgent` 主循环零改动即可切换对比两种范式。
- **不校验模型编辑后的消息合法性**：CLM 允许模型任意删改 `[[CTX_TURN ...]]`，若模型删掉某个 `tool` 回复却保留对应 `assistant.tool_calls`，OpenAI/DeepSeek 接口会直接报 400 错误；因此必须在 `build_messages()` 与 `add_tool()` 入口执行 `sanitize_openai_messages()` 兜底清洗。

## 验证方式

- `tests/unit/test_context_metrics.py`：验证 Qwen3.6-27B 单轮 FLOPs 与论文 Figure 14 一致性、前缀匹配与 `TrackingModel` 分角色统计。
- `tests/unit/test_threshold_compaction.py`：验证软阈值折叠、硬阈值检查点缓存、工具调用组安全切分与 `ModelSummarizer` 降级。
- `tests/unit/test_clm_context.py`：验证 `[[CTX_TURN ...]]` 往返解析、序列合法化清洗，以及 `BasaltAgent + BashTool + CLMContextManager` 端到端文件自编辑同步。
- `tests/unit/test_context_comparison.py`：验证离线对比评测套件全链路跑通。
