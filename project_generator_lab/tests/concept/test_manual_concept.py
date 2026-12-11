"""Manual edits must never alter the input contract or silently reuse an old reviewer verdict."""

from copy import deepcopy
from uuid import uuid4

import pytest
from project_generator_lab.tests.concept.test_dialogue import DialogueClient, start_thread
from project_generator_lab.tests.concept.test_dialogue import api as api


def prepared(api, monkeypatch):
    thread, model = start_thread(api, monkeypatch, lambda request: DialogueClient(request))
    original = thread["runs"][-1]
    assert api.post(f"/api/runs/{original}/confirm-inputs").status_code == 202
    run = api.get(f"/api/runs/{original}").json()
    assert run["status"] == "review"
    thread = api.get(f"/api/threads/{thread['id']}").json()
    model.calls.clear()
    body = {
        "request_id": str(uuid4()),
        "run_id": original,
        "revision": thread["answer_revision"],
        "before": run["concept"],
        "concept": deepcopy(run["concept"]),
    }
    body["concept"]["tasks"][0]["action"] = "Сопоставьте фрагменты и объясните вывод на конкретном примере."
    return thread, run, model, body


def test_save_is_durable_no_model_call_and_recheck_uses_edited_concept_only(api, monkeypatch):
    thread, original, model, body = prepared(api, monkeypatch)
    url = f"/api/threads/{thread['id']}/concept"
    response = api.post(url, json=body)
    assert response.status_code == 200, response.text
    current = response.json()
    child = api.get(f"/api/runs/{current['runs'][-1]}").json()
    assert model.calls == []
    assert child["request"]["brief"] == original["request"]["brief"] == current["draft"]
    assert child["request"]["materials"] == original["request"]["materials"]
    assert child["evidence"] == original["evidence"] and child["source_registry"] == original["source_registry"]
    assert child["concept"]["tasks"][0]["action"] == body["concept"]["tasks"][0]["action"]
    assert child["review"] is None and child["status"] == "interrupted" and child["approved_at"] is None
    assert api.get(f"/api/runs/{original['id']}").json() == original
    assert api.post(url, json=body).json() == current
    assert api.post(f"/api/runs/{child['id']}/approve").status_code == 409
    response = api.post(f"/api/threads/{thread['id']}/advance", json={"action": "resume"})
    assert response.status_code == 200, response.text
    checked = api.get(f"/api/runs/{child['id']}").json()
    assert checked["status"] == "review" and checked["review"] is not None
    assert checked["concept"] == child["concept"]
    assert model.calls and all(call[0] not in {"InputCard", "Concept"} for call in model.calls)
    assert any(body["concept"]["tasks"][0]["action"] in str(call[2]) for call in model.calls)
    assert current["runs"] == api.get(f"/api/threads/{thread['id']}").json()["runs"]


def test_save_accepts_only_clarifications_and_rechecks_current_sources_without_design(api, monkeypatch):
    thread, original, model, body = prepared(api, monkeypatch)
    notes = "Перед выдачей организатор проверяет среду. Недоступный сервис не считается ошибкой участника."
    edited = api.post(f"/api/threads/{thread['id']}/fields", json={"field": "notes", "value": notes}).json()
    body["revision"] = edited["answer_revision"]
    response = api.post(f"/api/threads/{thread['id']}/concept", json=body)
    assert response.status_code == 200, response.text
    current = response.json()
    child = api.get(f"/api/runs/{current['runs'][-1]}").json()
    assert child["request"]["brief"] == {**original["request"]["brief"], "notes": notes}
    assert child["request"]["brief"] == current["draft"] and current["draft_changes"] == []
    assert child["request"]["materials"] == original["request"]["materials"]
    assert child["request"]["curriculum"] == original["request"]["curriculum"]
    assert {e["id"]: e for e in child["evidence"] if e["id"] != "form.notes"} == {
        e["id"]: e for e in original["evidence"] if e["id"] != "form.notes"}
    assert next(e["text"] for e in child["evidence"] if e["id"] == "form.notes") == notes
    assert model.calls == [] and child["review"] is None
    assert any(c["location"] == "brief.notes" for c in child["changes"])
    assert api.post(f"/api/threads/{thread['id']}/concept", json=body).json() == current
    assert api.post(f"/api/threads/{thread['id']}/advance", json={"action": "resume"}).status_code == 200
    checked = api.get(f"/api/runs/{child['id']}").json()
    assert checked["status"] == "review" and checked["concept"] == child["concept"]
    assert {call[0] for call in model.calls} == {"GroundedReview"}
    payload = next(call[2] for call in model.calls if call[0] == "GroundedReview")
    assert payload["brief"]["notes"] == notes and "input_card" not in payload
    assert payload["previous_input_card"] == child["input_card"]
    assert payload["computed_state"]["manual_clarifications"]["previous_input_card_is_historical"] is True
    assert payload["computed_state"]["manual_clarifications"]["instruction"] == child["prompt_snapshots"]["manual_review_context"]
    assert api.get(f"/api/runs/{original['id']}").json() == original
    # Another text-only revision must not accidentally present the old input card as current again.
    thread2 = api.get(f"/api/threads/{thread['id']}").json()
    body2 = {"request_id": str(uuid4()), "run_id": child["id"], "revision": thread2["answer_revision"],
             "before": checked["concept"], "concept": deepcopy(checked["concept"])}
    body2["concept"]["tasks"][0]["peer_check"] += " Пир сохраняет результат повторного запуска."
    child2 = api.post(f"/api/threads/{thread['id']}/concept", json=body2).json()
    stored2 = api.get(f"/api/runs/{child2['runs'][-1]}").json()
    assert any(c["location"] == "brief.notes" for c in stored2["changes"])
    assert stored2["prompt_snapshots"]["manual_review_context"] == child["prompt_snapshots"]["manual_review_context"]


