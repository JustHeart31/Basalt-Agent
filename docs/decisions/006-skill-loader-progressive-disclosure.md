# ADR-006: 渐进式技能加载器（SkillLoader）与按需查询工具

- **日期**：2026-12-18
- **状态**：Accepted

## 背景与思路

当 Agent 挂载的领域技能（Skill）增多时，将所有技能的完整说明全部塞入 System Prompt 会迅速消耗上下文窗口并稀释模型注意力。采用渐进式披露（Progressive Disclosure）：
1. 启动时仅在 System Prompt 中注入每个技能的 `skill_id`、`description` 与存储 `path` 作为轻量目录索引。
2. 当模型判断任务命中某项技能时，再按需查询加载完整正文。

## 决策方案

1. **轻量元数据索引与按需读盘（`src/basalt_harness/skills.py`）**：
   - `SkillMetadata` 仅记录 `skill_id`、`description` 与解析后的 `path`，不在内存中缓存正文。
   - `SkillLoader` 支持扫描多个技能目录，兼容 `<dir>/<name>/SKILL.md` 与 `<dir>/<name>.md`（忽略 `README.md`），采用零第三方依赖的简易 `---` frontmatter 解析提取元数据，并拒绝重复 `skill_id`。
   - `render_prompt_section()` 仅输出 `skill_id`、`description` 与 `path` 索引及调用提示，绝不泄漏正文。
   - `load_content(skill_id)` 实时读取磁盘正文并剥离 frontmatter。
2. **专用只读工具 `LoadSkillTool`（`load_skill`）**：
   - 模型通过 `load_skill(skill_id)` 按需加载完整技能文本，带 `max_output_chars`（默认 16,000）截断保护。
3. **主循环与 CLI 集成**：
   - `BasaltAgent` 支持可选 `skill_loader`，初始化时自动把 `render_prompt_section()` 拼接进 `system` 消息（外部直接传入 `messages` 时不改动）。
   - `create_default_tool_handler(..., skill_loader=...)` 传入 `skill_loader` 时自动注册 `LoadSkillTool`；`cli.py` 支持 `--skills-dir` 并默认探测工作区下的 `skills/` 目录。
4. **聊天框 Slash Command 显式触发（`resolve_skill_slash_command`）**：
   - 输入 `/skills` 时本地直接返回可用技能清单，不消耗模型调用；
   - 输入 `/skills <skill_id> [task]` 或 `/<skill_id> [task]` 时直接本地展开对应技能正文并作为任务提示词送入 `BasaltAgent.run()`；
   - 仅当 `/<token>` 精确命中已注册的 `skill_id` 时才触发技能展开，防止 `/home/...` 等绝对路径或普通斜杠文本被误拦截。

## 备选方案与取舍

- **直接复用 `ReadFileTool` 读取提示词里的 `path`**：`ReadFileTool` 受 `workspace` 越界防护约束且默认分页 200 行；若技能存放在工作区外全局目录，模型直接调用 `read_file` 会被拒绝或读不全。引入专用只读 `load_skill(skill_id)` 既保留提示词里的存储地址信息，又能安全稳定地跨目录加载完整技能。
- **引入 `PyYAML` 解析 frontmatter**：为保持零运行时第三方依赖，先使用标准库轻量键值对解析，后续若技能元数据演进为嵌套结构再评估扩展。

## 验证方式

- `tests/unit/test_skills.py`：离线验证目录扫描、frontmatter 解析与回退、索引不包含正文、磁盘实时更新、重复 ID 拦截与 `LoadSkillTool` 跨工作区读取及边界报错。
- `tests/unit/test_agent_loop.py`：离线端到端验证 System Prompt 仅含元数据索引，模型调用 `load_skill` 获取工作区外技能正文后完成任务。
