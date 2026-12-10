from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1] / "skills"
NOVEL_SKILLS = {
    "architect": "novel-architect",
    "writer": "novel-writer",
    "editor": "novel-editor",
    "arbiter": "novel-arbiter",
}


def load_skill(name):
    path = SKILL_ROOT / name / "SKILL.md"
    header, metadata, remainder = path.read_text(encoding="utf-8").partition("\n---\n")
    if not metadata or f"name: {name}" not in header.splitlines() or not remainder.strip():
        raise ValueError(f"Skill 文件缺少名称或正文：{name}")
    return remainder.strip()


def novel_skills():
    return {role: load_skill(name) for role, name in NOVEL_SKILLS.items()}
