"""渐进式技能加载器（SkillLoader）与按需读取工具（LoadSkillTool）。"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeAlias

from basalt_harness.types import ToolSchema

SlashSkillAction: TypeAlias = Literal["passthrough", "local_reply", "run_prompt"]

_LOAD_SKILL_SCHEMA = ToolSchema(
    name="load_skill",
    description=(
        "Load the full instructions of a skill by its skill_id when the task matches "
        "one of the available skills listed in the system prompt."
    ),
    parameters={
        "type": "object",
        "properties": {
            "skill_id": {
                "type": "string",
                "description": "The identifier of the skill to load.",
            },
        },
        "required": ["skill_id"],
        "additionalProperties": False,
    },
)


def _truncate(text: str, max_chars: int) -> str:
    """超过字符上限时保留首尾片段，避免超大技能文档撑爆上下文。"""
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    head = max_chars // 2
    tail = max_chars - head
    return f"{text[:head]}\n... [truncated {omitted} chars] ...\n{text[-tail:]}"


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """解析可选的简易 `---` frontmatter 元数据块，返回 `(元数据字典, 正文)`。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, normalized

    end_index: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_index = idx
            break
    if end_index is None:
        return {}, normalized

    meta: dict[str, str] = {}
    for raw_line in lines[1:end_index]:
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        cleaned_key = key.strip().lower()
        cleaned_val = value.strip().strip("'\"")
        if cleaned_key:
            meta[cleaned_key] = cleaned_val

    body = "\n".join(lines[end_index + 1 :]).lstrip("\n")
    return meta, body


def _fallback_description(body: str, file_path: Path) -> str:
    """当 frontmatter 缺少 description 时，回退提取正文首个非空行。"""
    for raw_line in body.splitlines():
        cleaned = raw_line.strip().lstrip("#").strip()
        if cleaned:
            return cleaned[:160]
    return f"Skill loaded from {file_path.name}"


def _extract_metadata(file_path: Path, *, default_id: str) -> "SkillMetadata":
    """从技能 Markdown 文件提取轻量索引元数据，不缓存正文内容。"""
    raw_text = file_path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw_text)

    skill_id = (meta.get("id") or meta.get("skill_id") or meta.get("name") or default_id).strip()
    if not skill_id:
        raise ValueError(f"Skill in '{file_path}' must define a non-empty skill_id.")

    description = meta.get("description", "").strip() or _fallback_description(body, file_path)
    return SkillMetadata(
        skill_id=skill_id,
        description=description,
        path=file_path.expanduser().resolve(),
    )


@dataclass(frozen=True, slots=True)
class SkillMetadata:
    """注入到 System Prompt 的轻量技能索引条目。"""

    skill_id: str
    description: str
    path: Path


@dataclass(frozen=True, slots=True)
class SlashSkillResolution:
    """解析用户输入中的 `/skills` 或 `/<skill_id>` 指令后的结果。"""

    action: SlashSkillAction
    text: str
    skill_id: str | None = None
    is_error: bool = False


class SkillLoader:
    """扫描并索引可用技能元数据，并在需要时按需从磁盘读取完整正文。"""

    def __init__(
        self,
        directories: Sequence[Path | str] = (),
        *,
        skills: Sequence[SkillMetadata] = (),
    ) -> None:
        self._directories: tuple[Path, ...] = tuple(
            Path(directory).expanduser().resolve() for directory in directories
        )
        self._manual_skills: dict[str, SkillMetadata] = {}
        self._skills: dict[str, SkillMetadata] = {}

        for skill in skills:
            self.register(skill)
        self.refresh()

    def register(self, skill: SkillMetadata) -> None:
        """手动注册单条技能元数据；拒绝空或重复的 skill_id。"""
        skill_id = skill.skill_id.strip()
        if not skill_id:
            raise ValueError("skill_id must be non-empty")
        if skill_id in self._manual_skills or skill_id in self._skills:
            raise ValueError(f"Duplicate skill_id: '{skill_id}'")
        normalized = SkillMetadata(
            skill_id=skill_id,
            description=skill.description.strip(),
            path=skill.path.expanduser().resolve(),
        )
        self._manual_skills[skill_id] = normalized
        self._skills[skill_id] = normalized

    def refresh(self) -> tuple[SkillMetadata, ...]:
        """重新扫描已配置的技能目录，重建轻量元数据索引。"""
        discovered: dict[str, SkillMetadata] = dict(self._manual_skills)

        for directory in self._directories:
            if not directory.is_dir():
                continue
            for entry in sorted(directory.iterdir(), key=lambda p: p.name):
                candidate: Path | None = None
                default_id = ""
                if entry.is_dir():
                    skill_file = entry / "SKILL.md"
                    if skill_file.is_file():
                        candidate = skill_file
                        default_id = entry.name
                elif (
                    entry.is_file()
                    and entry.suffix.lower() == ".md"
                    and entry.name.lower() != "readme.md"
                ):
                    candidate = entry
                    default_id = entry.stem

                if candidate is None:
                    continue
                meta = _extract_metadata(candidate, default_id=default_id)
                if meta.skill_id in discovered:
                    raise ValueError(f"Duplicate skill_id: '{meta.skill_id}'")
                discovered[meta.skill_id] = meta

        self._skills = discovered
        return tuple(self._skills.values())

    def list_skills(self) -> tuple[SkillMetadata, ...]:
        """返回当前所有已索引技能的只读元组。"""
        return tuple(self._skills.values())

    def get(self, skill_id: str) -> SkillMetadata | None:
        """按 skill_id 查找技能元数据。"""
        return self._skills.get(skill_id)

    def load_content(self, skill_id: str) -> str:
        """按 skill_id 实时从磁盘读取完整技能正文（剥离 frontmatter 头）。"""
        meta = self._skills.get(skill_id)
        if meta is None:
            raise KeyError(skill_id)

        raw_text = meta.path.read_text(encoding="utf-8")
        _, body = _parse_frontmatter(raw_text)
        content = body.strip() or raw_text.strip()
        return f"skill_id: {meta.skill_id}\npath: {meta.path}\n\n{content}"

    def render_prompt_section(self) -> str:
        """渲染注入 System Prompt 的轻量索引块，仅暴露 id、描述与存储路径。"""
        if not self._skills:
            return ""

        lines = [
            "## Available Skills",
            "Only skill metadata is shown below. When a task matches a skill, "
            "call `load_skill` with its `skill_id` to read the full instructions.",
        ]
        for meta in self._skills.values():
            lines.append(f"- `{meta.skill_id}`: {meta.description} (path: {meta.path})")
        return "\n".join(lines)

    def format_skill_list(self) -> str:
        """格式化输出供聊天框 `/skills` 本地展示的技能清单。"""
        if not self._skills:
            return "No skills available."

        lines = [f"Available skills ({len(self._skills)}):"]
        for meta in self._skills.values():
            lines.append(f"- {meta.skill_id}: {meta.description} ({meta.path})")
        lines.append("Usage: /<skill_id> [task] or /skills <skill_id> [task]")
        return "\n".join(lines)