@pytest.mark.parametrize("field,value", [("outcomes", "Новая цель"), ("hours", 6), ("tasks_count", 2),
                                        ("bonus", True), ("tools", "Другие инструменты")])
def test_notes_permission_does_not_adopt_other_changed_inputs(api, monkeypatch, field, value):
    thread, original, model, body = prepared(api, monkeypatch)
    api.post(f"/api/threads/{thread['id']}/fields", json={"field": "notes", "value": "Уточнение"})
    edited = api.post(f"/api/threads/{thread['id']}/fields", json={"field": field, "value": value}).json()
    body["revision"] = edited["answer_revision"]
    assert api.post(f"/api/threads/{thread['id']}/concept", json=body).status_code == 409
    assert api.get(f"/api/threads/{thread['id']}").json() == edited and model.calls == []
    assert api.get(f"/api/runs/{original['id']}").json() == original


def test_regular_generation_after_notes_change_keeps_its_current_interpreter_card(api, monkeypatch):
    thread, original, model, _ = prepared(api, monkeypatch)
    api.post(f"/api/threads/{thread['id']}/fields", json={"field": "notes", "value": "Новый контекст для обычного проектирования"})
    version = api.post(f"/api/threads/{thread['id']}/versions")
    assert version.status_code == 200, version.text
    rid = version.json()["runs"][-1]
    assert api.post(f"/api/runs/{rid}/confirm-inputs").status_code == 202
    checked = api.get(f"/api/runs/{rid}").json()
    assert checked["status"] == "review"
    assert any(c["location"] == "brief.notes" for c in checked["changes"])
    assert "manual_review_context" not in checked["prompt_snapshots"]
    assert {call[0] for call in model.calls} >= {"InputCard", "Concept", "GroundedReview"}
    payload = next(call[2] for call in reversed(model.calls) if call[0] == "GroundedReview")
    assert payload["input_card"] == checked["input_card"] and "previous_input_card" not in payload


@pytest.mark.parametrize("target", ["outcomes", "hours", "evidence", "task_count", "optional", "boundary"])
def test_text_editor_cannot_change_contract_or_task_structure(api, monkeypatch, target):
    thread, original, model, body = prepared(api, monkeypatch)
    task = body["concept"]["tasks"][0]
    if target == "outcomes":
        task["outcome_numbers"] = []
    elif target == "hours":
        task["hours"] += 1
    elif target == "evidence":
        task["evidence_ids"] = []
    elif target == "task_count":
        body["concept"]["tasks"].append(deepcopy(task))
    elif target == "optional":
        task["optional"] = not task["optional"]
    else:
        body["concept"]["out_of_scope"].append("Новое исключение")
    assert api.post(f"/api/threads/{thread['id']}/concept", json=body).status_code == 422
    assert api.get(f"/api/threads/{thread['id']}").json()["runs"] == thread["runs"]
    assert api.get(f"/api/runs/{original['id']}").json() == original and model.calls == []


@pytest.mark.parametrize("target", ["revision", "run", "before", "brief", "approved", "reused_id"])
def test_stale_or_approved_editor_never_overwrites_newer_work(api, monkeypatch, target):
    thread, original, model, body = prepared(api, monkeypatch)
    url = f"/api/threads/{thread['id']}/concept"
    if target == "revision":
        body["revision"] = "old"
    elif target == "run":
        body["run_id"] = str(uuid4())
    elif target == "before":
        body["before"]["student_result"] = "old"
    elif target == "brief":
        api.post(f"/api/threads/{thread['id']}/fields", json={"field": "constraints", "value": "Без сети"})
        body["revision"] = api.get(f"/api/threads/{thread['id']}").json()["answer_revision"]
    elif target == "approved":
        assert api.post(f"/api/runs/{original['id']}/approve").status_code == 200
    else:
        assert api.post(url, json=body).status_code == 200
        body["concept"]["tasks"][0]["action"] = "Другая правка"
    before = api.get(f"/api/threads/{thread['id']}").json()
    assert api.post(url, json=body).status_code == 409
    assert api.get(f"/api/threads/{thread['id']}").json() == before and model.calls == []


def test_operation_uuid_cannot_overwrite_an_existing_run(api, monkeypatch):
    thread, original, model, body = prepared(api, monkeypatch)
    body["request_id"] = original["id"]
    response = api.post(f"/api/threads/{thread['id']}/concept", json=body)
    assert response.status_code == 409
    assert api.get(f"/api/runs/{original['id']}").json() == original
    assert model.calls == []


def test_lost_thread_write_recovers_the_already_saved_version_without_duplication(api, monkeypatch):
    from project_generator_lab.concept import manual_concept

    thread, original, model, body = prepared(api, monkeypatch)
    save = manual_concept.save_thread
    calls = 0

    def fail_once(value):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("Thread write interrupted")
        save(value)

    monkeypatch.setattr(manual_concept, "save_thread", fail_once)
    url = f"/api/threads/{thread['id']}/concept"
    with pytest.raises(OSError):
        api.post(url, json=body)
    assert api.get(f"/api/threads/{thread['id']}").json()["runs"] == thread["runs"]
    response = api.post(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["runs"] == [*thread["runs"], body["request_id"]]
    assert api.get(f"/api/runs/{original['id']}").json() == original and model.calls == []
