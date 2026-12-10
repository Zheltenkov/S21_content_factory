"""Domain-independent regressions for context, task alternatives and resumable review."""
import asyncio
import json

import pytest
from project_generator_lab.content import store as content_store
from project_generator_lab.content.writer import material_payload
from project_generator_lab.core.llm import CallMetrics, ModelUnavailable
from project_generator_lab.evaluation import critical_review, engine
from project_generator_lab.evaluation.models import Cause, EvaluationBatch, Evidence, ModelVerdict, Unit
from project_generator_lab.evaluation.policy import summary
from project_generator_lab.tests.content.test_task_scope import drafted
from project_generator_lab.tests.evaluation.test_consilium_fixes import negative, report


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(content_store, "CONTENT_DIR", tmp_path)


def test_dependent_material_receives_entities_after_the_old_prefix_boundary():
    draft = drafted()
    first = draft.materials[0]
    second = first.model_copy(update={"path": "events.jsonl", "content": ""})
    draft.materials.append(second)
    first.content = "Описание формата.\n" * 180 + "\nentity-42 -> event-93\n"
    first.status = "draft"
    payload = material_payload(draft, second.path)
    supplied = next(m for m in payload["written_materials"] if m["path"] == first.path)
    assert supplied["content"] == first.content
    assert "entity-42 -> event-93" in supplied["content"]
    assert all(m["path"] != second.path for m in payload["written_materials"])


def test_same_grounded_cause_does_not_require_the_label_to_be_a_literal_quote():
    r = report()
    quote = "Перед анализом используйте схему данных schema.pdf."
    cause = Cause(kind="missing_support", subject="схема данных", exclusive=True,
                  anchor=Evidence(unit="task:1:steps", quote=quote))
    for n in [12, 34]:
        r.verdicts[n-1].mark, r.verdicts[n-1].cause = -1, cause
    assert summary(r)["finding_count"] == 1
    assert summary(r)["findings"][0]["criteria"] == [12, 34]


def test_critical_review_is_not_blocked_by_an_unrelated_large_curriculum():
    r = report()
    r.verdicts[2].state, r.verdicts[2].mark = "pending", None
    r.snapshot.units.append(Unit(id="input:curriculum", title="Весь УП", kind="inputs",
                                 text="Тема другого проекта.\n" * 6500))

    class Reviewer:
        calls = []
        async def generate(self, schema, _prompt, payload):
            self.calls.append(schema)
            if schema is EvaluationBatch:
                return negative(r), CallMetrics("fake", 1, 1, 1)
            assert schema is critical_review.Review
            data = json.loads(payload)
            assert "Тема другого проекта." not in payload
            assert any(s["id"] == "task:1:steps" for s in data["sources"])
            assert any(s["id"] == "input:requirements" for s in data["sources"])
            return schema(decisions=[{"criterion": 3, "disposition": "unverified",
                                         "reason": "Исследовательское задание не гарантирует событие."}]), CallMetrics("fake", 1, 1, 1)

    client = Reviewer()
    asyncio.run(engine.run(r, None, client, code_findings=[]))
    assert client.calls == [EvaluationBatch, critical_review.Review]
    assert r.batch_audits[0].critical_state == "completed"


def test_limited_critical_stage_is_resumed_without_repeating_the_judge(monkeypatch):
    r = report()
    r.verdicts[2].state, r.verdicts[2].mark = "pending", None

    class Reviewer:
        calls = []
        async def generate(self, schema, _prompt, _payload):
            self.calls.append(schema)
            if schema is EvaluationBatch:
                return negative(r), CallMetrics("fake", 1, 1, 1)
            return schema(decisions=[{"criterion": 3, "disposition": "unverified", "reason": "Доказательств недостаточно."}]), CallMetrics("fake", 1, 1, 1)

    client = Reviewer()
    monkeypatch.setattr(critical_review, "MAX_REVIEW_CHARS", 100)
    asyncio.run(engine.run(r, None, client, code_findings=[]))
    assert r.state == "partial" and r.batch_audits[0].critical_state == "limited"
    assert not r.batch_audits[0].critical_checked
    previous = r.model_copy(deep=True)
    monkeypatch.setattr(critical_review, "MAX_REVIEW_CHARS", 120000)
    resumed = report()
    resumed.verdicts[2].state, resumed.verdicts[2].mark = "pending", None
    asyncio.run(engine.run(resumed, None, client, previous=previous, code_findings=[]))
    assert client.calls == [EvaluationBatch, critical_review.Review]
    assert resumed.batch_audits[0].critical_state == "completed"
    assert resumed.batch_audits[0].finished


