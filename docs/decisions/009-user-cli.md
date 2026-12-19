# ADR-009 在任意工作目录启动 basalt

2026-12-18 · 已采纳

## 背景

BasaltHarness 通过 `basalt_harness.cli:main` 注册了 `basalt` 命令，但虚拟环境未激活时，终端通常找不到它。切换目录后，原先依赖当前目录的模型配置也会失效。

## 决策

- `make install-cli` 把已安装的 `.venv/bin/basalt` 链接到 `~/.local/bin/basalt`。重复安装同一入口可安全跳过，遇到其他同名文件时保留原文件并退出。移动仓库后需更新链接。
- 启动时保留当前目录，继续支持 `--cwd`。用户可在 `~/.config/basalt-harness/.env` 中设置 `BASALT_HARNESS_MODEL`、`OPENAI_API_KEY` 和可选的 `OPENAI_BASE_URL`。缺少该文件时沿用启动目录的 `.env`，避免将用户密钥与其他项目的服务地址拼接使用。
- 已有同名环境变量优先。CLI 将读取的配置作为独立快照传给模型，避免把文件中的密钥导出给 Bash 子进程。直接调用 `OpenAICompatModel.from_env()` 时仍使用进程环境。

## 验证

离线测试覆盖配置选择、环境变量优先级与密钥隔离。安装后可在仓库外执行 `basalt`，输入 `/status` 检查工作区，再输入 `exit` 退出。这个过程无需调用模型。
