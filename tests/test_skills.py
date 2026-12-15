
import json

import pytest

from src.tools.skills import (
    SKILL_METADATA,
    load_skill,
    render_skill_catalog,
)


@pytest.mark.parametrize(
    "skill_name",
    [
        "organize_files",
        "index_excerpts",
    ],
)
def test_load_skill(skill_name):
    result = json.loads(
        load_skill.invoke({
            "skill_name": skill_name
        })
    )

    assert result["ok"] is True
    assert result["skill_name"] == skill_name
    assert len(result["instructions"]) > 100

    assert f"name: {skill_name}" in (
        result["instructions"]
    )

    assert "description:" in result["instructions"]


def test_metadata_contains_both_skills():
    catalog = render_skill_catalog()

    assert "organize_files" in catalog
    assert "index_excerpts" in catalog


def test_metadata_does_not_contain_full_instructions():
    catalog = render_skill_catalog()

    assert "# Skill: Organize Files" not in catalog
    assert "# Skill: Index Excerpts" not in catalog


def test_skill_files_exist():
    assert len(SKILL_METADATA) == 2
