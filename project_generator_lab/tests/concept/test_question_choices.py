"""Legacy cards, retry costs and blank-composer messages use the same explicit question contract."""

import json

import pytest
from project_generator_lab.concept.models import Question
from project_generator_lab.concept.question_choices import QuestionChoices
from project_generator_lab.concept.thread import Proposal
from project_generator_lab.core.access import current_owner
from project_generator_lab.core.llm import CallMetrics, ModelUnavailable
from project_generator_lab.tests.concept.test_dialogue import DialogueClient, api, start_thread

__all__ = ["api"]


def setup_card(api, monkeypatch, proposal=None):
    question = Question(question="Где можно запускать учебную программу?", why="Нужна воспроизводимая проверка.",
                        key="environment", depends_on=["software"], blocking=False)
    thread, model = start_thread(api, monkeypatch, lambda request: DialogueClient(request, proposal, [question]))
    context = {"run_id": thread["runs"][-1], "number": 1, "question": question.question,
               "key": question.key, "revision": thread["answer_revision"]}
    return thread, model, context


def test_missing_choices_are_cached_without_changing_frozen_inputs(api, monkeypatch):
    thread, model, context = setup_card(api, monkeypatch)
    original = model.generate
    calls = []

    async def generate(schema, system, payload):
        if schema is QuestionChoices:
            calls.append(json.loads(payload))
            return QuestionChoices(options=["Проверим личный компьютер перед началом.",
                "Подготовим общий стенд, если организаторы подтвердят доступ.",
                "Проверим запуск в браузере, если он допускается ограничениями."]), CallMetrics("scripted", 1, 1, 1)
        return await original(schema, system, payload)

    monkeypatch.setattr(model, "generate", generate)
    url = f"/api/threads/{thread['id']}/question-choices"
    before = api.get(f"/api/runs/{context['run_id']}").json()
    result = api.post(url, json=context)
    assert result.status_code == 200 and len(result.json()["options"]) == 3
    assert api.post(url, json=context).json() == result.json()
    assert len(calls) == 1
    assert api.get(f"/api/runs/{context['run_id']}").json() == before
    assert api.get(f"/api/threads/{thread['id']}").json() == thread
    assert api.post(url, json={**context, "revision": "0" * 64}).status_code == 409
    token = current_owner.set("another-owner")
    try:
        assert api.post(url, json=context).status_code == 404
    finally:
        current_owner.reset(token)
    assert len(calls) == 1


def test_failed_choices_can_retry_without_fake_answers(api, monkeypatch):
    thread, model, context = setup_card(api, monkeypatch)

    async def unavailable(*args):
        raise ModelUnavailable("provider unavailable")

    monkeypatch.setattr(model, "generate", unavailable)
    url = f"/api/threads/{thread['id']}/question-choices"
    assert api.post(url, json=context).status_code == 503
    assert api.get(f"/api/threads/{thread['id']}").json() == thread


@pytest.mark.parametrize("kind,text,recorded", [
    ("answer", "На учебном стенде, без доступа к сети.", True),
    ("question", "Объясни, зачем нужен этот вопрос?", False),
    ("request", "Сократи описание проекта.", False),
])
def test_plain_message_keeps_human_words_and_only_answers_are_bound(api, monkeypatch, kind, text, recorded):
    thread, model, context = setup_card(api, monkeypatch, Proposal(kind=kind, reply="Уточнение принято."))
    url = f"/api/threads/{thread['id']}/messages"
    result = api.post(url, json={"text": text, "question_context": context})
    assert result.status_code == 200
    messages = result.json()["messages"]
    assert next(m for m in messages if m["role"] == "methodologist")["text"] == text
    answers = [a for m in messages for a in m["answers"]]
    assert bool(answers) is recorded
    if recorded:
        assert answers[-1]["question"] == context["question"] and answers[-1]["answer"] == text
    payload = next(call[2] for call in model.calls if call[0] == "Proposal")
    assert payload["visible_question"] == context and payload["message"] == text
    assert result.json()["draft"]["outcomes"] == thread["draft"]["outcomes"]


def test_stale_free_answer_refused_before_model_and_saved_messages(api, monkeypatch):
    thread, model, context = setup_card(api, monkeypatch)
    calls = len(model.calls)
    response = api.post(f"/api/threads/{thread['id']}/messages", json={"text": "Мой ответ",
        "question_context": {**context, "question": "Уже другой вопрос"}})
    assert response.status_code == 409 and len(model.calls) == calls
    assert api.get(f"/api/threads/{thread['id']}").json() == thread


@pytest.mark.parametrize("options", [["Одинаково", " одинаково. "], ["Пока неизвестно", "Подготовим стенд"]])
def test_options_must_be_distinct_solutions(options):
    with pytest.raises(ValueError):
        QuestionChoices(options=options)
