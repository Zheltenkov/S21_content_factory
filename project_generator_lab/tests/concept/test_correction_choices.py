"""Alternatives cannot change immutable project state, authorize another task or erase human clarifications."""

import json
from uuid import UUID

import pytest
from project_generator_lab.concept import runs
from project_generator_lab.concept.correction_choices import CorrectionChoices
from project_generator_lab.concept.models import Decision, Finding
from project_generator_lab.core.access import current_owner
from project_generator_lab.core.llm import CallMetrics, ModelUnavailable
from project_generator_lab.tests.concept.test_manual_concept import api as api
from project_generator_lab.tests.concept.test_manual_concept import prepared


def ready(api, monkeypatch):
    thread, original, model, _ = prepared(api, monkeypatch)
    run = runs.load_run(UUID(original["id"]))
    run.review.findings = [Finding(severity="warning", message="Не видно проверки результата",
        suggestion="Добавить наблюдаемую проверку", evidence_ids=["form.start_level"], concept_locations=["tasks.1"])]
    run.concept.decisions.append(Decision(title="Разные уровни", explanation="Ответ и форма расходятся",
        kind="conflict", evidence_ids=["form.start_level", "form.notes"]))
    runs.save_run(run)
    body = {"run_id": run.id, "revision": thread["answer_revision"], "source": "finding", "index": 0, "task_number": 1}
    calls = []
    original_generate = model.generate

    async def generate(schema, system, payload):
        if schema is not CorrectionChoices:
            return await original_generate(schema, system, payload)
        data = json.loads(payload)
        calls.append(data)
        field = "peer_check" if data["scope"] == "task" else "notes"
        old = data["target"].get(field) or ""
        options = [{"title": f"Способ исправления {n}", "explanation": f"Объяснение последствий способа {n}",
            "edits": [{"field": field, "value": old + f"\nНаблюдаемая проверка {n}."}],
            "evidence_ids": ["form.notes"]} for n in range(1, 4)]
        return CorrectionChoices(options=options), CallMetrics("fixture", 1, 10, 20)

    monkeypatch.setattr(model, "generate", generate)
    return thread, run, model, body, calls


def test_choices_are_cached_read_only_and_selected_text_reuses_manual_recheck(api, monkeypatch):
    thread, run, model, body, calls = ready(api, monkeypatch)
    url = f"/api/threads/{thread['id']}/correction-options"
    before = api.get(f"/api/runs/{run.id}").json()
    result = api.post(url, json=body)
    assert result.status_code == 200, result.text
    assert len(result.json()["options"]) == 3
    assert api.post(url, json=body).json() == result.json() and len(calls) == 1
    assert api.get(f"/api/runs/{run.id}").json() == before
    assert api.get(f"/api/threads/{thread['id']}").json() == thread
    concept = run.concept.model_copy(deep=True)
    edit = result.json()["options"][0]["edits"][0]
    concept.tasks[0].peer_check = edit["value"]
    from uuid import uuid4

    saved = api.post(f"/api/threads/{thread['id']}/concept", json={"request_id": str(uuid4()),
        "run_id": run.id, "revision": thread["answer_revision"], "before": before["concept"], "concept": concept.model_dump()})
    assert saved.status_code == 200, saved.text
    assert api.post(f"/api/threads/{thread['id']}/advance", json={"action": "resume"}).status_code == 200
    child = api.get(f"/api/runs/{saved.json()['runs'][-1]}").json()
    assert child["concept"] == concept.model_dump()
    assert child["request"]["brief"]["outcomes"] == before["request"]["brief"]["outcomes"]
    assert [t["outcome_numbers"] for t in child["concept"]["tasks"]] == [t["outcome_numbers"] for t in before["concept"]["tasks"]]
    assert all(call[0] == "GroundedReview" for call in model.calls)


def test_conflict_proposes_source_field_and_preserves_answers_without_applying(api, monkeypatch):
    thread, run, _, body, calls = ready(api, monkeypatch)
    body.update(source="decision", index=len(run.concept.decisions) - 1, task_number=None)
    response = api.post(f"/api/threads/{thread['id']}/correction-options", json=body)
    assert response.status_code == 200, response.text
    assert set(calls[0]["allowed_fields"]) == {"start_level", "notes"}
    assert api.get(f"/api/threads/{thread['id']}").json() == thread


@pytest.mark.parametrize("change,status", [({"revision": "stale"}, 409), ({"index": 1000}, 409),
    ({"task_number": 2}, 422), ({"source": "decision", "task_number": 1}, 422)])
def test_invalid_target_rejected_before_spending(api, monkeypatch, change, status):
    thread, _, _, body, calls = ready(api, monkeypatch)
    response = api.post(f"/api/threads/{thread['id']}/correction-options", json={**body, **change})
    assert response.status_code == status and not calls