def test_failed_critical_stage_keeps_the_first_judgment_for_retry():
    r = report()
    r.verdicts[2].state, r.verdicts[2].mark = "pending", None

    class Reviewer:
        calls = []
        failed = False
        async def generate(self, schema, _prompt, _payload):
            self.calls.append(schema)
            if schema is EvaluationBatch:
                return negative(r), CallMetrics("fake", 1, 1, 1)
            if not self.failed:
                self.failed = True
                raise ModelUnavailable("temporary review outage")
            return schema(decisions=[{"criterion": 3, "disposition": "unverified", "reason": "Нужен проверенный источник."}]), CallMetrics("fake", 1, 1, 1)

    client = Reviewer()
    asyncio.run(engine.run(r, None, client, code_findings=[]))
    assert r.state == "partial" and not r.batch_audits[0].finished
    resumed = report()
    resumed.verdicts[2].state, resumed.verdicts[2].mark = "pending", None
    asyncio.run(engine.run(resumed, None, client, previous=r, code_findings=[]))
    assert client.calls.count(EvaluationBatch) == 1
    assert resumed.batch_audits[0].critical_state == "completed"


@pytest.mark.parametrize("supported", [True, False])
def test_task_checklist_mismatch_requires_a_separate_grounded_comparison(supported):
    from project_generator_lab.evaluation.task_alignment import Comparison

    r = report()
    r.verdicts[25].state, r.verdicts[25].mark = "pending", None
    r.snapshot.units.append(Unit(id="file:check-list.yml", title="Проверка", kind="checklist",
                                 text="Пир принимает подтверждение наличия или отсутствия события."))
    if supported:
        r.snapshot.units[2].text = "Работающий сервис возвращает корректный ответ на каждый допустимый запрос."
        r.snapshot.units[-1].text = "Достаточно приложить описание неудачной попытки; работающий сервис не нужен."
    requirement = Evidence(unit="task:1:expected", quote=r.snapshot.units[2].text)
    check = Evidence(unit="file:check-list.yml", quote=r.snapshot.units[-1].text)

    class Reviewer:
        calls = []
        async def generate(self, schema, _prompt, payload):
            self.calls.append(schema)
            if schema is EvaluationBatch:
                return schema(results=[ModelVerdict(criterion=26, state="assessed", mark=-1,
                    reason="Первый судья заявил расхождение.", evidence=[requirement, check])]), CallMetrics("fake", 1, 1, 1)
            assert schema is Comparison
            assert r.snapshot.units[2].text in payload
            return schema(disposition="supported" if supported else "refuted", reason="Проверены условия задания и проверки.",
                          requirement=requirement, check=check), CallMetrics("fake", 1, 1, 1)

    client = Reviewer()
    asyncio.run(engine.run(r, None, client, code_findings=[]))
    v = r.verdicts[25]
    assert client.calls == [EvaluationBatch, Comparison]
    assert (v.state, v.mark) == (("assessed", -1) if supported else ("unverified", None))
    assert r.batch_audits[0].original.results[0].mark == -1
    assert r.batch_audits[0].alignment_state == "completed"


def test_material_context_overflow_does_not_spend_a_model_call(monkeypatch):
    from project_generator_lab.content import writer

    draft = drafted()
    calls = []

    class Client:
        async def generate(self, *_args):
            calls.append("paid")
            raise AssertionError("Oversized context must not reach the provider")

    monkeypatch.setattr(writer, "MAX_MATERIAL_CONTEXT_CHARS", 100)
    with pytest.raises(ModelUnavailable, match="контекст не обрезан"):
        asyncio.run(writer.Writer(Client()).material(draft, draft.materials[0].path))
    assert not calls


def test_legacy_generation_keeps_the_payload_shape_but_also_receives_full_sources():
    draft = drafted("0.12")
    first = draft.materials[0]
    first.content = "данные" * 400
    draft.materials.append(first.model_copy(update={"path": "next.txt", "content": ""}))
    sent = material_payload(draft, "next.txt")["written_materials"][0]
    assert sent["start"] == first.content and "content" not in sent


