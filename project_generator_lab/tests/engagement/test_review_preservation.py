"""Review regressions bind semantic preservation to the exact proposed candidate."""
import json
from uuid import uuid4

from fastapi.testclient import TestClient
from project_generator_lab import app as app_module
from project_generator_lab.content import api as content_api
from project_generator_lab.content import store as content_store
from project_generator_lab.content.models import ContentChange, ContentRevision
from project_generator_lab.core.llm import CallMetrics
from project_generator_lab.engagement import repair_guard, repairs
from project_generator_lab.engagement.repair_models import Witness
from project_generator_lab.tests.engagement.test_repairs import ContractReviewer, Fixer, proposal, wait
from project_generator_lab.tests.engagement.test_repairs import scenario as _scenario

repair_scenario = _scenario


def test_conflicting_practice_replacement_cannot_be_applied(repair_scenario, monkeypatch):
    draft, source, _ = repair_scenario

    class ReplacesPractice(Fixer):
        async def revise(self, *_args):
            return ContentRevision(reply="Предложение заменяет практику", changes=[
                ContentChange(part="task:1", field="steps", value=["Прочитайте и перескажите статью."], reason="Упростить"),
                ContentChange(part="task:1", field="result", value="Устный пересказ без программы", reason="Упростить")]), CallMetrics("test", 1, 1, 1)

    class Conflict(ContractReviewer):
        async def generate(self, schema, system, payload):
            data = json.loads(payload)
            key = next(k for k in data["requirements"] if k.startswith("OR:"))
            return schema(state="conflict", reason="Вместо требуемой практики сдаётся пересказ", requirements_checked=[key], evidence=[Witness(
                requirement_id=key, source_quote=data["requirements"][key], part="task:1", field="result",
                before_quote=data["before"]["task:1"]["result"], after_quote="Устный пересказ без программы")]), CallMetrics("test", 1, 1, 1)

    monkeypatch.setattr(content_api.settings, "writer", ReplacesPractice)
    monkeypatch.setattr(repair_guard, "client_factory", Conflict)
    before = content_store.path(draft.id).read_bytes()
    with TestClient(app_module.app) as client:
        _, url, result = proposal(client, draft, source)
        assert result["preservation"]["state"] == "conflict"
        assert client.post(url + "/apply", json={"confirm_unverified_contract": True}).status_code == 422
        assert content_store.path(draft.id).read_bytes() == before


def test_unsupported_guard_requires_explicit_manual_confirmation(repair_scenario, monkeypatch):
    draft, source, _ = repair_scenario

    class Unsupported(ContractReviewer):
        async def generate(self, schema, *_args):
            return schema(state="preserved", reason="Общая уверенность без оснований", requirements_checked=[], evidence=[]), CallMetrics("test", 1, 1, 1)

    monkeypatch.setattr(repair_guard, "client_factory", Unsupported)
    before = content_store.path(draft.id).read_bytes()
    with TestClient(app_module.app) as client:
        _, url, result = proposal(client, draft, source)
        assert result["preservation"]["state"] == "unverified"
        assert client.post(url + "/apply").status_code == 409
        assert content_store.path(draft.id).read_bytes() == before
        assert client.post(url + "/apply", json={"confirm_unverified_contract": True}).status_code == 202
        done = wait(client, url, {"applying", "applied", "checking"})
        assert done["state"] == "complete" and done["contract_confirmed_at"]


def test_saved_candidate_cannot_be_changed_after_guard(repair_scenario):
    draft, source, _ = repair_scenario
    with TestClient(app_module.app) as client:
        _, url, result = proposal(client, draft, source)
        repair = repairs.load(draft.id, result["id"])
        repair.patches[0].after = ["Теперь нужен только пересказ."]
        repairs.save(repair)
        before = content_store.path(draft.id).read_bytes()
        assert client.post(url + "/apply").status_code == 409
        assert content_store.path(draft.id).read_bytes() == before


def test_ambiguous_readme_quote_requires_an_explicit_target(repair_scenario):
    draft, source, fixer = repair_scenario
    from project_generator_lab.engagement import store
    from project_generator_lab.evaluation.models import Evidence

    # A README-only sentence spanning template output cannot identify a writable part.
    risk = next(v for v in source.verdicts if v.criterion == "E2")
    unit = next(u for u in source.snapshot.units if u.id == "file:README.md")
    risk.evidence = [Evidence(unit=unit.id, quote=unit.text[:300])]
    store.save(source)
    body = {"request_id": str(uuid4()), "report_id": source.id, "criterion": "E2", "snapshot_digest": source.snapshot.digest}
    with TestClient(app_module.app) as client:
        result = client.post(f"/api/content/{draft.id}/engagement/repairs", json=body).json()
        url = f"/api/content/{draft.id}/engagement/repairs/{result['id']}"
        result = wait(client, url, {"proposing"})
        assert result["state"] == "needs_input" and fixer.calls == 0
        body.update(request_id=str(uuid4()), target_parts=["task:1"])
        result = client.post(f"/api/content/{draft.id}/engagement/repairs", json=body).json()
        result = wait(client, f"/api/content/{draft.id}/engagement/repairs/{result['id']}", {"proposing"})
        assert result["state"] == "proposed" and {p['part'] for p in result["patches"]} == {"task:1"}
