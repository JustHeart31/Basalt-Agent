<div align="center">
  <p><img src="assets/logo.png" width="210" alt="Basalt-agent" /></p>
  <h1>Basalt-Agent</h1>
  <p><strong>像玄武岩柱一样稳固咬合多种机制，从零演进的 Python AI Agent 工程仓库</strong></p>
  <p>
    <a href="https://github.com/JustHeart31/Basalt-Agent/actions/workflows/ci.yml"><img src="https://github.com/JustHeart31/Basalt-Agent/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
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

**Basalt-Agent**（包名 `basalt_agent`）是一个从零设计、长期维护的个人 AI Agent 仓库。不预先绑定任何重型框架，而是从坚实的工程基岩出发，通过**描述思路 → 明确契约 → 模块实现 → 离线单测**的节奏，将工具调用、记忆系统、规划反思、人工确认与多智能体协作等机制像六方玄武岩柱一样稳健组合在一起。

![basalt-agent 分层可扩展架构：BasaltAgent 调度模型与记忆层、工具与沙箱层，并持久化状态与运行轨迹](assets/architecture.svg)

## 设计理念

- **基岩优先（Harness & Guardrails）**：先立住类型边界、步数/预算护栏、状态流转与异常处理，再叠加复杂 Agent 能力。
- **模块咬合（Protocol First）**：模型适配、工具执行、环境沙箱、记忆系统与控制循环各自解耦，支持按思路自由替换与组合。
- **离线确定性验证**：每接入一种机制都配套基于 Fake/Stub 的单元测试，不依赖真实 API Key 即可跑通核心回归。
- **决策可追溯**：每次关键设计取舍沉淀到 [docs/decisions/](docs/decisions/)，确保仓库随时间演进依然清晰可控。

## 快速开始

需要 Python 3.11+。以下命令适用于 Linux 和 macOS。

```bash
git clone https://github.com/JustHeart31/Basalt-Agent.git
cd Basalt-Agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env
```

在仓库根目录运行全套本地质量检查：

```bash
./scripts/check.sh
# 或使用 Makefile
make check
```

## 项目结构

```text
basalt-agent/
├── .github/workflows/ci.yml   # GitHub Actions 质量门禁
├── assets/                    # 仓库图标与架构图
├── docs/
│   ├── ARCHITECTURE.md        # 整体设计原则与模块演进边界
│   └── decisions/             # 架构决策记录 (ADR)
├── scripts/
│   └── check.sh               # 本地一键检查脚本
├── src/basalt_agent/          # 核心源码包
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

仓库目前处于**工程基岩就绪（`v0.1.0`）**阶段，刻意留白核心运行时以便按实际思路逐步搭建：

| 阶段 | 聚焦主题 | 关键产出 | 状态 |
| --- | --- | --- | --- |
| 00 | 工程底座与质量门禁 | `src/basalt_agent`、`ruff` + `mypy` + `pytest` + CI | 已完成 |
| 01 | 核心抽象与基础循环 | 待按思路设计（Model / Tool / Loop 契约） | 待启动 |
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
- [协作规范 AGENTS.md](AGENTS.md)
