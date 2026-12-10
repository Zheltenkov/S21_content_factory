"""Explicit answer cards preserve human decisions without LLM inference or stage approval."""

import json
from uuid import UUID, uuid4

import pytest
from project_generator_lab.concept import runs as runs_api
from project_generator_lab.concept.collaboration import Resolution, basis, resolved
from project_generator_lab.concept.models import Question, Run
from project_generator_lab.concept.planning import context_payload
from project_generator_lab.concept.thread import Message, Patch, load_thread, save_thread
from project_generator_lab.core.storage import parse_stored
from project_generator_lab.tests.concept.test_dialogue import DialogueClient, start_thread
from project_generator_lab.tests.concept.test_dialogue import api as api
from project_generator_lab.tests.concept.test_validation import new_run
from project_generator_lab.tests.concept.workflow_fixtures import input_card
from pydantic import ValidationError

QUESTIONS = [
    Question(question="Какая подготовка по Python на входе?", why="Объём введения", blocking=True,
             key="audience.python", depends_on=["start_skills"], options=["Пишут функции", "Python не изучали"]),
    Question(question="Кто готовит исходный кейс?", why="Комплект материалов", blocking=False,
             key="materials.case", depends_on=["references"]),
]


def setup_cards(api, monkeypatch, assisted=True):
    thread, model = start_thread(api, monkeypatch, lambda r: DialogueClient(r, questions=QUESTIONS))
    if assisted:
        saved = load_thread(UUID(thread["id"]))
        saved.draft.collaboration_mode = "assisted"
        save_thread(saved)
    model.calls.clear()
    return api.get(f"/api/threads/{thread['id']}").json(), model


def payload(thread, number=1, answer="Пишут функции", unknown=False):
    question = QUESTIONS[number - 1]
    return {"request_id": str(uuid4()), "run_id": thread["runs"][-1], "number": number,
            "question": question.question, "key": question.key, "answer": answer,
            "unknown": unknown, "revision": thread["answer_revision"]}


def post_answer(api, thread, body):
    return api.post(f"/api/threads/{thread['id']}/answers", json=body)


