"""A selected 1–56 finding can only propose edits against its own report and version."""
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from project_generator_lab import app as application
from project_generator_lab.content import api as content
from project_generator_lab.content import store as content_store
from project_generator_lab.content.models import ContentChange, ContentRevision
from project_generator_lab.core.llm import CallMetrics
from project_generator_lab.evaluation import store
from project_generator_lab.evaluation.models import Evidence
from project_generator_lab.tests.evaluation.test_evaluation import draft as prepared_project  # noqa: F401
from project_generator_lab.tests.evaluation.test_evaluation import report_for


class Writer:
    def __init__(self):
        self.calls = []
        self.part = "task:1"
        self.value = "Новая формулировка с пояснением принятых решений."

    async def revise(self, seen, text, focus):
        self.calls.append(json.loads(text))
        changes = [ContentChange(part=self.part, field="result", value=self.value, reason="Основание из замечания.")]
        return ContentRevision(reply="Предлагаю изменить сдачу.", changes=changes), CallMetrics("local", 10, 5, 1)


@pytest.fixture
def case(prepared_project, monkeypatch):  # noqa: F811
    draft = prepared_project
    draft.handoff.collaboration_mode = "assisted"
    content_store.save(draft)
    report = report_for(draft)
    report.state = "complete"
    verdict = report.verdicts[8]
    verdict.state, verdict.mark, verdict.reason = "assessed", 0, "Сдаваемый результат можно толковать по-разному."
    verdict.evidence = [Evidence(unit="task:1:result", quote=draft.task(1).result[:120])]
    store.save(report)
    writer = Writer()
    monkeypatch.setattr(content.settings, "writer", lambda: writer)
    ref = {"report_id": report.id, "snapshot_digest": report.snapshot.digest, "finding_id": "criterion:9"}
    return draft, report, writer, ref, f"/api/content/{draft.id}"


def test_continue_does_not_approve_support_with_an_open_review(case):
    from project_generator_lab.content import flow

    draft, _, _, _, _ = case
    # Simulate the ordinary late-stage chat without accepting the theory or the introduction.
    for item in [draft.style, draft.summary, draft.theory_plan, *draft.tasks, *draft.materials]:
        if item is not None:
            item.status = "approved"
    draft.theory.status = draft.frame.status = "draft"
    assert content.next_step(draft)["action"] == "approve_support"
    result = content.go_on(draft)
    assert result.job is None and "56 критериям" in result.text
    assert draft.theory.status == draft.frame.status == "draft"
    # The separately selected button still approves this part in demo mode.
    assert flow.perform(draft, "approve_support", None).part == "full"
    assert draft.theory.status == draft.frame.status == "approved"


def test_one_proposal_on_repeat_and_explicit_application_even_in_assisted_mode(case):
    draft, _, writer, ref, url = case
    with TestClient(application.app) as client:
        response = client.post(url + "/evaluation/proposal", json=ref)
        assert response.status_code == 200, response.text
        proposal = response.json()["messages"][-1]
        assert proposal["status"] == "pending" and proposal["evaluation_finding"] == ref
        duplicate = client.post(url + "/evaluation/proposal", json=ref)
        assert duplicate.json()["messages"][-1]["id"] == proposal["id"] and len(writer.calls) == 1
        assert writer.calls[0]["allowed_parts"] == ["task:1"] and writer.calls[0]["finding"]["criteria"] == [9]
        assert content_store.load(draft.id).task(1).result == draft.task(1).result
        decision = url + "/messages/" + proposal["id"] + "/decision"
        assert client.post(decision, json={"verdict": "apply"}).status_code == 200
        assert client.post(decision, json={"verdict": "apply"}).status_code == 409
    saved = content_store.load(draft.id)
    assert saved.task(1).result == writer.value
    assert saved.handoff == draft.handoff and saved.task(2) == draft.task(2)


@pytest.mark.parametrize("action", ["apply", "advance", "дальше"])
def test_new_report_invalidates_card_even_without_text_changes(case, action):
    draft, report, _, ref, url = case
    with TestClient(application.app) as client:
        message = client.post(url + "/evaluation/proposal", json=ref).json()["messages"][-1]
        store.save(report.model_copy(update={"id": str(uuid4()), "created_at": "2999-01-01T12:00:00+00:00"}))
        if action == "apply":
            response = client.post(url + "/messages/" + message["id"] + "/decision", json={"verdict": "apply"})
            assert response.status_code == 409
        elif action == "advance":
            assert client.post(url + "/advance", json={"action": "apply_pending"}).status_code == 409
        else:
            result = client.post(url + "/messages", json={"text": action}).json()
            assert "устарело" in result["messages"][-1]["text"] and not result["busy"]
        messages = client.get(url).json()["messages"]
        assert next(m for m in messages if m["id"] == message["id"])["status"] == "rejected"
    assert content_store.load(draft.id).task(1).result == draft.task(1).result


