"""The ordinary HTTP path preserves versions, ownership, and the independent 56-criterion policy."""
import asyncio
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from project_generator_lab import app as app_module
from project_generator_lab.content import api as content_api
from project_generator_lab.content import store as content_store
from project_generator_lab.content.models import ContentChange, ContentRevision
from project_generator_lab.content.task_contracts import task_contract
from project_generator_lab.content.writer import task_payload
from project_generator_lab.core.access import current_owner
from project_generator_lab.core.llm import CallMetrics, ModelUnavailable
from project_generator_lab.engagement import api, engine, repair_guard, repairs
from project_generator_lab.engagement.repair_models import Witness
from project_generator_lab.evaluation import api as evaluation
from project_generator_lab.evaluation import registry
from project_generator_lab.evaluation import store as evaluation_store
from project_generator_lab.tests.engagement.test_engagement import Reviewer
from project_generator_lab.tests.evaluation.test_evaluation import Evaluator


class Fixer:
    calls = 0

    async def revise(self, draft, text, focus):
        self.calls += 1
        return ContentRevision(reply="Добавлена наблюдаемая проверка решения", changes=[ContentChange(
            part="task:1", field="steps", value=[*draft.tasks[0].steps, "Сравните результат с проверочным примером и объясните расхождение."],
            reason="Участнику нужна проверка последствий решения")]), CallMetrics("test", 1, 1, 1)


class ContractReviewer:
    """An explicit preservation oracle for the fixture's added check, never a real semantic claim."""
    async def generate(self, schema, system, payload):
        import json

        data = json.loads(payload)
        key = next(iter(data["requirements"]))
        evidence = []
        for item in data["changed_fields"]:
            part, field = item["part"], item["field"]
            fields = data["after"][part]
            evidence.append(Witness(requirement_id=key, source_quote=data["requirements"][key],
                                    part=part, field=field, before_quote=data["before"][part][field], after_quote=fields[field]))
        return schema(state="preserved", reason="Сценарий фикстуры сохраняет требования", requirements_checked=list(data["requirements"]),
                      evidence=evidence), CallMetrics("test-reviewer", 1, 1, 1)


def wait(client, url, running):
    for _ in range(250):
        result = client.get(url)
        assert result.status_code == 200, result.text
        data = result.json()
        if data["state"] not in running:
            return data
        time.sleep(.01)
    raise AssertionError("Repair did not reach its checkpoint")


@pytest.fixture
def scenario(draft, monkeypatch):
    monkeypatch.setattr(api, "model_configuration", lambda: ("test", "http://unused", "test-reviewer"))
    monkeypatch.setattr(api, "reviewer_model", lambda: "")
    monkeypatch.setattr(evaluation, "reviewer_model", lambda: "")
    monkeypatch.setattr(evaluation, "client_factory", Evaluator)
    monkeypatch.setattr(api, "client_factory", Reviewer)
    monkeypatch.setattr(repair_guard, "client_factory", ContractReviewer)
    fixer = Fixer()
    monkeypatch.setattr(content_api.settings, "writer", lambda: fixer)
    report = api.current_report(draft.id)
    asyncio.run(engine.run(report, Reviewer(risk=True)))
    assert report.state == "complete"
    return draft, report, fixer


def proposal(client, draft, report):
    body = {"request_id": str(uuid4()), "report_id": report.id, "criterion": "E2", "snapshot_digest": report.snapshot.digest}
    response = client.post(f"/api/content/{draft.id}/engagement/repairs", json=body)
    assert response.status_code == 202, response.text
    url = f"/api/content/{draft.id}/engagement/repairs/{body['request_id']}"
    return body, url, wait(client, url, {"proposing"})


def test_contract_uses_agreed_plan_and_reaches_normal_writer(draft):
    contract = task_contract(draft, 1)
    assert contract.deliverable == draft.handoff.tasks[0].deliverable
    assert contract.outcomes == [draft.handoff.outcomes[n - 1] for n in contract.outcome_numbers]
    assert task_payload(draft, 1)["task_contract"] == contract.model_dump()
    draft.handoff.tasks[0].support = ""
    assert task_contract(draft, 1).support == "" and task_contract(draft, 1).questions


