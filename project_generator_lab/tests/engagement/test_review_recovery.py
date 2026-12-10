"""Independent review regressions for stale evidence and wrong requirements rechecks."""
import pytest
from fastapi.testclient import TestClient
from project_generator_lab import app as app_module
from project_generator_lab.content import store as content_store
from project_generator_lab.engagement import api, engine, registry
from project_generator_lab.evaluation import api as evaluation
from project_generator_lab.evaluation import engine as core_engine
from project_generator_lab.evaluation import store as core_store
from project_generator_lab.evaluation.snapshot import build
from project_generator_lab.tests.engagement.test_engagement import Reviewer
from project_generator_lab.tests.engagement.test_repairs import proposal, wait
from project_generator_lab.tests.engagement.test_repairs import scenario as _scenario

repair_scenario = _scenario


def foreign_core_result(run_id, *, other_snapshot, use_model):
    """Model the existing start endpoint joining an already running, incompatible report."""
    draft = content_store.load(str(run_id)).model_copy(deep=True)
    if other_snapshot:
        draft.tasks[0].result += " Результат относится к другой редакции B."
    report = core_engine.initial(
        draft, build(draft, evaluation.context(str(run_id))),
        "test-reviewer" if use_model else "", use_model,
    )
    report.state = "complete"
    core_store.save(report)
    return {"id": report.id}


def test_wrong_snapshot_core_is_partial_and_can_resume_without_reapplying(repair_scenario, monkeypatch):
    draft, source, fixer = repair_scenario
    reviewer = Reviewer()
    monkeypatch.setattr(api, "client_factory", lambda: reviewer)
    normal_start = evaluation.start_evaluation

    async def wrong_version(run_id, _body):
        return foreign_core_result(run_id, other_snapshot=True, use_model=True)

    monkeypatch.setattr(evaluation, "start_evaluation", wrong_version)
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, source)
        assert client.post(url + "/apply").status_code == 202
        partial = wait(client, url, {"applying", "applied", "checking"})
        # The completed foreign report must never certify this repair's text.
        assert partial["state"] == "partial", partial
        wrong = core_store.latest(draft.id)
        assert wrong.snapshot.digest != build(content_store.load(draft.id), evaluation.context(draft.id)).digest
        applied = content_store.path(draft.id).read_bytes()
        e_calls = len(reviewer.calls)
        assert partial["after_digest"] and partial["checked_report_id"]

        # Once the other operation is finished, continue checks on the saved applied version.
        monkeypatch.setattr(evaluation, "start_evaluation", normal_start)
        assert client.post(url + "/apply").status_code == 202
        final = wait(client, url, {"applying", "applied", "checking"})
        assert final["state"] == "complete", final
        assert final["core_report_id"] != wrong.id
        assert content_store.path(draft.id).read_bytes() == applied
        assert len(reviewer.calls) == e_calls and fixer.calls == 1


def test_code_only_core_cannot_complete_requested_model_recheck(repair_scenario, monkeypatch):
    draft, source, _ = repair_scenario

    async def code_only(run_id, _body):
        return foreign_core_result(run_id, other_snapshot=False, use_model=False)

    monkeypatch.setattr(evaluation, "start_evaluation", code_only)
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, source)
        assert client.post(url + "/apply").status_code == 202
        result = wait(client, url, {"applying", "applied", "checking"})
        assert result["state"] == "partial", result
        assert result["after_digest"] and result["checked_report_id"]
        assert core_store.latest(draft.id).use_model is False
        assert "проверочным примером" in content_store.load(draft.id).tasks[0].steps[-1]


def test_changed_e_model_invalidates_prepared_repair(repair_scenario, monkeypatch):
    draft, source, fixer = repair_scenario
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, source)
        original = content_store.path(draft.id).read_bytes()
        monkeypatch.setattr(api, "model_configuration", lambda: ("test", "http://unused", "another-reviewer"))
        assert client.get(f"/api/content/{draft.id}/engagement").json()["summary"]["stale"] is True
        repair = client.get(url).json()
        assert repair["stale"] or repair["source_stale"], repair
        assert client.post(url + "/apply").status_code == 409
        assert content_store.path(draft.id).read_bytes() == original and fixer.calls == 1


@pytest.mark.parametrize("changed", ["profile", "prompt"])
def test_changed_e_profile_or_prompt_invalidates_prepared_repair(repair_scenario, monkeypatch, tmp_path, changed):
    draft, source, fixer = repair_scenario
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, source)
        original = content_store.path(draft.id).read_bytes()
        if changed == "profile":
            profile = registry.load().model_copy(deep=True)
            profile.version += "-review-change"
            monkeypatch.setattr(registry, "load", lambda: profile)
        else:
            prompt = tmp_path / "engagement-review-prompt.md"
            prompt.write_text(engine.PROMPT.read_text(encoding="utf-8") + "\nУточнение рубрики для проверки совместимости.\n", encoding="utf-8")
            monkeypatch.setattr(engine, "PROMPT", prompt)
        assert client.get(f"/api/content/{draft.id}/engagement").json()["summary"]["stale"] is True
        repair = client.get(url).json()
        assert repair["stale"] or repair["source_stale"], repair
        assert client.post(url + "/apply").status_code == 409
        assert content_store.path(draft.id).read_bytes() == original and fixer.calls == 1
