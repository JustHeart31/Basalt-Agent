<div align="center">
  <p><img src="assets/logo.png" width="210" alt="BasaltHarness" /></p>
  <h1>BasaltHarness</h1>
  <p><strong>用 Python 从零构建模块化 AI Agent</strong></p>
  <p>
    <a href="https://github.com/JustHeart31/BasaltHarness/actions/workflows/ci.yml"><img src="https://github.com/JustHeart31/BasaltHarness/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-1e3a8a?style=flat-square" alt="Python 3.11+" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/ruff-checked-2563eb?style=flat-square" alt="Ruff" /></a>
    <a href="pyproject.toml"><img src="https://img.shields.io/badge/mypy-strict-2563eb?style=flat-square" alt="Mypy strict" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-192338?style=flat-square" alt="MIT License" /></a>
  </p>
  <p>
    <a href="#设计理念">设计理念</a> &nbsp;·&nbsp;
    <a href="#快速开始">快速开始</a> &nbsp;·&nbsp;
    <a href="#项目结构">项目结构</a> &nbsp;·&nbsp;
    <a href="#机制演进">机制演进</a> &nbsp;·&nbsp;
    <a href="#质量门禁">质量门禁</a> &nbsp;·&nbsp;
    <a href="#相关文档">相关文档</a>
  </p>
</div>

**BasaltHarness**（包名 `basalt_harness`）是一个长期维护的个人 AI Agent 项目，不依赖特定的重型框架。项目按**描述思路 → 明确契约 → 实现模块 → 离线测试**的流程，逐步实现工具调用、记忆、规划与反思、人工确认和多智能体协作等功能。

![BasaltHarness 分层可扩展架构：BasaltAgent 调度模型与记忆层、工具与沙箱层，并持久化状态与运行轨迹](assets/architecture.svg)

## 设计理念

- **运行约束（Harness & Guardrails）** 先明确类型边界、步数和预算限制、状态流转规则与异常处理方式，再扩展 Agent 能力。
- **协议优先（Protocol First）** 模型适配、工具执行、环境沙箱、记忆系统与控制循环通过协议解耦，可按需替换与组合。
- **离线确定性验证** 每接入一种机制都配套基于 Fake/Stub 的单元测试，不依赖真实 API Key 即可跑通核心回归。
- **决策可追溯** 每次关键设计取舍沉淀到 [docs/decisions/](docs/decisions/)，确保仓库随时间演进依然清晰可控。

## 快速开始

需要 Python 3.11+。以下命令适用于 Linux 和 macOS。

```bash
git clone https://github.com/JustHeart31/BasaltHarness.git
cd BasaltHarness
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env
```

在 `.env` 中配置 OpenAI 兼容接口信息。安装后，在已激活的虚拟环境中输入 `basalt` 即可启动交互模式，也可以直接传入单次任务。

```bash
basalt
basalt "查看当前目录并总结 pyproject.toml 内容"
```

### 在任意目录启动

在仓库根目录执行一次以下命令，将启动入口链接到用户命令目录，并复用已配置的 `.env`。如果已有用户配置，可跳过最后两行。

```bash
make install-cli
mkdir -p "$HOME/.config/basalt-harness"
ln -s "$PWD/.env" "$HOME/.config/basalt-harness/.env"
```

确保 `~/.local/bin` 在 `PATH` 中，之后无需激活虚拟环境。软链接依赖本地仓库和 `.venv`。默认工作区为启动命令的目录，可通过 `basalt --cwd /path/to/project` 指定。

已导出的同名环境变量优先。CLI 使用 `~/.config/basalt-harness/.env`，没有用户配置时才读取启动目录的 `.env`。两个文件不会混用。原有的 `python -m basalt_harness` 入口仍可使用。

### 查看运行统计

终端中每个 `Step` 代表一次模型请求。同一轮可以请求多个工具，Basalt 会按顺序执行，再把结果一起交给模型。例如下面这次任务共请求了两次模型，两个工具都由第一轮发起。

```text
    • Step 1 · Model 1.8s · 2 tool calls
    ● Read(src/basalt_harness/agent.py)
    …
    ● Read(src/basalt_harness/cli.py)
    …
    • Step 2 · Model 2.1s · 0 tool calls
…
✓ completed · 2 steps · 2 tool calls · 4.0s (model 3.9s)
```

`Model` 显示请求往返耗时。工具次数包括失败和被拒绝的请求。交互模式下可用 `/status` 查看会话累计值，单次任务可用 `--quiet` 只看回答。

Python 调用示例：

```python
from basalt_harness import BasaltAgent, BashTool, OpenAICompatModel

agent = BasaltAgent(
    model=OpenAICompatModel.from_env(),
    tools=[BashTool()],
)
result = agent.run("列出当前目录的文件")
print(result.content)
```

在仓库根目录运行全套本地质量检查：

```bash
./scripts/check.sh
# 或使用 Makefile
make check
```

## 项目结构

```text
BasaltHarness/
├── .github/workflows/ci.yml   # GitHub Actions 质量门禁
├── assets/                    # 仓库图标与架构图
├── docs/
│   ├── ARCHITECTURE.md        # 整体设计原则与模块演进边界
│   └── decisions/             # 架构决策记录 (ADR)
├── scripts/
│   └── check.sh               # 本地一键检查脚本
├── src/basalt_harness/        # 核心源码包
│   ├── agent.py               # BasaltAgent 主循环（全局 messages）
│   ├── cli.py                 # 命令行入口
│   ├── protocols.py           # Model / Tool 抽象契约
│   ├── types.py               # Message / ToolCall / AgentResult 类型
│   ├── models/                # OpenAI 兼容模型适配器
│   └── tools/                 # 工具实现（当前含 BashTool）
├── tests/
│   ├── unit/                  # 离线单元测试（快速、确定性）
│   └── integration/           # 集成测试（需外部服务 / API）
├── .env.example               # 环境变量模板
├── AGENTS.md                  # 协作与工程规范
├── LICENSE                    # MIT License (JustHeart31)
├── Makefile                   # 常用开发命令
└── pyproject.toml             # 包配置与 ruff / mypy / pytest 规则
```

## 机制演进

**`v0.1.0` 已完成项目初始化和最简 Agent Loop 实现**。

| 阶段 | 聚焦主题 | 关键产出 | 状态 |
| --- | --- | --- | --- |
| 00 | 项目初始化与质量门禁 | `src/basalt_harness`、`ruff` + `mypy` + `pytest` + CI | 已完成 |
| 01 | 最简 Agent Loop | 全局 `messages`、`BashTool`、无 tool call 终止、`OpenAICompatModel` | 已完成 |
| 02+ | 机制扩展与组合 | 记忆、规划/反思、HITL、多智能体、评测集 | 规划中 |

## 质量门禁

| 检查项 | 命令 | 说明 |
| --- | --- | --- |
| 代码规范 | `make lint` | 运行 `ruff check .` |
| 代码格式 | `make format-check` | 运行 `ruff format --check .` |
| 类型检查 | `make typecheck` | 运行 `mypy src tests`（严格模式） |
| 单元测试 | `make test` | 运行 `pytest -v -m "not integration"` |
| 全量门禁 | `make check` | 依次执行以上全部检查 |

## 相关文档

- [架构与演进指南](docs/ARCHITECTURE.md)
- [ADR-001：仓库工程基础与质量门禁](docs/decisions/001-repo-foundation.md)
- [ADR-002：最简全局对话 Agent Loop 与 Bash 工具契约](docs/decisions/002-minimal-agent-loop.md)
- [协作规范 AGENTS.md](AGENTS.md)