def test_one_project_proposal_apply_recheck_and_idempotent_repeat(scenario):
    draft, report, fixer = scenario
    original = content_store.path(draft.id).read_bytes()
    with TestClient(app_module.app) as client:
        contracts = client.get(f"/api/content/{draft.id}/task-contracts").json()
        assert len(contracts["tasks"]) == len(draft.handoff.tasks)
        body, url, proposed = proposal(client, draft, report)
        assert proposed["state"] == "proposed" and proposed["patches"]
        assert content_store.path(draft.id).read_bytes() == original
        assert client.post(f"/api/content/{draft.id}/engagement/repairs", json=body).status_code == 202
        assert fixer.calls == 1
        assert client.post(url + "/apply").status_code == 202
        checked = wait(client, url, {"applying", "applied", "checking"})
        assert checked["state"] == "complete", checked
        assert checked["checked_assessment"]["state"] == "supported"
        assert checked["checked_report_id"] != report.id and checked["core_report_id"]
        changed = content_store.load(draft.id)
        assert changed.handoff == draft.handoff and "проверочным примером" in changed.tasks[0].steps[-1]
        core = evaluation_store.latest(draft.id)
        assert len(core.profile.criteria) == len(registry.load().criteria) == 56
        assert all(v.mark is None for v in core.verdicts if v.criterion > 40)
        assert client.post(url + "/apply").json()["state"] == "complete"
        assert fixer.calls == 1 and len(changed.messages) == len(content_store.load(draft.id).messages)


def test_edit_after_proposal_refuses_stale_apply(scenario):
    draft, report, _ = scenario
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, report)
        changed = content_store.load(draft.id)
        changed.tasks[0].result += " Дополнительный результат."
        content_store.save(changed)
        before = content_store.path(draft.id).read_bytes()
        assert client.post(url + "/apply").status_code == 409
        assert content_store.path(draft.id).read_bytes() == before


def test_other_owner_cannot_read_proposal_or_contracts(scenario):
    draft, report, _ = scenario
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, report)
        token = current_owner.set("another-owner")
        try:
            assert client.get(url).status_code == 404
            assert client.get(f"/api/content/{draft.id}/task-contracts").status_code == 404
            assert client.post(url + "/apply").status_code == 404
        finally:
            current_owner.reset(token)


def test_core_outage_resumes_without_reapplying_text_or_repaying_e_analysis(scenario, monkeypatch):
    draft, report, fixer = scenario

    class Outage(Evaluator):
        async def generate(self, *_args, **_kwargs):
            raise ModelUnavailable("test outage")

    monkeypatch.setattr(evaluation, "client_factory", Outage)
    reviewer = Reviewer()
    monkeypatch.setattr(api, "client_factory", lambda: reviewer)
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, report)
        assert client.post(url + "/apply").status_code == 202
        partial = wait(client, url, {"applied", "checking"})
        assert partial["state"] == "partial"
        after = content_store.path(draft.id).read_bytes()
        n = len(reviewer.calls)
        monkeypatch.setattr(evaluation, "client_factory", Evaluator)
        assert client.post(url + "/apply").status_code == 202
        done = wait(client, url, {"applied", "checking"})
        assert done["state"] == "complete", done
        assert content_store.path(draft.id).read_bytes() == after
        assert fixer.calls == 1 and len(reviewer.calls) == n


def test_interrupted_apply_is_reconciled_from_saved_content(scenario):
    draft, report, _ = scenario
    with TestClient(app_module.app) as client:
        _, url, proposed = proposal(client, draft, report)
        rid = proposed["id"]
        rec = repairs.load(draft.id, rid)
        rec.after_digest = "not-written"
        rec.state = "applying"
        repairs.save(rec)
        result = client.get(url).json()
        assert result["state"] == "proposed" and not result["after_digest"]
        assert content_store.load(draft.id).digest() == draft.digest()


def test_missing_reference_asks_methodologist_without_editing_content(scenario, monkeypatch):
    draft, report, _ = scenario

    class NeedsSource(Fixer):
        async def revise(self, *_args):
            return ContentRevision(reply="Где участник получит инструкцию к инструменту?", changes=[]), CallMetrics("test", 1, 1, 1)

    monkeypatch.setattr(content_api.settings, "writer", NeedsSource)
    original = content_store.path(draft.id).read_bytes()
    with TestClient(app_module.app) as client:
        _, url, result = proposal(client, draft, report)
        assert result["state"] == "needs_input" and not result["patches"]
        assert "инструкцию" in result["notes"][0]
        assert client.post(url + "/apply").status_code == 409
        assert content_store.path(draft.id).read_bytes() == original


def test_context_changed_during_proposal_is_detected_even_without_text_changes(scenario, monkeypatch):
    draft, report, _ = scenario

    class ChangedInputs(Fixer):
        async def revise(self, seen, text, focus):
            other = content_store.load(seen.id)
            other.handoff.constraints += " Новое ограничение заказчика."
            content_store.save(other)
            return await super().revise(seen, text, focus)

    monkeypatch.setattr(content_api.settings, "writer", ChangedInputs)
    with TestClient(app_module.app) as client:
        _, url, result = proposal(client, draft, report)
        assert result["state"] == "error" and not result["patches"]
        assert client.post(url + "/apply").status_code == 409
        assert content_store.load(draft.id).tasks[0].steps == draft.tasks[0].steps
