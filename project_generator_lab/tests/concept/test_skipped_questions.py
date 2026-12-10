"""An explicit stage transition records uncertainty without guessing a fact or rewriting frozen inputs."""
import json

import pytest
from project_generator_lab.concept.collaboration import Resolution, basis, effective_resolutions
from project_generator_lab.concept.models import Question, Run
from project_generator_lab.concept.planning import context_payload
from project_generator_lab.tests.concept.test_answer_cards import setup_cards
from project_generator_lab.tests.concept.test_dialogue import api as api
from project_generator_lab.tests.concept.test_route_06 import wait_for
from project_generator_lab.tests.concept.test_validation import reviewed_run


def example():
    run = reviewed_run()
    run.input_approved_at = None
    run.approved_at = None
    assert run.input_card is not None and run.concept is not None
    run.input_card.questions = [Question(question="Какая среда доступна?", why="Настройка", blocking=False,
                                         key="environment", depends_on=["tools"])]
    run.concept.questions = [Question(question="Кто готовит кейс?", why="Материалы", blocking=False)]
    return run


def test_viewing_a_question_does_not_skip_it_and_saved_stage_boundary_does():
    run = example()
    before = run.request.model_dump_json()
    fingerprint = run.fingerprint
    assert effective_resolutions(run) == []
    run.input_approved_at = "2026-12-10T12:00:00+00:00"
    answers = effective_resolutions(run)
    assert len(answers) == 1 and answers[0].question == "Какая среда доступна?"
    assert answers[0].state == "unknown"
    assert context_payload(run)["resolved_questions"] == [answers[0].model_dump()]
    assert run.request.model_dump_json() == before and run.fingerprint == fingerprint
    # The saved timestamp makes the result reproducible after reopening or a server restart.
    assert effective_resolutions(Run.model_validate_json(run.model_dump_json())) == answers
    assert effective_resolutions(run) == answers


@pytest.mark.parametrize("state", ["answered", "unknown"])
def test_explicit_source_bound_resolution_wins_over_skip_default(state):
    run = example()
    run.input_approved_at = "2026-12-10T12:00:00+00:00"
    answer = Resolution(question="Какая среда доступна?", key="environment", answer="Локальная", state=state,
                        basis=basis(run.request.brief.model_dump(), ["tools"]))
    run.request.resolved_questions = [answer]
    assert effective_resolutions(run) == [answer]


def test_outdated_answer_does_not_become_a_confirmed_fact_after_its_dependency_changed():
    run = example()
    old = Resolution(question="Какая среда доступна?", key="environment", answer="Локальная", state="answered",
                     basis=basis({"tools": "Прежняя среда"}, ["tools"]))
    run.request.resolved_questions = [old]
    run.input_approved_at = "2026-12-10T12:00:00+00:00"
    answers = effective_resolutions(run)
    assert len(answers) == 1 and answers[-1].state == "unknown"
    assert answers[-1].basis == basis(run.request.brief.model_dump(), ["tools"])


def test_a_later_real_answer_closes_earlier_unknown_in_the_effective_context():
    run = example()
    run.input_approved_at = "2026-12-10T12:00:00+00:00"
    first = effective_resolutions(run)[0]
    last = first.model_copy(update={"state": "answered", "answer": "Подготовленный локальный образ"})
    run.request.resolved_questions = [first, last]
    assert effective_resolutions(run) == [last]
    assert len(run.request.resolved_questions) == 2


def test_design_questions_are_skipped_only_when_the_concept_is_approved():
    run = example()
    run.input_approved_at = "2026-12-10T12:00:00+00:00"
    assert len(effective_resolutions(run)) == 1
    run.approved_at = "2026-12-10T12:05:00+00:00"
    answers = effective_resolutions(run)
    assert [a.number for a in answers] == [1, 2]
    assert all(a.state == "unknown" for a in answers)
    # No synthetic answer is written to the original JSON request.
    assert json.loads(run.request.model_dump_json())["resolved_questions"] == []


def test_real_stage_transition_passes_skips_to_designer_without_extra_interpretation(api, monkeypatch):
    thread, model = setup_cards(api, monkeypatch)
    run_id = thread["runs"][-1]
    frozen = api.get(f"/api/runs/{run_id}").json()["request"]
    response = api.post(f"/api/threads/{thread['id']}/advance", json={"action": "confirm_inputs"})
    assert response.status_code == 200, response.text
    finished = wait_for(api, run_id, "review")
    assert finished["request"] == frozen
    assert not [call for call in model.calls if call[0] == "InputCard"]
    design = next(payload for name, _, payload in model.calls if name == "Concept")
    assert len(design["resolved_questions"]) == 2
    assert all(a["state"] == "unknown" for a in design["resolved_questions"])
    assert len(response.json()["runs"]) == 1
