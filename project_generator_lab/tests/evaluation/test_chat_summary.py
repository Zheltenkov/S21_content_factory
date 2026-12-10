"""The chat and full report must describe the same project version."""
import asyncio
from uuid import UUID

from fastapi.testclient import TestClient
from project_generator_lab import app as app_module
from project_generator_lab.content import store as content_store
from project_generator_lab.core.access import current_owner
from project_generator_lab.evaluation import api, engine, store
from project_generator_lab.evaluation.models import Context
from project_generator_lab.evaluation.snapshot import build
from project_generator_lab.tests.content.test_corpus_and_batch import new_draft
from project_generator_lab.tests.content.test_parts import complete_draft


def test_chat_summary_has_dashboard_parity_and_excludes_source_text(tmp_path, monkeypatch):
    monkeypatch.setattr(content_store, "CONTENT_DIR", tmp_path)
    monkeypatch.setattr(api, "context_provider", lambda _: Context())
    draft = new_draft()
    content_store.save(draft)
    resource = f"/api/content/{draft.id}/evaluation"
    with TestClient(app_module.app) as client:
        assert client.get(resource + "/chat").json()["exists"] is False
        report = engine.initial(draft, build(draft, Context()), "", False)
        asyncio.run(engine.run(report, draft, None))
        full = client.get(resource).json()
        compact = client.get(resource + "/chat").json()
        for key in ("id", "state", "model_ready", "use_model", "progress", "total"):
            assert compact[key] == full[key]
        assert compact["snapshot"] == {k: full["snapshot"][k] for k in ("digest", "approved_files")}
        for key in ("assessed", "applicable", "recommendation", "stale", "coverage_percent", "stage", "counts"):
            assert compact["summary"][key] == full["summary"][key]
        assert compact["summary"]["stale"] is False
        assert [f["id"] for f in compact["summary"]["findings"]] == [f["id"] for f in full["summary"]["findings"]]
        assert [(v["criterion"], v["state"], v["mark"]) for v in compact["summary"]["criteria"]] == [
            (v["criterion"], v["state"], v["mark"]) for v in full["verdicts"] if v["criterion"] <= 40
        ]
        # Legacy partials can become ungraded under the current policy; the two screens must agree.
        rows = compact["summary"]["criteria"]
        assert compact["summary"]["assessed"] == sum(r["state"] == "assessed" for r in rows)
        ungraded = [r for r in rows if r["state"] not in {"assessed", "not_applicable"}]
        assert len(ungraded) == compact["summary"]["unverified"]
        assert all(r["reason"] == full["verdicts"][r["criterion"] - 1]["reason"] and r["mark"] is None for r in ungraded)
        assert any(r["reason"] for r in ungraded)
        expert = compact["summary"]["expert_notes"]
        assert [v["criterion"] for v in expert] == list(range(41, 57))
        assert all("mark" not in v for v in expert)
        assert "verdicts" not in compact and "batch_audits" not in compact
        assert len(client.get(resource + "/chat").content) < len(client.get(resource).content)

        # Changing only the context can invalidate a report even with the same content.
        monkeypatch.setattr(api, "context_provider", lambda _: Context(limitations=["Другие исходные данные."]))
        assert client.get(resource + "/chat").json()["summary"]["stale"] is True
    assert store.latest(draft.id).snapshot.digest == report.snapshot.digest


def test_chat_report_is_private(tmp_path, monkeypatch):
    import pytest
    from fastapi import HTTPException

    monkeypatch.setattr(content_store, "CONTENT_DIR", tmp_path)
    draft = new_draft()
    content_store.save(draft)
    token = current_owner.set("another-owner")
    try:
        with pytest.raises(HTTPException) as error:
            asyncio.run(api.chat_evaluation(UUID(draft.id)))
        assert error.value.status_code == 404
    finally:
        current_owner.reset(token)


def test_generic_continue_at_final_review_offers_choices_without_starting_work():
    from project_generator_lab.content.api import go_on

    draft = complete_draft()
    for review in (draft.review, None):
        draft.review = review
        result = go_on(draft)
        assert result.job is None and "56 критериям" in result.text
        assert draft.assembled_at is None and not draft.busy
