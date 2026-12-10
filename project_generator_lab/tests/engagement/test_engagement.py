"""E diagnostics never grade, gate or mutate the generated project or core evaluation."""
import asyncio
import json
import time
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from project_generator_lab import app as app_module
from project_generator_lab.content import store as content_store
from project_generator_lab.core.llm import CallMetrics, ModelClient, ModelUnavailable
from project_generator_lab.engagement import api, engine, registry, store
from project_generator_lab.engagement.models import Assessment, Batch, EngagementReport
from project_generator_lab.evaluation import engine as core_engine
from project_generator_lab.evaluation import registry as core_registry
from project_generator_lab.evaluation import store as core_store
from project_generator_lab.evaluation.context import pack
from project_generator_lab.evaluation.inputs import Fact, contract
from project_generator_lab.evaluation.models import Context, Evidence, EvidenceRequest, Unit
from project_generator_lab.evaluation.policy import summary as core_summary
from project_generator_lab.evaluation.snapshot import build


def initial(draft):
    return engine.initial(draft.id, draft.owner_id, build(draft, Context(full_sources=True, curriculum_available=True)), "test-reviewer")


class Reviewer(ModelClient):
    """Deterministic adapter with visible-source witnesses, independent of the scoring policy."""
    def __init__(self, fail_at=None, request=False, risk=False):
        self.calls = []
        self.fail_at = fail_at
        self.request = request
        self.risk = risk

    async def generate(self, schema, system, payload):
        data = json.loads(payload)
        self.calls.append(data)
        if len(self.calls) == self.fail_at:
            raise ModelUnavailable("temporary test outage")
        if self.request and len(self.calls) == 1:
            return schema(requests=[EvidenceRequest(unit="task:1:steps", mode="lines", start=1, end=2)]), CallMetrics("test", 1, 1, 1)
        witness = next(u for u in data["units"] if u["id"] == "task:1:steps")
        return schema(results=[Assessment(criterion=c["id"], state="risk" if self.risk else "supported",
            reason="Конкретный фрагмент требует обсуждения." if self.risk else "В задании есть наблюдаемое основание.",
            evidence=[Evidence(unit=witness["id"], quote=witness["text"][:80])],
            suggestion="Предложить участнику обосновать выбранный способ на данных кейса." if self.risk else "")
            for c in data["supplied_criteria"]]), CallMetrics("test", elapsed_ms=5, input_tokens=100, output_tokens=30)


def wait(client, run_id):
    for _ in range(150):
        response = client.get(f"/api/content/{run_id}/engagement")
        assert response.status_code == 200
        result = response.json()
        if result.get("state") != "running":
            return result
        time.sleep(.01)
    raise AssertionError("E diagnostics did not finish")


def test_profile_is_separate_and_does_not_require_fiction_or_artificial_difficulty():
    profile = registry.load()
    assert [c.id for c in profile.criteria] == [f"E{n}" for n in range(1, 7)]
    assert len(core_registry.load().criteria) == 56
    prompt = engine.PROMPT.read_text(encoding="utf-8")
    assert "без сюжета" in prompt and "исходным ОР/ограничениям" in prompt
    assert "Отсутствие информации\nне является риском" in prompt


def test_analysis_and_critic_read_the_same_snapshot_without_altering_content_or_core_report(draft):
    before = content_store.path(draft.id).read_bytes()
    baseline = core_engine.initial(draft, build(draft, Context(full_sources=True)), "test", True)
    core_store.save(baseline)
    previous = core_store.latest(draft.id)
    assert previous is not None
    previous_core = previous.model_dump_json()
    recommendation = core_summary(baseline)
    report = initial(draft)
    reviewer = Reviewer(risk=True)
    asyncio.run(engine.run(report, reviewer))
    assert report.state == "complete" and report.phase == "done" and report.completed_at
    assert [c["phase"] for c in reviewer.calls] == ["analysis", "critique"]
    assert "proposals" not in reviewer.calls[0] and len(reviewer.calls[1]["proposals"]) == 6
    assert reviewer.calls[0]["project_snapshot"] == reviewer.calls[1]["project_snapshot"]
    assert all(v.state == "risk" and v.suggestion and v.evidence for v in report.verdicts)
    assert report.calls == 2 and report.input_tokens == 200
    assert content_store.path(draft.id).read_bytes() == before
    after = core_store.latest(draft.id)
    assert after is not None and after.model_dump_json() == previous_core
    assert core_summary(baseline) == recommendation
    data = report.model_dump()
    assert not {"score", "mark", "blockers", "recommendation"}.intersection(data)
    assert all("mark" not in v and "confirmed_blocker" not in v for v in data["verdicts"])
    assert engine.summary(report, False)["blocks_workflow"] is False


