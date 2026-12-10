"""Regression coverage for the human-only, compare-before-write task editor."""

from uuid import uuid4

from fastapi.testclient import TestClient
from project_generator_lab import app as lab
from project_generator_lab.content import store
from project_generator_lab.tests.content.test_parts import complete_draft


def test_field_proposal_retry_scope_and_stale_write(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "CONTENT_DIR", tmp_path)
    draft = complete_draft()
    draft.id = str(uuid4())
    store.save(draft)
    endpoint = f"/api/content/{draft.id}/tasks/2/field-proposal"
    before = draft.tasks[1].result
    body = {"field": "result", "before": before, "value": "Сдать описание результата.", "request_id": str(uuid4())}

    with TestClient(lab.app) as client:
        # Returning the same proposal after a lost acknowledgement cannot change any task.
        initial = client.post(endpoint, json=body)
        assert initial.status_code == 200
        proposal = initial.json()["messages"][-1]
        retried = client.post(endpoint, json=body)
        assert retried.status_code == 200 and retried.json()["messages"] == initial.json()["messages"]
        assert [(p["part"], p["field"]) for p in proposal["patches"]] == [("task:2", "result")]
        assert store.load(draft.id).tasks == draft.tasks
        assert client.post(endpoint, json={**body, "value": "Текст из другой вкладки"}).status_code == 409
        # A stale value, an unknown field and an absent task cannot be applied.
        assert client.post(endpoint, json={**body, "request_id": str(uuid4()), "before": "Устарело"}).status_code == 409
        assert client.post(endpoint, json={**body, "field": "number"}).status_code == 422
        assert client.post(endpoint.replace("/2/", "/12/"), json={**body, "request_id": str(uuid4())}).status_code == 404
        decision = f"/api/content/{draft.id}/messages/{proposal['id']}/decision"
        assert client.post(decision, json={"verdict": "apply"}).status_code == 200
        expected = draft.model_copy(deep=True)
        expected.tasks[1].result = body["value"]
        after = store.load(draft.id)
        assert after.tasks == expected.tasks and after.handoff == draft.handoff
        assert client.post(endpoint, json={**body, "request_id": str(uuid4())}).status_code == 409
        assert client.post(decision, json={"verdict": "revert"}).status_code == 200
        assert store.load(draft.id).tasks == draft.tasks
