"""Source-bound replies resume an attempt without modifying the approved task contract."""
import json
from uuid import uuid4

from fastapi.testclient import TestClient
from project_generator_lab import app as app_module
from project_generator_lab.content import api as content_api
from project_generator_lab.content import store as content_store
from project_generator_lab.content.models import ContentRevision
from project_generator_lab.core.llm import CallMetrics
from project_generator_lab.engagement import repair_guard, repairs
from project_generator_lab.evaluation.snapshot import build
from project_generator_lab.tests.engagement.test_repairs import Fixer, proposal, wait
from project_generator_lab.tests.engagement.test_repairs import scenario as _scenario

repair_scenario = _scenario


class AskingWriter(Fixer):
    def __init__(self):
        self.requests = []

    async def revise(self, draft, text, focus):
        data = json.loads(text)
        self.requests.append(data)
        if not data["methodologist_clarifications"]:
            return ContentRevision(reply="Где находится схема входных данных?", changes=[]), CallMetrics("fake", 1, 1, 1)
        return await super().revise(draft, text, focus)


def reply_body(source, parent):
    return {"request_id": str(uuid4()), "report_id": source.id, "criterion": "E2",
            "snapshot_digest": source.snapshot.digest, "responds_to": parent["id"], "target_parts": [],
            "clarification": {"answer": "Схему выдаём вместе с данными.", "sources": [
                {"title": "Описание набора", "reference": "https://example.org/schema", "text": "В схеме указаны ключ заказа, время и статус."}]}}


def test_reply_is_saved_linked_idempotent_and_reaches_writer_and_later_checks(repair_scenario, monkeypatch):
    draft, source, _ = repair_scenario
    writer = AskingWriter()
    monkeypatch.setattr(content_api.settings, "writer", lambda: writer)
    before = content_store.path(draft.id).read_bytes()
    with TestClient(app_module.app) as client:
        _, parent_url, parent = proposal(client, draft, source)
        assert parent["state"] == "needs_input"
        parent_bytes = repairs.folder(draft.id).joinpath(parent["id"] + ".json").read_bytes()
        body = reply_body(source, parent)
        response = client.post(f"/api/content/{draft.id}/engagement/repairs", json=body)
        assert response.status_code == 202, response.text
        url = f"/api/content/{draft.id}/engagement/repairs/{body['request_id']}"
        child = wait(client, url, {"proposing"})
        assert child["state"] == "proposed" and child["responds_to"] == parent["id"]
        assert "ключ заказа" in writer.requests[-1]["methodologist_clarifications"]
        assert len(child["clarifications"]) == 1 and child["preservation"]["context_digest"]
        assert content_store.path(draft.id).read_bytes() == before
        assert client.post(f"/api/content/{draft.id}/engagement/repairs", json=body).status_code == 202
        assert len(writer.requests) == 2
        changed_body = json.loads(json.dumps(body))
        changed_body["clarification"]["answer"] = "Другой ответ."
        assert client.post(f"/api/content/{draft.id}/engagement/repairs", json=changed_body).status_code == 409
        assert client.post(url + "/apply").status_code == 202
        done = wait(client, url, {"applying", "applied", "checking"})
        assert done["state"] == "complete", done
        current = content_store.load(draft.id)
        assert current.handoff == draft.handoff
        assert any(u.id.startswith("clarification:") and "example.org/schema" in u.text
                   for u in build(current, repairs.evaluation.context(draft.id)).units)
        assert repairs.folder(draft.id).joinpath(parent["id"] + ".json").read_bytes() == parent_bytes
        assert client.get(parent_url).json()["state"] == "needs_input"


def test_source_and_parent_are_required_and_unknown_source_is_not_fetched(repair_scenario, monkeypatch):
    draft, source, _ = repair_scenario
    writer = AskingWriter()
    monkeypatch.setattr(content_api.settings, "writer", lambda: writer)
    with TestClient(app_module.app) as client:
        _, _, parent = proposal(client, draft, source)
        body = reply_body(source, parent)
        body["clarification"]["sources"] = []
        assert client.post(f"/api/content/{draft.id}/engagement/repairs", json=body).status_code == 422
        body = reply_body(source, parent)
        body["responds_to"] = str(uuid4())
        assert client.post(f"/api/content/{draft.id}/engagement/repairs", json=body).status_code == 404
        body.pop("responds_to")
        assert client.post(f"/api/content/{draft.id}/engagement/repairs", json=body).status_code == 422
        assert len(writer.requests) == 1


def test_changed_clarification_cannot_reuse_a_previous_guard(repair_scenario, monkeypatch):
    draft, source, _ = repair_scenario
    monkeypatch.setattr(content_api.settings, "writer", AskingWriter)
    with TestClient(app_module.app) as client:
        _, _, parent = proposal(client, draft, source)
        body = reply_body(source, parent)
        client.post(f"/api/content/{draft.id}/engagement/repairs", json=body)
        url = f"/api/content/{draft.id}/engagement/repairs/{body['request_id']}"
        wait(client, url, {"proposing"})
        repair = repairs.load(draft.id, body["request_id"])
        repair.clarifications[0].answer += " Изменённый источник после проверки."
        repairs.save(repair)
        before = content_store.path(draft.id).read_bytes()
        assert client.post(url + "/apply").status_code == 409
        assert content_store.path(draft.id).read_bytes() == before
        assert repair.preservation.version == repair_guard.VERSION