@pytest.mark.parametrize("bad", ["invented_quote", "plan_only", "missing_fix", "duplicate", "missing"])
def test_unsupported_observations_do_not_become_verified_project_defects(draft, bad):
    report = initial(draft)
    packed = pack(report.snapshot, [], [], engine.MAX_CONTEXT)
    evidence = Evidence(unit="task:1:steps", quote=packed.visible["task:1:steps"][0][:80])
    value = Assessment(criterion="E2", state="risk", reason="Утверждение модели", evidence=[evidence], suggestion="Проверяемая правка")
    if bad == "invented_quote":
        value.evidence[0].quote = "Несуществующий фрагмент, придуманный проверяющим."
    if bad == "plan_only":
        unit = next(u for u in report.snapshot.units if u.id == "handoff")
        value.evidence = [Evidence(unit=unit.id, quote=unit.text[:80])]
    if bad == "missing_fix":
        value.suggestion = ""
    values = [] if bad == "missing" else [value, value] if bad == "duplicate" else [value]
    checked = engine.checked(Batch(results=values), report, packed)[1]
    assert checked.state == ("error" if bad in {"duplicate", "missing"} else "unverified")
    if bad == "invented_quote":
        assert not checked.evidence


def test_missing_audience_is_an_input_question_not_a_negative_grade(draft):
    report = initial(draft)
    inputs = contract(report.snapshot)
    assert inputs is not None
    inputs.audience = Fact()
    report.snapshot.units = [inputs.unit() if u.id == "input:contract" else u for u in report.snapshot.units]
    reviewer = Reviewer(risk=True)
    asyncio.run(engine.run(report, reviewer))
    for value in [report.verdicts[0], report.verdicts[3]]:
        assert value.state == "no_data" and value.suggestion
    assert report.verdicts[1].state == "risk"


def test_critic_failure_resumes_only_the_unfinished_phase(draft):
    report = initial(draft)
    failed = Reviewer(fail_at=2)
    asyncio.run(engine.run(report, failed))
    assert report.phase == "critique" and report.state == "partial" and report.failed_calls == 1
    saved, _ = store.latest(draft.id)
    assert saved is not None
    assert len(saved.proposals) == 6
    resumed = Reviewer()
    asyncio.run(engine.run(saved, resumed))
    assert len(resumed.calls) == 1 and resumed.calls[0]["phase"] == "critique"
    assert saved.state == "complete" and saved.id == report.id


def test_on_demand_reading_is_bounded_and_saved_for_a_resumed_critic(draft):
    report = initial(draft)
    reviewer = Reviewer(request=True)
    asyncio.run(engine.run(report, reviewer))
    assert len(reviewer.calls) == 3 and report.state == "complete"
    assert report.fragments and reviewer.calls[1]["evidence_fragments"]
    assert reviewer.calls[2]["evidence_fragments"] == reviewer.calls[1]["evidence_fragments"]


def test_oversized_mandatory_context_fails_explicitly_before_a_paid_call(draft):
    report = initial(draft)
    report.snapshot.units.append(Unit(id="input:huge", title="Large mandatory input", kind="inputs", text="x" * engine.MAX_CONTEXT))
    reviewer = Reviewer()
    asyncio.run(engine.run(report, reviewer))
    assert not reviewer.calls and report.state == "partial"
    assert any("лимит" in note for note in report.notes)


def test_identity_tracks_content_rules_prompt_and_model(draft):
    report = initial(draft)
    assert engine.compatible(report, initial(draft))
    for field in ["model", "engine_version", "profile_digest", "prompt_digest", "owner_id", "run_id"]:
        changed = report.model_copy(update={field: "changed"})
        assert not engine.compatible(report, changed)
    draft.handoff.constraints += " Только открытые инструменты."
    assert not engine.compatible(report, initial(draft))


def test_api_owns_caches_exports_and_invalidates_results_without_secret_leaks(draft, monkeypatch):
    reviewer = Reviewer(risk=True)
    monkeypatch.setattr(api, "client_factory", lambda: reviewer)
    monkeypatch.setattr(api, "model_configuration", lambda: ("private-test-key", "unused", "test-reviewer"))
    monkeypatch.setattr(api, "reviewer_model", lambda: "test-reviewer")
    with TestClient(app_module.app) as client:
        endpoint = f"/api/content/{draft.id}/engagement"
        empty = client.get(endpoint)
        assert empty.json()["exists"] is False
        started = client.post(endpoint, json={})
        assert started.status_code == 202
        result = wait(client, draft.id)
        assert result["state"] == "complete" and result["summary"]["progress"] == 6
        assert "private-test-key" not in json.dumps(result)
        cached = client.post(endpoint, json={}).json()
        assert cached["id"] == result["id"] and len(reviewer.calls) == 2
        for kind in ["md", "json"]:
            exported = client.get(endpoint + "/export/" + kind)
            assert exported.status_code == 200 and "private-test-key" not in exported.text
        assert client.get(endpoint + "/export/exe").status_code == 404
        assert client.post(endpoint, json={"force": True}).json()["id"] != result["id"]
        wait(client, draft.id)
        assert len(reviewer.calls) == 4
        draft.handoff.constraints += " Работа офлайн."
        content_store.save(draft)
        assert client.get(endpoint).json()["summary"]["stale"]
        draft.owner_id = "foreign"
        content_store.save(draft)
        assert client.get(endpoint).status_code == 404
        assert client.post(endpoint, json={}).status_code == 404
        assert client.post(endpoint + "/stop", json={}).status_code == 404
        assert client.get(endpoint + "/export/json").status_code == 404