@dataclass(slots=True)
class LoadSkillTool:
    """按 skill_id 渐进式加载完整技能说明的只读工具。"""

    loader: SkillLoader
    max_output_chars: int = 16_000
    _schema: ToolSchema = field(default=_LOAD_SKILL_SCHEMA, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.max_output_chars <= 0:
            raise ValueError("max_output_chars must be positive")

    @property
    def schema(self) -> ToolSchema:
        """返回 load_skill 工具的 Schema 定义。"""
        return self._schema

    def execute(self, arguments: dict[str, Any]) -> str:
        """按传入的 skill_id 读取并返回完整技能内容。"""
        raw_id = arguments.get("skill_id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            return "Error: 'skill_id' must be a non-empty string."

        skill_id = raw_id.strip()
        try:
            content = self.loader.load_content(skill_id)
        except KeyError:
            available = ", ".join(s.skill_id for s in self.loader.list_skills()) or "(none)"
            return f"Error: unknown skill '{skill_id}'. Available skills: {available}."
        except (OSError, UnicodeDecodeError) as exc:
            return f"Error loading skill '{skill_id}': {exc}"

        return _truncate(content, self.max_output_chars)


def _expand_skill_prompt(loader: SkillLoader, skill_id: str, task: str) -> SlashSkillResolution:
    """从磁盘加载完整技能正文，拼装为直接发给模型的任务指令。"""
    try:
        content = loader.load_content(skill_id)
    except (OSError, UnicodeDecodeError) as exc:
        return SlashSkillResolution(
            action="local_reply",
            text=f"Error loading skill '{skill_id}': {exc}",
            skill_id=skill_id,
            is_error=True,
        )

    if task:
        prompt = (
            f'<skill id="{skill_id}">\n{content}\n</skill>\n\n'
            f"Follow the skill instructions above to complete the user request:\n{task}"
        )
    else:
        prompt = (
            f'<skill id="{skill_id}">\n{content}\n</skill>\n\n'
            "Follow the skill instructions above to proceed."
        )
    return SlashSkillResolution(action="run_prompt", text=prompt, skill_id=skill_id)


def resolve_skill_slash_command(
    user_input: str,
    loader: SkillLoader | None,
) -> SlashSkillResolution:
    """解析聊天框中的 `/skills`、`/skills <id>` 与 `/<id>` 技能调用指令。

    未命中已注册技能的 `/...` 文本（如 `/home/user/a.py`）保持原样透传。
    """
    stripped = user_input.strip()
    if not stripped.startswith("/"):
        return SlashSkillResolution(action="passthrough", text=user_input)

    parts = stripped.split(maxsplit=1)
    command = parts[0]
    rest = parts[1].strip() if len(parts) > 1 else ""

    if command == "/skills":
        if not rest:
            text = loader.format_skill_list() if loader is not None else "No skills available."
            return SlashSkillResolution(action="local_reply", text=text)

        arg_parts = rest.split(maxsplit=1)
        skill_id = arg_parts[0]
        task = arg_parts[1].strip() if len(arg_parts) > 1 else ""
        if loader is None:
            return SlashSkillResolution(
                action="local_reply",
                text="Error: no skills are configured.",
                is_error=True,
            )
        if loader.get(skill_id) is None:
            available = ", ".join(s.skill_id for s in loader.list_skills()) or "(none)"
            return SlashSkillResolution(
                action="local_reply",
                text=f"Error: unknown skill '{skill_id}'. Available skills: {available}.",
                is_error=True,
            )
        return _expand_skill_prompt(loader, skill_id, task)

    candidate = command[1:]
    if (
        candidate
        and "/" not in candidate
        and loader is not None
        and loader.get(candidate) is not None
    ):
        return _expand_skill_prompt(loader, candidate, rest)

    return SlashSkillResolution(action="passthrough", text=user_input)
