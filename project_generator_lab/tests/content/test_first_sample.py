"""A real writer/contract path starts with one task; presentation defaults never approve content."""

import json
from uuid import uuid4

import pytest
from project_generator_lab.content import api as content_api
from project_generator_lab.content import sample, store
from project_generator_lab.content.handoff import HandoffUnavailable
from project_generator_lab.content.models import ContentDraft
from project_generator_lab.core.storage import parse_stored
from project_generator_lab.tests.content.fixtures import handoff_fixture, wait_idle
from project_generator_lab.tests.content.test_route import client as client
from project_generator_lab.tests.content.test_route import model as model
from project_generator_lab.tests.content.test_route import reviewer as reviewer
from project_generator_lab.tests.content.test_route import search as search


def start_sample(client, run_id):
    response = client.post(f"/api/content/{run_id}/start-sample")
    assert response.status_code == 200, response.text
    return wait_idle(client, run_id)


def test_one_guarded_task_precedes_style_title_and_theory_calls(client, model):
    run_id = str(uuid4())
    state = start_sample(client, run_id)
    assert state["sample_first"] and len(state["tasks"]) == 1
    assert state["tasks"][0]["number"] == 1 and state["tasks"][0]["status"] == "draft"
    assert state["next_step"]["action"] == "approve_task"
    assert state["summary"]["status"] == state["style"]["status"] == "draft"
    assert state["theory_plan"] is None
    names = [name for name, _, _ in model.calls]
    assert names[0] == "TaskDraft"
    assert not {"StyleDraft", "SummaryDraft", "TheoryPlanDraft", "TheoryDraft", "CriticReport"}.intersection(names)
    assert state["task_guard_audits"] and state["task_guard_audits"][0]["state"] == "aligned"
    assert state["handoff"] == handoff_fixture(run_id).model_dump(mode="json")
    assert content_api.focus(store.load(run_id)) == "task:1"


def test_second_click_while_writing_reuses_the_saved_job(client, model):
    model.delay = 0.05
    run_id = str(uuid4())
    response = client.post(f"/api/content/{run_id}/start-sample")
    assert response.status_code == 200 and response.json()["busy"]
    assert client.post(f"/api/content/{run_id}/start-sample").status_code == 200
    state = wait_idle(client, run_id)
    assert len(state["tasks"]) == 1
    assert len([name for name, _, _ in model.calls if name == "TaskDraft"]) == 1


def test_retry_and_reopening_do_not_rewrite_first_task(client, model):
    run_id = str(uuid4())
    before = start_sample(client, run_id)
    calls = len(model.calls)
    after = start_sample(client, run_id)
    assert after["tasks"] == before["tasks"] and len(model.calls) == calls
    assert after["messages"] == before["messages"]


def test_sample_approval_only_approves_task_then_resumes_existing_route(client, model):
    run_id = str(uuid4())
    before = start_sample(client, run_id)
    calls = len(model.calls)
    response = client.post(f"/api/content/{run_id}/advance", json={"action": "approve_task", "number": 1})
    assert response.status_code == 200, response.text
    after = wait_idle(client, run_id)
    assert len(model.calls) == calls
    assert after["tasks"][0]["status"] == "approved"
    assert after["summary"]["status"] == after["style"]["status"] == "draft"
    assert after["next_step"]["action"] == "approve_style"
    assert after["handoff"] == before["handoff"]
    # Resuming style/title decisions must retain the accepted sample exactly.
    for action in ("approve_style", "approve_summary"):
        assert client.post(f"/api/content/{run_id}/advance", json={"action": action}).status_code == 200
    resumed = wait_idle(client, run_id)
    assert resumed["tasks"][0] == after["tasks"][0]
    assert not any(name == "TaskDraft" and payload["planned_task"]["number"] == 1
                   for name, _, payload in model.calls[calls:])


def test_ordinary_draft_is_never_replaced_by_sample_route(client):
    run_id = str(uuid4())
    client.post(f"/api/content/{run_id}/start")
    wait_idle(client, run_id)
    path = store.path(run_id)
    before = path.read_bytes()
    assert client.post(f"/api/content/{run_id}/start-sample").status_code == 409
    assert path.read_bytes() == before


def test_unapproved_concept_cannot_start_sample(client, model, monkeypatch):
    def unapproved(_run_id):
        raise HandoffUnavailable("Сначала согласуйте замысел")

    monkeypatch.setattr(content_api.settings, "handoff", unapproved)
    run_id = str(uuid4())
    assert client.post(f"/api/content/{run_id}/start-sample").status_code == 409
    assert not store.exists(run_id) and not model.calls


def test_provider_failure_leaves_saved_inputs_and_explicit_retry(client, model):
    model.fail_on.add("TaskDraft")
    run_id = str(uuid4())
    failed = start_sample(client, run_id)
    assert not failed["tasks"] and failed["next_step"]["action"] == "write_task"
    assert failed["handoff"] == handoff_fixture(run_id).model_dump(mode="json")
    model.fail_on.clear()
    response = client.post(f"/api/content/{run_id}/advance", json={"action": "write_task", "number": 1})
    assert response.status_code == 200
    assert len(wait_idle(client, run_id)["tasks"]) == 1


@pytest.mark.parametrize("profile", ["quest", "legend", ""])
def test_display_defaults_do_not_invent_approval_or_lose_handoff(profile):
    given = handoff_fixture("sample")
    given.style_profile = profile
    given.description = "Описание из брифа. " * 300
    draft = ContentDraft(id="sample", owner_id="local", handoff=given, content_version="0.14", prompt_snapshots={})
    original = draft.handoff.model_dump_json()
    number = sample.seed(draft)
    assert number == given.tasks[0].number and draft.style is not None and draft.summary is not None
    assert draft.style.profile == (profile or "legend")
    assert draft.style.status == draft.summary.status == "draft"
    assert draft.handoff.model_dump_json() == original
    assert len(draft.summary.annotation) <= 3000 and draft.theory_plan is None
    old = json.loads(draft.model_dump_json())
    old["schema_version"] = 13
    del old["sample_first"]
    assert not parse_stored(ContentDraft, json.dumps(old)).sample_first


def test_missing_configuration_and_empty_plan_leave_no_partial_draft(client, model, monkeypatch):
    run_id = str(uuid4())
    monkeypatch.setattr(content_api, "model_configuration", lambda: ("", "unused", "fake-model"))
    assert client.post(f"/api/content/{run_id}/start-sample").status_code == 503
    assert not store.exists(run_id) and not model.calls
    monkeypatch.setattr(content_api, "model_configuration", lambda: ("test-key", "unused", "fake-model"))
    empty = handoff_fixture(run_id)
    empty.tasks = []
    monkeypatch.setattr(content_api.settings, "handoff", lambda _: empty)
    assert client.post(f"/api/content/{run_id}/start-sample").status_code == 409
    assert not store.exists(run_id) and not model.calls


def test_sample_follows_handoff_order_instead_of_assuming_number_one():
    given = handoff_fixture("ordered")
    given.tasks = list(reversed(given.tasks))
    given.description = ""
    draft = ContentDraft(id="ordered", owner_id="local", handoff=given, content_version="0.14", prompt_snapshots={})
    assert sample.seed(draft) == given.tasks[0].number
    assert draft.summary is not None and len(draft.summary.annotation) >= 20
