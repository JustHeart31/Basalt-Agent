"""SkillLoader 渐进式披露与 LoadSkillTool 的离线单元测试。"""

from pathlib import Path

import pytest

from basalt_harness import (
    LoadSkillTool,
    SkillLoader,
    SkillMetadata,
    resolve_skill_slash_command,
)


def test_skill_loader_scans_directories_parses_frontmatter_and_renders_index(
    tmp_path: Path,
) -> None:
    """应扫描 SKILL.md 与顶层 .md、跳过 README，且提示词仅含 id/描述/路径。"""
    dir_a = tmp_path / "skills_a"
    dir_b = tmp_path / "skills_b"
    missing_dir = tmp_path / "missing_skills"
    dir_a.mkdir()
    dir_b.mkdir()

    # 子目录形式：带完整 frontmatter
    review_dir = dir_a / "review-dir"
    review_dir.mkdir()
    review_file = review_dir / "SKILL.md"
    review_file.write_text(
        "---\n"
        "id: code-review\n"
        'description: "审查代码改动并输出问题清单"\n'
        "---\n"
        "# Detailed Steps\n"
        "SECRET_INSTRUCTION_DO_NOT_PUT_IN_SYSTEM_PROMPT\n",
        encoding="utf-8",
    )

    # 应忽略目录内的 README.md
    (dir_a / "README.md").write_text("# Skills Index\n", encoding="utf-8")

    # 顶层 .md 形式：无 frontmatter 时回退文件名与首行正文
    deploy_file = dir_b / "deploy-guide.md"
    deploy_file.write_text(
        "# 发布检查流程\n\nSECRET_DEPLOY_STEP_2\n",
        encoding="utf-8",
    )

    loader = SkillLoader(directories=[dir_a, missing_dir, dir_b])

    listed = loader.list_skills()
    assert [s.skill_id for s in listed] == ["code-review", "deploy-guide"]
    assert listed[0].description == "审查代码改动并输出问题清单"
    assert listed[0].path == review_file.resolve()
    assert listed[1].description == "发布检查流程"
    assert listed[1].path == deploy_file.resolve()

    prompt_section = loader.render_prompt_section()
    assert "code-review" in prompt_section
    assert "审查代码改动并输出问题清单" in prompt_section
    assert str(review_file.resolve()) in prompt_section
    assert "deploy-guide" in prompt_section
    assert str(deploy_file.resolve()) in prompt_section
    # 核心渐进式披露验证：正文绝不能出现在 System Prompt 索引段中
    assert "SECRET_INSTRUCTION_DO_NOT_PUT_IN_SYSTEM_PROMPT" not in prompt_section
    assert "SECRET_DEPLOY_STEP_2" not in prompt_section

    empty_loader = SkillLoader(directories=[missing_dir])
    assert empty_loader.render_prompt_section() == ""


def test_skill_loader_rejects_duplicates_and_loads_latest_content(tmp_path: Path) -> None:
    """应拒绝空或重复 skill_id，且 load_content 实时读取磁盘最新正文。"""
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    note_file = skills_dir / "alpha.md"
    note_file.write_text(
        "---\nname: alpha\ndescription: alpha skill\n---\ninitial body v1\n",
        encoding="utf-8",
    )

    loader = SkillLoader(directories=[skills_dir])
    first_read = loader.load_content("alpha")
    assert "skill_id: alpha" in first_read
    assert "initial body v1" in first_read
    assert "description: alpha skill" not in first_read

    # 磁盘文件更新后应直接读到最新正文
    note_file.write_text(
        "---\nname: alpha\ndescription: alpha skill\n---\nupdated body v2\n",
        encoding="utf-8",
    )
    second_read = loader.load_content("alpha")
    assert "updated body v2" in second_read

    with pytest.raises(KeyError):
        loader.load_content("unknown")

    with pytest.raises(ValueError, match="non-empty"):
        SkillLoader(skills=[SkillMetadata(skill_id="   ", description="bad", path=note_file)])

    dup_file = skills_dir / "dup.md"
    dup_file.write_text("---\nid: alpha\ndescription: dup\n---\nbody\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate skill_id"):
        loader.refresh()