@pytest.mark.parametrize("field,ref", [("outcome_numbers", "form.notes"), ("hours", "form.notes"),
                                      ("peer_check", "invented-source")])
def test_untrusted_model_fields_or_citations_fail_without_partial_application(api, monkeypatch, field, ref):
    thread, run, model, body, _ = ready(api, monkeypatch)

    async def unsafe(*_):
        return CorrectionChoices(options=[{"title": f"Вариант {n}", "explanation": "Непроверенное изменение",
            "edits": [{"field": field, "value": f"Текст {n}"}], "evidence_ids": [ref]} for n in range(2)]), CallMetrics("fake", 1, 1, 1)

    monkeypatch.setattr(model, "generate", unsafe)
    before = api.get(f"/api/runs/{run.id}").json()
    result = api.post(f"/api/threads/{thread['id']}/correction-options", json=body)
    assert result.status_code == 503
    assert api.get(f"/api/runs/{run.id}").json() == before
    assert api.get(f"/api/threads/{thread['id']}").json() == thread


def test_ownership_and_failure_do_not_leak_state(api, monkeypatch):
    thread, _, model, body, calls = ready(api, monkeypatch)
    url = f"/api/threads/{thread['id']}/correction-options"
    token = current_owner.set("someone-else")
    try:
        assert api.post(url, json=body).status_code == 404 and not calls
    finally:
        current_owner.reset(token)

    async def unavailable(*_):
        raise ModelUnavailable("offline")

    monkeypatch.setattr(model, "generate", unavailable)
    assert api.post(url, json=body).status_code == 503
    assert api.get(f"/api/threads/{thread['id']}").json() == thread


@pytest.mark.parametrize("field,value", [("notes", "Стираем ответы"), ("start_level", "Средний")])
def test_source_choices_preserve_answers_and_validate_the_field_contract(api, monkeypatch, field, value):
    thread, run, model, body, _ = ready(api, monkeypatch)
    edited = api.post(f"/api/threads/{thread['id']}/fields", json={"field": "notes", "value": "Сохранённый ответ"}).json()
    body.update(source="decision", index=len(run.concept.decisions) - 1, task_number=None, revision=edited["answer_revision"])

    async def unsafe(*_):
        return CorrectionChoices(options=[{"title": f"Способ {n}", "explanation": "Непроверенное изменение",
            "edits": [{"field": field, "value": value + (str(n) if field == "notes" else " " * n)}],
            "evidence_ids": ["form.notes"]} for n in range(2)]), CallMetrics("fake", 1, 1, 1)

    monkeypatch.setattr(model, "generate", unsafe)
    assert api.post(f"/api/threads/{thread['id']}/correction-options", json=body).status_code == 503
    assert api.get(f"/api/threads/{thread['id']}").json() == edited


def test_corrupt_cache_never_silently_spends_again(api, monkeypatch):
    from project_generator_lab.concept.thread import thread_path

    thread, _, _, body, calls = ready(api, monkeypatch)
    url = f"/api/threads/{thread['id']}/correction-options"
    result = api.post(url, json=body)
    assert result.status_code == 200
    path = thread_path(thread["id"]).parent / "correction-options" / thread["id"] / f"{result.json()['cached_key']}.json"
    path.write_text("broken", encoding="utf-8")
    assert api.post(url, json=body).status_code == 503
    assert len(calls) == 1
    assert api.get(f"/api/threads/{thread['id']}").json() == thread


def test_same_context_has_identical_cache_key_across_process_hash_seeds(api, monkeypatch):
    import os
    import subprocess
    import sys
    from pathlib import Path

    thread, run, _, body, _ = ready(api, monkeypatch)
    packet = json.dumps({"thread": thread, "run": run.model_dump(mode="json"), "body": body})
    script = """import hashlib,json,sys
from project_generator_lab.concept.thread import Thread
from project_generator_lab.concept.models import Run
from project_generator_lab.concept.correction_choices import CorrectionRequest,correction_payload
d=json.load(sys.stdin)
p,_=correction_payload(Thread.model_validate({k:v for k,v in d['thread'].items() if k in Thread.model_fields}),Run.model_validate(d['run']),CorrectionRequest.model_validate(d['body']))
print(hashlib.sha256(json.dumps(p,sort_keys=True,ensure_ascii=False).encode()).hexdigest())
"""
    outputs = [subprocess.check_output([sys.executable, "-c", script], input=packet, text=True,
        env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(Path(__file__).resolve().parents[3])})
        for seed in ("1", "42", "873")]
    assert len(set(outputs)) == 1, "A different worker must reuse the exact same cached model answer"