@pytest.mark.parametrize("bad_binding", ["intended_requirement", "another_task", "invisible_quote"])
def test_second_judge_cannot_keep_a_negative_26_using_wrong_or_unseen_roles(bad_binding):
    from project_generator_lab.evaluation.models import BatchAudit, TaskComparison

    r = report()
    requirement = Evidence(unit="task:1:expected", quote=r.snapshot.units[2].text)
    check = Evidence(unit="task:1:peer_checks", quote=r.snapshot.units[4].text)
    visible = {u.id: [u.text] for u in r.snapshot.units}
    if bad_binding == "intended_requirement":
        requirement = Evidence(unit="input:requirements", quote=r.snapshot.units[0].text)
    elif bad_binding == "another_task":
        r.snapshot.units.append(Unit(id="task:2:check", title="Другая работа", kind="tasks", text="Пир проверяет результат второй работы."))
        check = Evidence(unit="task:2:check", quote=r.snapshot.units[-1].text)
        visible[check.unit] = [check.quote]
    else:
        visible.pop(requirement.unit)
    batch = EvaluationBatch(results=[ModelVerdict(criterion=26, state="assessed", mark=-1,
        reason="Предполагаемое расхождение.", evidence=[Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)])])
    audit = BatchAudit(criteria=[26], original=batch, corrected=batch.model_copy(deep=True), alignment_state="completed",
                       alignment=TaskComparison(disposition="supported", reason="Второй судья ошибся в привязке.", requirement=requirement, check=check),
                       alignment_visible=visible)
    engine.accept(r, batch, [26], {u.id: [u.text] for u in r.snapshot.units}, audit=audit)
    assert r.verdicts[25].state == "unverified" and r.verdicts[25].mark is None


def test_critical_requirement_not_shown_to_the_reviewer_cannot_confirm_a_blocker():
    r = report()
    r.verdicts[2].state, r.verdicts[2].mark = "pending", None
    hidden = Unit(id="input:curriculum", title="Другой контекст", kind="inputs", text="Всегда предъявлять успешное событие.")
    r.snapshot.units.append(hidden)

    class Reviewer:
        async def generate(self, schema, _prompt, payload):
            if schema is EvaluationBatch:
                return negative(r), CallMetrics("fake", 1, 1, 1)
            assert hidden.text not in payload
            return schema(decisions=[{"criterion": 3, "disposition": "confirmed", "reason": "Модель сослалась на непредъявленное условие.",
                "requirement": {"unit": hidden.id, "quote": hidden.text},
                "evidence": [{"unit": "task:1:steps", "quote": r.snapshot.units[1].text}]}]), CallMetrics("fake", 1, 1, 1)

    asyncio.run(engine.run(r, None, Reviewer(), code_findings=[]))
    assert not r.verdicts[2].confirmed_blocker and r.verdicts[2].state == "unverified"


def test_completed_critical_claim_is_not_repaid_when_another_claim_fails():
    r = report()
    for n in [3, 21]:
        r.verdicts[n-1].state, r.verdicts[n-1].mark = "pending", None

    class Reviewer:
        judged = 0
        reviewed = []
        failed = False
        async def generate(self, schema, _prompt, payload):
            if schema is EvaluationBatch:
                self.judged += 1
                batch = negative(r)
                batch.results.append(batch.results[0].model_copy(update={"criterion": 21}))
                return batch, CallMetrics("fake", 1, 1, 1)
            n = json.loads(payload)["candidates"][0]["criterion"]
            self.reviewed.append(n)
            if n == 21 and not self.failed:
                self.failed = True
                raise ModelUnavailable("retry only this claim")
            return schema(decisions=[{"criterion": n, "disposition": "unverified", "reason": "Критичность не доказана."}]), CallMetrics("fake", 1, 1, 1)

    client = Reviewer()
    asyncio.run(engine.run(r, None, client, code_findings=[]))
    assert r.batch_audits[0].critical_completed == [3] and not r.batch_audits[0].finished
    resumed = report()
    for n in [3, 21]:
        resumed.verdicts[n-1].state, resumed.verdicts[n-1].mark = "pending", None
    asyncio.run(engine.run(resumed, None, client, previous=r, code_findings=[]))
    assert client.judged == 1 and client.reviewed == [3, 21, 21]
    assert resumed.batch_audits[0].critical_completed == [3, 21]


def test_old_report_without_secondary_stage_fields_remains_readable():
    from project_generator_lab.core.contracts import STORED_SCHEMA
    from project_generator_lab.core.storage import parse_stored
    from project_generator_lab.evaluation.models import BatchAudit, Evaluation

    r = report()
    r.schema_version = 9
    r.batch_audits = [BatchAudit(criteria=[3], original=negative(r), corrected=negative(r))]
    data = json.loads(r.model_dump_json())
    for key in ["alignment", "alignment_state", "alignment_visible", "critical_state", "critical_completed", "critical_visible"]:
        del data["batch_audits"][0][key]
    parsed = parse_stored(Evaluation, json.dumps(data, ensure_ascii=False))
    assert parsed.schema_version == STORED_SCHEMA
    assert parsed.batch_audits[0].critical_state == "not_requested"
    assert parsed.batch_audits[0].original == r.batch_audits[0].original
