# ADR-001: 仓库工程基础与质量门禁

- **日期**：2026-12-17
- **状态**：Accepted

## 背景与思路

参考 `mini-agent` 和 `mini-swe-agent` 等实现，BasaltHarness 从最小主循环开始构建智能体运行框架。每次引入新机制时，先明确接口契约，再实现模块并通过自动化测试验证。

## 决策方案

1. 发行包名为 `basalt-harness`，采用标准 Python `src/` 包结构（`src/basalt_harness/`），使用 `pyproject.toml` 统一管理依赖与工具规则，支持可编辑安装（`pip install -e ".[dev]"`）。
2. 建立统一质量门禁 `./scripts/check.sh` 与 `Makefile`（`make check`）：
   - `ruff check .`：静态代码检查
   - `ruff format --check .`：代码格式一致性检查
   - `mypy src tests`：严格静态类型检查（`strict = true`）
   - `pytest -v -m "not integration"`：离线单元测试
3. 测试分为 `tests/unit/`（默认离线必跑）与 `tests/integration/`（需外部 API 或环境的测试，通过 `@pytest.mark.integration` 隔离）。
4. 使用 `docs/decisions/` 记录关键架构与机制决策（ADR），保持每一步机制引入都有清晰上下文。

## 备选方案与取舍

- **直接平铺 `src/*.py`**：短期更省事，但不利于后续拆分多种机制与打包导入，因此采用 `src/basalt_harness/` 标准包结构。
- **预先写入完整运行框架模板**：会提前锁定架构假设，不利于从零按自己思路学习搭建，因此仅建立最小可验证骨架与文档模板。

## 验证方式

执行 `./scripts/check.sh`（或 `make check`）全部通过。
