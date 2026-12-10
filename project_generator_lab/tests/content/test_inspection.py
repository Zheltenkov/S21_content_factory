"""The two validators share the same evidence text without importing each other's HTTP layer."""

import subprocess
import sys
from pathlib import Path

from project_generator_lab.content.inspection import fields
from project_generator_lab.engagement import repair_guard
from project_generator_lab.tests.content.test_parts import complete_draft


def test_content_projection_preserves_text_and_excludes_approval_metadata():
    draft = complete_draft()
    snapshot = draft.model_dump_json()
    task = fields(draft, "task:1")
    assert task["steps"] == "Сделай шаг задания 1\nСохрани src/task1.md"
    assert task["result"] == "src/task1.md"
    assert "status" not in task and "rationale" not in task
    assert fields(draft, "material:team.csv")["content"] == "role,person\nCEO,Петя\n"
    assert fields(draft, "topic:1")["text"] == draft.theory.topics[0].text
    assert fields(draft, "summary")["title"] == "Проект"
    assert fields(draft, "frame")["instruction"] == "Обязательно: таблицы."
    assert "status" not in fields(draft, "theory")
    for part in ("task:99", "material:missing.md", "topic:99", "checklist", "handoff", "style"):
        assert fields(draft, part) == {}
    assert draft.model_dump_json() == snapshot
    # Older guard callers receive the same projection, with no wrapper or second implementation.
    assert repair_guard.fields is fields


def test_requirements_proposals_import_without_loading_engagement():
    root = Path(__file__).resolve().parents[3]
    code = (
        "import sys; import project_generator_lab.evaluation.proposals; "
        "assert not any(name == 'project_generator_lab.engagement' "
        "or name.startswith('project_generator_lab.engagement.') for name in sys.modules)"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