def test_load_skill_tool_reads_outside_workspace_and_validates(tmp_path: Path) -> None:
    """LoadSkillTool 应可读取工作区外技能，正确处理参数错误、缺失与截断。"""
    outside_skills = tmp_path / "global_skills"
    outside_skills.mkdir()
    skill_path = outside_skills / "big.md"
    skill_path.write_text(
        "---\nid: big-skill\ndescription: big\n---\n" + ("x" * 200),
        encoding="utf-8",
    )

    loader = SkillLoader(directories=[outside_skills])
    tool = LoadSkillTool(loader=loader, max_output_chars=120)

    loaded = tool.execute({"skill_id": "big-skill"})
    assert "skill_id: big-skill" in loaded
    assert "truncated" in loaded

    unknown = tool.execute({"skill_id": "missing"})
    assert "unknown skill 'missing'" in unknown
    assert "big-skill" in unknown

    assert "'skill_id' must be a non-empty string" in tool.execute({})
    assert "'skill_id' must be a non-empty string" in tool.execute({"skill_id": "   "})

    with pytest.raises(ValueError, match="max_output_chars"):
        LoadSkillTool(loader=loader, max_output_chars=0)


def test_resolve_skill_slash_command_lists_expands_and_avoids_path_collision(
    tmp_path: Path,
) -> None:
    """应支持 /skills 列表、/skills <id> 与 /<id> 展开，且不误伤文件路径。"""
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    skill_file = skills_dir / "code-review.md"
    skill_file.write_text(
        "---\nid: code-review\ndescription: 审查当前代码改动\n---\n1. Run git diff\n2. Check tests\n",
        encoding="utf-8",
    )
    loader = SkillLoader(directories=[skills_dir])

    # /skills 本地列出清单
    listing = resolve_skill_slash_command("/skills", loader)
    assert listing.action == "local_reply"
    assert not listing.is_error
    assert "Available skills (1):" in listing.text
    assert "code-review: 审查当前代码改动" in listing.text

    # 空 loader 与 None
    assert resolve_skill_slash_command("/skills", None).text == "No skills available."
    assert resolve_skill_slash_command("/skills", SkillLoader()).text == "No skills available."

    # /skills <id> [task] 与 /<id> [task] 展开正文
    via_skills = resolve_skill_slash_command("/skills code-review inspect src/agent.py", loader)
    assert via_skills.action == "run_prompt"
    assert via_skills.skill_id == "code-review"
    assert "1. Run git diff" in via_skills.text
    assert "inspect src/agent.py" in via_skills.text

    via_direct = resolve_skill_slash_command("/code-review", loader)
    assert via_direct.action == "run_prompt"
    assert via_direct.skill_id == "code-review"
    assert "2. Check tests" in via_direct.text
    assert "Follow the skill instructions above to proceed." in via_direct.text

    # /skills <未知id> 返回明确本地错误
    unknown_explicit = resolve_skill_slash_command("/skills nope", loader)
    assert unknown_explicit.action == "local_reply"
    assert unknown_explicit.is_error
    assert "unknown skill 'nope'" in unknown_explicit.text
    assert "code-review" in unknown_explicit.text

    assert resolve_skill_slash_command("/skills any", None).is_error

    # 文件路径与普通输入不被误判为 skill slash command
    path_msg = "/home/liangjunhao/test.py 帮我看看这个文件"
    assert resolve_skill_slash_command(path_msg, loader).action == "passthrough"
    assert resolve_skill_slash_command(path_msg, loader).text == path_msg
    assert resolve_skill_slash_command("/unknown-cmd hi", loader).action == "passthrough"
    assert resolve_skill_slash_command("normal prompt", loader).action == "passthrough"

    # 技能文件被删除时返回可读的本地错误
    skill_file.unlink()
    missing_file_res = resolve_skill_slash_command("/code-review check", loader)
    assert missing_file_res.action == "local_reply"
    assert missing_file_res.is_error
    assert "Error loading skill 'code-review'" in missing_file_res.text