def test_duplicate_start_cancel_resume_and_restart_preserve_the_project(draft, monkeypatch):
    class Slow:
        calls = 0

        async def generate(self, *args):
            self.calls += 1
            await asyncio.sleep(30)

    slow = Slow()
    monkeypatch.setattr(api, "client_factory", lambda: slow)
    monkeypatch.setattr(api, "model_configuration", lambda: ("test", "unused", "test-reviewer"))
    monkeypatch.setattr(api, "reviewer_model", lambda: "test-reviewer")
    before = content_store.path(draft.id).read_bytes()
    with TestClient(app_module.app) as client:
        endpoint = f"/api/content/{draft.id}/engagement"
        first = client.post(endpoint, json={}).json()
        second = client.post(endpoint, json={}).json()
        assert first["id"] == second["id"] and slow.calls <= 1
        stopped = client.post(endpoint + "/stop", json={}).json()
        assert stopped["state"] == "interrupted" and stopped["summary"]["blocks_workflow"] is False
        monkeypatch.setattr(api, "client_factory", Reviewer)
        resumed = client.post(endpoint, json={}).json()
        assert resumed["id"] == first["id"]
        assert wait(client, draft.id)["state"] == "complete"
    assert content_store.path(draft.id).read_bytes() == before
    interrupted = initial(draft)
    store.save(interrupted)
    store.recover()
    recovered, _ = store.latest(draft.id)
    assert recovered is not None and recovered.state == "interrupted"


def test_corrupt_and_foreign_reports_are_preserved_and_never_leaked(draft):
    report = initial(draft)
    store.save(report)
    path = store.folder(draft.id) / f"{uuid4()}.json"
    path.write_text("broken", encoding="utf-8")
    loaded, warnings = store.latest(draft.id)
    assert loaded is not None and loaded.id == report.id and warnings and path.read_text() == "broken"
    store.recover()
    foreign = initial(draft)
    foreign.owner_id = "another-owner"
    store.save(foreign)
    with pytest.raises(HTTPException) as error:
        store.latest(draft.id)
    assert error.value.status_code == 404


def test_persisted_contract_has_no_quality_scalar(draft):
    report = initial(draft)
    stored = EngagementReport.model_validate_json(report.model_dump_json())
    assert stored.profile.version == "E-1.0"
    assert "score" not in stored.model_dump() and "recommendation" not in engine.summary(stored, False)


@pytest.mark.parametrize("corrected", [True, False])
def test_critic_can_correct_an_unfounded_observation_but_cannot_rubber_stamp_its_quote(draft, corrected):
    class CorrectingReviewer(Reviewer):
        async def generate(self, schema, system, payload):
            batch, metrics = await super().generate(schema, system, payload)
            if len(self.calls) == 1 or not corrected:
                batch.results[1].evidence[0].quote = "Придуманная цитата о скучном содержании."
            return batch, metrics

    report = initial(draft)
    asyncio.run(engine.run(report, CorrectingReviewer()))
    assert report.proposals[1].state == "unverified"
    assert report.verdicts[1].state == ("supported" if corrected else "unverified")
    assert bool(report.verdicts[1].evidence) is corrected


def test_prompt_is_frozen_for_a_report_even_when_the_file_is_changed(draft, tmp_path, monkeypatch):
    report = initial(draft)
    original_prompt = report.prompt_snapshot
    changed = tmp_path / "prompt.md"
    changed.write_text("Changed instructions", encoding="utf-8")
    monkeypatch.setattr(engine, "PROMPT", changed)

    class PromptReviewer(Reviewer):
        async def generate(self, schema, system, payload):
            assert system == original_prompt
            return await super().generate(schema, system, payload)

    assert not engine.compatible(report, initial(draft))
    asyncio.run(engine.run(report, PromptReviewer()))
    assert report.state == "complete"


def test_second_expansion_request_is_an_explicit_partial_result_not_an_unbounded_loop(draft):
    class AlwaysRequests(Reviewer):
        async def generate(self, schema, system, payload):
            self.calls.append(json.loads(payload))
            return schema(requests=[EvidenceRequest(unit="task:1:steps", mode="lines", start=1, end=2)]), CallMetrics("test", 1, 1, 1)

    report = initial(draft)
    reviewer = AlwaysRequests()
    asyncio.run(engine.run(report, reviewer))
    assert report.state == "partial" and len(reviewer.calls) == 2
    assert any("допустимого раунда" in note for note in report.notes)
    assert all(v.state == "pending" for v in report.verdicts)