def test_stale_unknown_foreign_and_out_of_scope(case):
    draft, _, writer, ref, url = case
    with TestClient(application.app) as client:
        assert client.post(url + "/evaluation/proposal", json={**ref, "snapshot_digest": "b"*64}).status_code == 409
        assert client.post(url + "/evaluation/proposal", json={**ref, "finding_id": "criterion:41"}).status_code == 404
        assert client.post(url + "/evaluation/proposal", json={**ref, "text": "Самостоятельно перепиши всё"}).status_code == 422
        assert not writer.calls
        writer.part = "task:2"
        declined = client.post(url + "/evaluation/proposal", json=ref).json()["messages"][-1]
        assert not declined["patches"] and "за пределами" in declined["text"]
        draft.owner_id = "another-owner"
        content_store.save(draft)
        assert client.post(url + "/evaluation/proposal", json=ref).status_code == 404


def test_noop_and_other_input_change(case):
    draft, _, writer, ref, url = case
    with TestClient(application.app) as client:
        writer.value = draft.task(1).result
        noop = client.post(url + "/evaluation/proposal", json=ref).json()["messages"][-1]
        assert noop["status"] is None and not noop["patches"] and noop["notes"]
        draft.handoff.constraints += " Новое ограничение."
        content_store.save(draft)
        assert client.post(url + "/evaluation/proposal", json=ref).status_code == 409
        assert len(writer.calls) == 1


def test_changed_requirements_with_unchanged_target_invalidate_pending_proposal(case):
    draft, _, writer, ref, url = case
    with TestClient(application.app) as client:
        proposal = client.post(url + "/evaluation/proposal", json=ref).json()["messages"][-1]
        changed = content_store.load(draft.id)
        changed.handoff.constraints += " Дополнительное обязательное ограничение."
        content_store.save(changed)
        decision = client.post(url + "/messages/" + proposal["id"] + "/decision", json={"verdict": "apply"})
        assert decision.status_code == 409
        assert content_store.load(draft.id).task(1).result == draft.task(1).result
        assert len(writer.calls) == 1


def test_inventory_only_reason_asks_for_source_without_calling_writer(case):
    draft, report, writer, ref, url = case
    inventory = next(u for u in report.snapshot.units if u.id == "inventory")
    report.verdicts[8].evidence = [Evidence(unit=inventory.id, quote=inventory.text[:90])]
    store.save(report)
    with TestClient(application.app) as client:
        proposal = client.post(url + "/evaluation/proposal", json=ref).json()["messages"][-1]
        assert proposal["status"] is None and not proposal["patches"]
        assert "Уточните" in proposal["text"] and not writer.calls
        assert content_store.load(draft.id).digest() == draft.digest()


@pytest.mark.parametrize("change", ["report", "draft", "history", "approval"])
def test_input_is_read_again_after_writer_returns(case, monkeypatch, change):
    draft, report, writer, ref, url = case
    original = writer.revise

    async def concurrent_change(seen, text, focus):
        revision = await original(seen, text, focus)
        if change == "report":
            # A second report deliberately has the identical content and rules.
            store.save(report.model_copy(update={"id": str(uuid4()), "created_at": "2999-01-01T12:00:00+00:00"}))
        else:
            external = content_store.load(draft.id)
            if change == "draft":
                external.handoff.constraints += " Новые условия во время подготовки."
            elif change == "approval":
                assert external.task(2).status == "draft"
                external.task(2).status = "approved"
                assert external.digest() == draft.digest()
                assert report_for(external).snapshot.digest == ref["snapshot_digest"]
            else:
                external.messages.append(content.ContentMessage(role="methodologist", text="Уточнение из другой вкладки"))
            content_store.save(external)
        return revision

    monkeypatch.setattr(writer, "revise", concurrent_change)
    with TestClient(application.app) as client:
        result = client.post(url + "/evaluation/proposal", json=ref)
        assert result.status_code == 409
    saved = content_store.load(draft.id)
    assert saved.task(1).result == draft.task(1).result
    assert not any(m.evaluation_finding for m in saved.messages)
    if change == "history":
        assert saved.messages[-1].text == "Уточнение из другой вкладки"
    elif change == "draft":
        assert "Новые условия" in saved.handoff.constraints
    elif change == "approval":
        assert saved.task(2).status == "approved"
        assert saved.digest() == draft.digest() and saved.messages == draft.messages
