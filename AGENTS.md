# BasaltHarness 协作与工程规范

本仓库采用渐进式协作开发。由你提出运行框架的机制与设计思路，再共同完成接口设计、模块实现、离线测试与文档沉淀。

文档中使用 BasaltHarness 指代项目，发行包写作 `basalt-harness`，Python 导入包写作 `basalt_harness`。终端命令为 `basalt`，主循环类为 `BasaltAgent`。

## 工程准则

1. **保持模块解耦**：将核心数据结构/协议、模型适配器、工具实现、执行环境、记忆系统与主控循环拆分开，避免耦合。
2. **严格静态类型**：`src/` 和 `tests/` 下所有新增代码都必须通过 `mypy src tests`（`strict = true`）。
3. **每种机制都配离线单测**：在 `tests/unit/` 中使用确定性的 Fake/Stub 验证主循环行为、异常处理与边界条件（不依赖网络和真实 API Key）。需要外部服务的测试用 `@pytest.mark.integration` 隔离在 `tests/integration/`。
4. **中文注释与决策沉淀**：源码注释、docstring 与文档统一使用清晰简洁的中文；引入新机制或调整核心边界时，同步在 `docs/decisions/` 补充 ADR 记录并更新 `docs/ARCHITECTURE.md`。
5. **收尾前运行全套门禁**：
   ```bash
   ./scripts/check.sh
   ```
   （或 `make check`）。
6. **提交前先保留待检状态**：完成修改并通过检查后，默认先保留工作区未提交状态（不主动 `git commit` / `git push`），等待检查确认后再提交。
7. **密钥安全**：严禁提交 `.env`、API Key 或运行轨迹日志。
