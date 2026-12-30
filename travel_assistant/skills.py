"""Skill index and loader. A skill is guidance only: it cannot add or approve tools."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent / "skills"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    text: str


def load_skills(folder: Path = SKILLS_DIR) -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    for path in sorted(folder.glob("*/SKILL.md")):
        _, header, body = path.read_text(encoding="utf-8").split("---", 2)
        fields = dict(line.split(":", 1) for line in header.strip().splitlines())
        name = fields["name"].strip()
        skills[name] = Skill(name, fields["description"].strip(), body.strip())
    return skills
