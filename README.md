<div align="center">
  <p><img src="assets/logo.png" width="210" alt="BasaltHarness" /></p>
  <h1>BasaltHarness</h1>
  <p><strong>用 Python 从零构建智能体运行框架（Agent Harness）</strong></p>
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

**BasaltHarness** 是一个用 Python 标准库实现的智能体运行框架。模型决定下一步要做什么，框架负责组装上下文、执行工具、检查权限与停止条件，并把每轮执行情况展示在终端。你可以直接使用 CLI，也可以在 Python 中替换模型、工具和上下文策略。

![BasaltHarness 运行流程，主循环将上下文发送给模型，经 Hook 检查后调度工具，再把执行结果写回上下文](assets/architecture.svg)

## 设计理念

- **分离决策与执行**。模型提出工具请求，运行框架按顺序调度工具，并通过 Hook 检查请求、处理输出和控制任务结束。
- **管理模型输入**。`ContextManager` 为每轮请求构建消息列表。CLI 默认启用四步压缩，长任务可将部分历史归档到工作区的 `.transcripts/`。
- **保持组件可替换**。主循环依赖 `Model` 和 `Tool` 协议，终端通过事件订阅运行进度。
- **离线验证**。使用脚本化模型测试执行路径，用[上下文评测](evals/context_comparison/)比较策略，并在[架构决策记录](docs/decisions/)中保留设计取舍。

## 快速开始

需要 Python 3.11+。以下命令适用于 Linux 和 macOS。

```bash
git clone https://github.com/JustHeart31/BasaltHarness.git
cd BasaltHarness
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp -n .env.example .env
```

在 `.env` 中填写 `OPENAI_API_KEY` 和 `BASALT_HARNESS_MODEL`。使用其他 OpenAI 兼容服务时，再设置 `OPENAI_BASE_URL`。在已激活的虚拟环境中输入 `basalt` 进入交互模式，或直接传入单次任务。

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

已导出的同名环境变量优先。CLI 使用 `~/.config/basalt-harness/.env`，没有用户配置时才读取启动目录的 `.env`。两个文件不会混用。也可以用 `python -m basalt_harness` 启动同一个 CLI。

### 从旧版迁移

项目和仓库名称统一为 **BasaltHarness**。发行包名为 `basalt-harness`，Python 导入名为 `basalt_harness`。命令 `basalt` 和主循环类 `BasaltAgent` 保持不变。

1. 在新仓库目录重新执行可编辑安装。若仓库移动后虚拟环境中的脚本仍指向旧路径，请在新路径创建虚拟环境并重新安装。
2. 将 Python 导入改为 `from basalt_harness import BasaltAgent` 等新路径，将模型配置改为 `BASALT_HARNESS_MODEL`。已有的 `OPENAI_MODEL` 也可用作备用配置。
3. 使用全局命令时，检查 `~/.local/bin/basalt` 和 `~/.config/basalt-harness/.env` 的链接目标。迁移时保留已有密钥，避免用示例文件覆盖配置。

### 查看运行统计

终端中每个 `Step` 表示主循环的一轮模型请求。同一轮可以请求多个工具。下面的任务共两轮，第一轮请求读取两个文件，第二轮根据文件内容回答。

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

### 在 Python 中使用

以下示例直接组装主循环和 Bash 工具。`OpenAICompatModel.from_env()` 从进程环境读取配置，运行前请导出模型名、密钥和所需的服务地址。

```python
from basalt_harness import BasaltAgent, BashTool, OpenAICompatModel

agent = BasaltAgent(
    model=OpenAICompatModel.from_env(),
    tools=[BashTool()],
)
result = agent.run("列出当前目录的文件")
print(result.content)
```

## 项目结构

```text
BasaltHarness/
├── src/basalt_harness/        # Python 包
│   ├── __init__.py            # 公开 API
│   ├── __main__.py            # python -m basalt_harness
│   ├── cli.py                 # 命令行入口与组件组装
│   ├── agent.py               # BasaltAgent 主循环
│   ├── protocols.py           # Model / Tool 协议
│   ├── types.py               # 消息、工具调用和任务结果
│   ├── models/                # OpenAI 兼容适配器
│   ├── tools/                 # 工具注册、调度、Bash 和文件操作
│   ├── hooks.py               # 工具执行前后与停止检查
│   ├── todo.py                # 任务清单与完成检查
│   ├── skills.py              # 技能发现与按需加载
│   ├── context.py             # 活跃上下文与模型输入
│   ├── compaction.py          # 四步渐进式压缩
│   ├── memory/                # 双阈值压缩、CLM 与评测指标
│   ├── events.py              # 运行事件
│   └── display.py             # 终端展示
├── evals/context_comparison/  # 上下文策略对比评测
├── tests/                     # 离线单元测试与集成测试目录
├── docs/                      # 架构指南与决策记录
├── assets/                    # 标志与架构图
├── .github/workflows/ci.yml   # 持续集成
├── scripts/check.sh           # 本地质量检查
├── .env.example               # 模型配置模板
├── AGENTS.md                  # 协作规范
├── LICENSE                    # MIT License
├── Makefile                   # 开发与安装命令
└── pyproject.toml             # 发行包、命令入口与工具配置
```

## 机制演进

| 运行机制 | 当前实现 | 使用方式 |
| --- | --- | --- |
| 主循环与工具 | 模型适配、Bash、文件读写、任务清单与 Hook | CLI 默认组装 |
| 技能 | 启动时加载索引，按需读取技能正文 | 在工作区添加 `skills/` 或指定 `--skills-dir` |
| 上下文管理 | 工具结果转存、历史裁剪、旧结果折叠、摘要压缩 | CLI 默认启用，Python 调用可注入 `ContextCompactor` |
| 策略实验 | 无压缩基线、双阈值压缩、文件化上下文（CLM） | 通过评测入口比较三种策略 |

在仓库根目录运行离线评测，无需模型密钥。离线模式使用预设响应验证执行过程，真实模型评测需显式选择 `--mode live` 并配置服务。

```bash
python -m evals.context_comparison.run --mode offline
```

## 质量门禁

在仓库根目录运行 `./scripts/check.sh` 或 `make check` 进行全套检查。

| 检查项 | 命令 | 说明 |
| --- | --- | --- |
| 代码规范 | `make lint` | 运行 `ruff check .` |
| 代码格式 | `make format-check` | 运行 `ruff format --check .` |
| 类型检查 | `make typecheck` | 运行 `mypy src tests`（严格模式） |
| 单元测试 | `make test` | 运行 `pytest -v -m "not integration"` |
| 全量门禁 | `make check` | 依次执行以上全部检查 |

## 相关文档

- [架构文档索引与运行时序图（ARC）](docs/ARC.md)
- [架构与演进指南](docs/ARCHITECTURE.md)
- [BasaltHarness 命名与兼容性决策](docs/decisions/012-harness-naming.md)
- [ADR-001：仓库工程基础与质量门禁](docs/decisions/001-repo-foundation.md)
- [主循环与 Bash 工具契约](docs/decisions/002-minimal-agent-loop.md)
- [用户级 CLI 配置](docs/decisions/009-user-cli.md)
- [上下文管理接口](docs/decisions/010-context-manager-skeleton.md)
- [CLI 默认的四步压缩](docs/decisions/011-four-step-context-compaction.md)
- [双阈值压缩与 CLM 对比评测](docs/decisions/011-context-compaction-and-clm.md)
- [协作规范 AGENTS.md](AGENTS.md)
