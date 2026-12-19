# ADR-012 BasaltHarness 的项目命名与兼容性

2026-12-19 · 已采纳

## 背景

项目从单一的智能体主循环扩展到工具调度、上下文管理、运行事件和策略评测。使用 BasaltHarness 作为项目名称，可以区分整个运行框架与其中负责执行任务的 `BasaltAgent` 类。

## 决策

| 使用场景 | 约定 | 依据 |
| --- | --- | --- |
| 项目、仓库与架构图 | `BasaltHarness` | [项目主页](../../README.md) |
| Python 发行包与模块 | 发行包为 `basalt-harness`，导入使用 `basalt_harness` | [包配置](../../pyproject.toml) |
| 命令行 | 保留 `basalt`，模块入口为 `python -m basalt_harness` | [模块入口](../../src/basalt_harness/__main__.py) |
| Python 主循环 | 保留 `BasaltAgent` 和 `run()` | [公开接口](../../src/basalt_harness/__init__.py) |
| 用户配置 | `~/.config/basalt-harness/.env` | [CLI 配置读取](../../src/basalt_harness/cli.py) |
| 模型选择 | 优先使用 `BASALT_HARNESS_MODEL`，兼容 `OPENAI_MODEL` | [模型适配器](../../src/basalt_harness/models/openai_compat.py) |

## 兼容性与迁移

保留终端命令与主循环类名，已有任务脚本可以继续使用相同的调用方式。Python 调用方需要更新导入路径。仓库移动后还需检查虚拟环境、全局命令链接和用户配置文件的位置，具体操作见[迁移指南](../../README.md#从旧版迁移)。

## 验证

在已安装项目的虚拟环境中执行以下命令，确认两个入口都能显示帮助，且主循环类可以导入。整个检查无需请求模型服务。

```bash
basalt --help
python -m basalt_harness --help
python -c "from basalt_harness import BasaltAgent; print(BasaltAgent.__name__)"
```