def test_card_answer_is_durable_without_model_or_any_outcome_constraint_or_stage_change(api, monkeypatch):
    thread, model = setup_cards(api, monkeypatch)
    original = thread["draft"]
    monkeypatch.setattr(runs_api, "model_configuration", lambda: ("", "", ""))
    body = payload(thread, answer="Функции\nи SQL-запросы")
    response = post_answer(api, thread, body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert model.calls == [] and result["runs"] == thread["runs"]
    assert {k: v for k, v in result["draft"].items() if k != "notes"} == {k: v for k, v in original.items() if k != "notes"}
    assert "Функции и SQL-запросы" in result["draft"]["notes"]
    assert result["messages"][-1]["status"] == "applied"
    assert result["messages"][-1]["answers"][-1]["answer"] == body["answer"]
    reloaded = api.get(f"/api/threads/{thread['id']}").json()
    assert reloaded == result
    run = api.get(f"/api/runs/{thread['runs'][-1]}").json()
    assert run["status"] == "input_review" and not run["approved_at"] and not run["input_approved_at"]


@pytest.mark.parametrize("change", ["run", "number", "question", "key", "draft"])
def test_stale_card_is_rejected_without_saving_any_partial_answer(api, monkeypatch, change):
    thread, model = setup_cards(api, monkeypatch)
    body = payload(thread)
    if change == "run":
        body["run_id"] = str(uuid4())
    elif change == "number":
        body["number"] = 2
    elif change in {"question", "key"}:
        body[change] = "Другой вопрос"
    else:
        api.post(f"/api/threads/{thread['id']}/fields", json={"field": "constraints", "value": "Без интернета"})
    before = api.get(f"/api/threads/{thread['id']}").json()
    response = post_answer(api, thread, body)
    assert response.status_code == 409, response.text
    assert api.get(f"/api/threads/{thread['id']}").json() == before and model.calls == []


def test_http_retry_is_idempotent_but_reusing_id_for_a_different_answer_is_not(api, monkeypatch):
    thread, _ = setup_cards(api, monkeypatch)
    body = payload(thread)
    first = post_answer(api, thread, body).json()
    second = post_answer(api, thread, body)
    assert second.status_code == 200 and second.json() == first
    assert post_answer(api, thread, {**body, "answer": "Другой ответ"}).status_code == 409


def test_review_keeps_pending_answers_together_and_rejection_does_not_mutate_the_brief(api, monkeypatch):
    thread, model = setup_cards(api, monkeypatch, assisted=False)
    first = post_answer(api, thread, payload(thread)).json()
    assert first["draft"]["notes"] == thread["draft"]["notes"]
    second = post_answer(api, first, payload(first, number=2, answer="Методолог", unknown=True)).json()
    last = second["messages"][-1]
    assert last["status"] == "pending" and [a["number"] for a in last["answers"]] == [1, 2]
    assert "Пишут функции" in last["patches"][0]["after"] and "Пока неизвестно: Методолог" in last["patches"][0]["after"]
    rejected = api.post(f"/api/threads/{thread['id']}/messages/{last['id']}/decision", json={"verdict": "reject"}).json()
    assert rejected["draft"] == thread["draft"] and model.calls == []


@pytest.mark.parametrize("assisted", [True, False])
@pytest.mark.parametrize("kind", ["freeform", "mixed", "mixed_answer", "removed_base"])
def test_answer_card_does_not_discard_pending_notes_or_unrelated_proposals(api, monkeypatch, assisted, kind):
    thread, model = setup_cards(api, monkeypatch, assisted=assisted)
    saved = load_thread(UUID(thread["id"]))
    saved.draft.notes = "Сохранить исходные данные и ограничения."
    text = "Особое уточнение"
    answers = []
    origin = "proposal"
    if kind in {"mixed_answer", "removed_base"}:
        text = f"Ответ на вопрос «{QUESTIONS[0].question}»: Пишут функции"
        answers = [Resolution(number=1, question=QUESTIONS[0].question, answer="Пишут функции")]
        origin = "answer"
    if kind != "removed_base":
        text = f"{saved.draft.notes}\n{text}"
    patches = [Patch(field="notes", label="Уточнения", before=saved.draft.notes, after=text, origin=origin)]
    if kind in {"mixed", "mixed_answer"}:
        patches.append(Patch(field="audience", label="Аудитория", before=saved.draft.audience,
                             after="Опытные аналитики", origin="request"))
    saved.messages.append(Message(role="assistant", run_id=saved.runs[-1], text="Ожидающие правки", patches=patches,
                                  answers=answers, status="pending"))
    save_thread(saved)
    before = api.get(f"/api/threads/{thread['id']}").json()
    result = post_answer(api, before, payload(before, number=2, answer="Генератор"))
    assert result.status_code == 409 and "примените или отклоните" in result.json()["detail"]
    assert api.get(f"/api/threads/{thread['id']}").json() == before
    assert model.calls == []


def test_unknown_is_carried_as_unknown_into_new_generation_and_does_not_become_a_fact(api, monkeypatch):
    thread, model = setup_cards(api, monkeypatch)
    result = post_answer(api, thread, payload(thread, unknown=True, answer="Входная подготовка пока не подтверждена")).json()
    assert "Пока неизвестно:" in result["draft"]["notes"]
    answer = result["messages"][-1]["answers"][-1]
    assert answer["state"] == "unknown" and result["draft"]["start_skills"] == thread["draft"]["start_skills"]
    response = api.post(f"/api/threads/{thread['id']}/versions")
    assert response.status_code == 200
    new = runs_api.load_run(UUID(response.json()["runs"][-1]))
    assert new.request.resolved_questions[-1].state == "unknown"
    resolutions = context_payload(new)["resolved_questions"]
    assert isinstance(resolutions, list) and resolutions and isinstance(resolutions[-1], dict)
    assert resolutions[-1]["state"] == "unknown"
    assert new.input_card is not None
    assert QUESTIONS[0].question not in [q.question for q in new.input_card.questions]
    assert not any(call[0] in {"Proposal", "AnswerCheck"} for call in model.calls)


def test_replacing_an_answer_retains_other_clarifications_and_original_outcomes(api, monkeypatch):
    thread, _ = setup_cards(api, monkeypatch)
    first = post_answer(api, thread, payload(thread)).json()
    second = post_answer(api, first, payload(first, number=2, answer="Генератор")).json()
    third = post_answer(api, second, payload(second, answer="Нужен вводный пример")).json()
    assert third["draft"]["notes"].count(QUESTIONS[0].question) == 1
    assert "Пишут функции" not in third["draft"]["notes"] and "Генератор" in third["draft"]["notes"]
    assert third["draft"]["outcomes"] == thread["draft"]["outcomes"]


def test_freeform_answer_does_not_turn_a_carried_unknown_card_answer_into_a_fact(api, monkeypatch):
    thread, _ = setup_cards(api, monkeypatch, assisted=False)
    first = post_answer(api, thread, payload(thread, unknown=True, answer="Подготовка не подтверждена")).json()
    result = api.post(f"/api/threads/{thread['id']}/messages", json={"text": "Вопрос 2: Кейс готовит генератор"}).json()
    last = result["messages"][-1]
    assert [a["number"] for a in last["answers"]] == [1, 2]
    assert last["answers"][0]["state"] == "unknown"
    assert "Пока неизвестно: Подготовка не подтверждена" in last["patches"][0]["after"]
    assert result["draft"] == first["draft"]


def test_legacy_schema12_questions_and_answers_open_with_safe_defaults():
    run = new_run()
    run.input_card = input_card(run.request)
    run.input_card.questions = [QUESTIONS[0]]
    run.request.resolved_questions = [Resolution(question="Вопрос", answer="Ответ")]
    old = json.loads(run.model_dump_json())
    old["schema_version"] = 12
    del old["input_card"]["questions"][0]["options"]
    del old["request"]["resolved_questions"][0]["state"]
    restored = parse_stored(Run, json.dumps(old, ensure_ascii=False))
    assert restored.input_card is not None
    assert restored.input_card.questions[0].options == []
    assert restored.request.resolved_questions[0].state == "answered"
    with pytest.raises(ValidationError):
        Question(question="Выбор?", why="Причина", blocking=False, options=["x"] * 5)


def test_unknown_remains_received_but_reopens_when_its_real_input_dependency_changes():
    values = {"start_skills": "Python"}
    answer = Resolution(question=QUESTIONS[0].question, key=QUESTIONS[0].key, answer="Пока неизвестно", state="unknown",
                        basis=basis(values, ["start_skills"]))
    assert resolved("Переформулированный вопрос", answer.key, values, [answer])
    assert not resolved("Переформулированный вопрос", answer.key, {"start_skills": "Без Python"}, [answer])
