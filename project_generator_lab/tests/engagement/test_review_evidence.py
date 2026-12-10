"""Explicit preparation inputs stay available, and unknown preparation never becomes a defect."""
import asyncio

from project_generator_lab.content import store as content_store
from project_generator_lab.engagement import engine
from project_generator_lab.evaluation import engine as core_engine
from project_generator_lab.evaluation import store as core_store
from project_generator_lab.evaluation.inputs import contract
from project_generator_lab.evaluation.models import Context
from project_generator_lab.evaluation.policy import presentation, summary
from project_generator_lab.evaluation.snapshot import build
from project_generator_lab.tests.engagement.test_engagement import Reviewer


def test_preparation_contains_both_declared_level_and_specific_skills(draft):
    draft.handoff.start_level = "Начальный уровень"
    draft.handoff.start_skills = "Умеет читать CSV и выполнять базовый SQL"
    inputs = contract(build(draft, Context(full_sources=True)))
    assert inputs is not None and inputs.prerequisites.available
    assert inputs.prerequisites.state == "confirmed"
    assert draft.handoff.start_level in inputs.prerequisites.value
    assert draft.handoff.start_skills in inputs.prerequisites.value
    assert inputs.prerequisites.sources == ["handoff"]


def test_specific_skills_are_known_even_without_a_general_level(draft):
    draft.handoff.start_level = ""
    draft.handoff.start_skills = "Умеет читать CSV"
    inputs = contract(build(draft, Context(full_sources=True)))
    assert inputs is not None and inputs.prerequisites.available
    assert inputs.prerequisites.value == "Умеет читать CSV"
    assert inputs.prerequisites.sources == ["handoff"]


def test_e4_requests_preparation_when_only_audience_is_known(draft):
    draft.handoff.audience = "Начинающие аналитики"
    draft.handoff.start_level = ""
    draft.handoff.start_skills = ""
    snapshot = build(draft, Context(full_sources=True))
    inputs = contract(snapshot)
    assert inputs is not None and inputs.audience.available
    assert not inputs.prerequisites.available and inputs.prerequisites.value == ""
    report = engine.initial(draft.id, draft.owner_id, snapshot, "test-reviewer")
    # The model attempts a risk with a real quote. Missing preparation is still a question for the methodologist.
    asyncio.run(engine.run(report, Reviewer(risk=True)))
    result = next(v for v in report.verdicts if v.criterion == "E4")
    assert result.state == "no_data" and result.suggestion
    assert next(v for v in report.verdicts if v.criterion == "E2").state == "risk"


def test_unknown_preparation_diagnostics_do_not_change_core_policy_or_saved_content(draft):
    draft.handoff.start_level = ""
    draft.handoff.start_skills = ""
    content_store.save(draft)
    snapshot = build(draft, Context(full_sources=True, curriculum_available=True))
    core = core_engine.initial(draft, snapshot, "test-reviewer", True)
    core_store.save(core)
    before = core.model_dump_json()
    recommendation = summary(core)
    source = content_store.path(draft.id).read_bytes()
    report = engine.initial(draft.id, draft.owner_id, snapshot, "test-reviewer")
    asyncio.run(engine.run(report, Reviewer(risk=True)))
    saved = core_store.latest(draft.id)
    assert saved is not None and saved.model_dump_json() == before
    assert summary(saved) == recommendation
    assert content_store.path(draft.id).read_bytes() == source
    displayed = presentation(saved)
    assert len(displayed.profile.criteria) == 56
    assert len([v for v in displayed.verdicts if v.criterion <= 40]) == 40
    expert = [v for v in displayed.verdicts if v.criterion > 40]
    assert len(expert) == 16 and all(v.mark is None for v in expert)
    assert not any(c.blocker for c in displayed.profile.criteria if c.number > 40)
    assert summary(displayed)["score"] is None
