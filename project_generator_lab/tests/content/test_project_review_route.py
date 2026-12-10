"""Workflow regression checks for late materials, revision review and deliberate demo export."""
import pytest
from project_generator_lab.content import flow
from project_generator_lab.content.models import ContentDraft, Material
from project_generator_lab.content.stages import bundle_revision, bundle_written, next_step
from project_generator_lab.tests.content.test_parts import complete_draft


@pytest.mark.parametrize("assembled", [False, True])
def test_approved_tasks_survive_late_material_and_critics_read_the_new_text(assembled: bool):
    draft = complete_draft()
    if assembled:
        draft.assembled_at = "2026-11-15T15:00:00Z"
    tasks = [t.model_dump() for t in draft.tasks]
    earlier = [m.model_dump() for m in draft.materials]
    draft.materials.append(Material(path="reading.csv", kind="data", purpose="Исходные показания", contains="Ряды",
                                    tasks=[1, 3], content="year,value\n2020,11\n", status="draft"))
    step = next_step(draft)
    assert (step["action"], step["number"], step["button"]) == ("approve_materials", 1, "Согласовать reading.csv")
    assert step["project_review"]
    assert flow.perform(draft, "approve_materials", 1).job is None
    assert [t.model_dump() for t in draft.tasks] == tasks and [m.model_dump() for m in draft.materials[:-1]] == earlier
    assert draft.materials[-1].status == "approved"

    # Reopening and double-clicking the old chip cannot send an approved task back to the writer.
    reopened = ContentDraft.model_validate_json(draft.model_dump_json())
    assert not flow.step_matches(reopened, "approve_materials", 1)
    step = next_step(reopened)
    assert step["action"] == "run_review" and step["project_review"]
    assert ("assemble" in [a["action"] for a in step["alternatives"]]) is (not assembled)
    assert "assemble" not in [a["action"] for a in next_step(reopened, ["Ошибка формата"])["alternatives"]]
    # Current author review restores the normal assembly/exports, independent of material approval.
    assert reopened.review
    reopened.review.digest = reopened.digest()
    assert next_step(reopened)["action"] == (None if assembled else "assemble")


def test_project_review_appears_once_content_exists_even_before_author_review():
    draft = complete_draft()
    draft.review = None
    assert not next_step(None)["project_review"]
    assert next_step(draft)["project_review"]
    draft.tasks.pop()
    assert not next_step(draft)["project_review"]


@pytest.mark.parametrize(("status", "content"), [("planned", "partial"), ("draft", " "), ("approved", "")])
def test_incomplete_material_cannot_be_approved_with_the_batch(status, content):
    draft = complete_draft()
    draft.batch_prepared = True
    draft.materials[0].status = status
    draft.materials[0].content = content
    assert not bundle_written(draft)
    step = next_step(draft)
    assert step["project_review"] and "bundle_revision" not in step


def test_batch_revision_tracks_the_checklist_and_approvals_separately_from_author_review():
    from project_generator_lab.content.render import ensure_checklist

    draft = complete_draft()
    checklist = ensure_checklist(draft)
    before = bundle_revision(draft)
    checklist.disclaimer = "Новая инструкция проверяющему."
    changed = bundle_revision(draft)
    assert changed != before
    draft.tasks[0].status = "draft"
    assert bundle_revision(draft) != changed
