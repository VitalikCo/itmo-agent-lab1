
from __future__ import annotations

import json

from pathlib import Path
from typing import Literal

from langchain_core.tools import tool


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILLS_ROOT = PROJECT_ROOT / "skills"

MAX_SKILL_SIZE = 32 * 1024


# Only metadata is available before a skill is loaded.
SKILL_METADATA = {
    "organize_files": {
        "description": (
            "Inspect, classify, organize and move files "
            "between input and data; update the document catalog."
        )
    },
    "index_excerpts": {
        "description": (
            "Select source excerpts, index and search them "
            "through Elasticsearch MCP, and synchronize metadata."
        )
    },
}


def render_skill_catalog() -> str:
    """Render metadata without loading full skill instructions."""

    lines = [
        "AVAILABLE SKILLS",
        "Full skill instructions are loaded on demand.",
    ]

    for name, metadata in SKILL_METADATA.items():
        lines.append(
            f"- {name}: {metadata['description']}"
        )

    lines.append(
        "Use load_skill before executing a procedure "
        "covered by a skill."
    )

    return "\n".join(lines)


@tool("load_skill")
def load_skill(
    skill_name: Literal[
        "organize_files",
        "index_excerpts",
    ],
) -> str:
    """
    Load the complete instructions of one skill.

    Call this tool only when the current task requires
    the corresponding specialized procedure.
    """

    if skill_name not in SKILL_METADATA:
        return json.dumps(
            {
                "ok": False,
                "error": "UNKNOWN_SKILL",
            },
            ensure_ascii=False,
        )

    try:
        skill_path = (
            SKILLS_ROOT / skill_name / "SKILL.md"
        )

        resolved_path = skill_path.resolve(strict=True)

        if not resolved_path.is_relative_to(
            SKILLS_ROOT.resolve()
        ):
            raise PermissionError(
                "Skill path escaped skills directory"
            )

        if not resolved_path.is_file():
            raise ValueError(
                "Skill path is not a regular file"
            )

        raw = resolved_path.read_bytes()

        if len(raw) > MAX_SKILL_SIZE:
            raise ValueError(
                "Skill file exceeds maximum allowed size"
            )

        content = raw.decode("utf-8")

        if not content.strip():
            raise ValueError("Skill file is empty")

        expected_name = f"name: {skill_name}"

        if expected_name not in content.splitlines():
            raise ValueError(
                "Skill metadata name does not match filename"
            )

        return json.dumps(
            {
                "ok": True,
                "skill_name": skill_name,
                "instructions": content,
            },
            ensure_ascii=False,
        )

    except FileNotFoundError:
        return json.dumps(
            {
                "ok": False,
                "error": "SKILL_NOT_FOUND",
                "skill_name": skill_name,
            },
            ensure_ascii=False,
        )

    except Exception as exc:
        return json.dumps(
            {
                "ok": False,
                "error": type(exc).__name__,
                "message": str(exc),
            },
            ensure_ascii=False,
        )
