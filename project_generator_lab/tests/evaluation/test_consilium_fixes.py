"""Synthetic domains test the rules, not the wording or grades of the live example."""
import asyncio

import pytest
from project_generator_lab.content import store as content_store
from project_generator_lab.core.llm import CallMetrics
from project_generator_lab.evaluation import citations, critical_review, engine
from project_generator_lab.evaluation.context import Packed
from project_generator_lab.evaluation.models import (
    BatchAudit,
    Cause,
    CriticalDecision,
    EvaluationBatch,
    Evidence,
    ModelVerdict,
    OutcomeMapping,
    Snapshot,
    Unit,
)
from project_generator_lab.evaluation.policy import summary
from project_generator_lab.evaluation.repository import Identity


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(content_store, "CONTENT_DIR", tmp_path)


def report():
    units = [Unit(id="input:requirements", title="Требования", kind="inputs", text="Проверьте, наступило ли событие. Перед анализом используйте схему данных schema.pdf."),
        Unit(id="task:1:steps", title="Действие", kind="tasks", part="task:1", text="Проверьте, наступило ли событие. Перед анализом используйте схему данных schema.pdf."),
        Unit(id="task:1:expected", title="Результат", kind="tasks", part="task:1", text="Запись наблюдения и обоснование подтверждённого отсутствия события."),
        Unit(id="task:1:result", title="Сдача", kind="tasks", part="task:1", text="Файл с протоколом наблюдений."),
        Unit(id="task:1:peer_checks", title="Пир", kind="tasks", part="task:1", text="Пир сопоставляет протокол с наблюдениями."),
        Unit(id="file:README.md", title="Проект", kind="readme", text="Перед анализом используйте схему данных schema.pdf.")]
    snapshot = Snapshot(digest="synthetic", content_digest="text", title="Исследование событий", units=units, files=[],
        outcomes=["Проверить наступление события"], task_numbers=[1], optional_tasks=[], format="individual",
        has_story=False, has_theory=False, curriculum_available=True)
    r = engine.initial(Identity("00000000-0000-4000-8000-000000000099", "local"), snapshot, "fake", True)
    for v in r.verdicts:
        v.state, v.mark, v.method = "assessed", 1, "model"
    return r


def visible(r):
    return {u.id: [u.text] for u in r.snapshot.units}


def mapping(r, **updates):
    fields = {"action": "steps", "result": "expected", "peer": "peer_checks"}
    data = {role: [Evidence(unit=f"task:1:{field}", quote=next(u.text for u in r.snapshot.units if u.id == f"task:1:{field}"))]
            for role, field in fields.items()}
    return OutcomeMapping(outcome=1, status="confirmed", tasks=[1], reason="Три наблюдаемых звена", **(data | updates))


def test_exact_wrong_address_is_rebound_but_original_is_retained():
    r = report()
    wrong = Evidence(unit="task:1:result", quote=r.snapshot.units[2].text)
    batch = EvaluationBatch(results=[], outcomes=[mapping(r, result=[wrong])])
    audit = BatchAudit(criteria=[3], original=batch.model_copy(deep=True), corrected=batch.model_copy(deep=True))

    class NoModel:
        async def generate(self, *_args):
            raise AssertionError("Unique exact rebinding must be deterministic")

    asyncio.run(citations.repair(r, audit, Packed({}, visible(r)), NoModel()))
    assert audit.original.outcomes[0].result[0].unit == "task:1:result"
    assert audit.corrected.outcomes[0].result[0].unit == "task:1:expected"
    assert audit.citation_changes[0].method == "exact_unique"
    assert engine.validated_outcomes(audit.corrected.outcomes, r.snapshot, visible(r))[0].status == "confirmed"


def test_targeted_repair_can_only_use_the_same_role_in_actual_task_content():
    r = report()
    invented = Evidence(unit="task:1:result", quote="Запланированный, но отсутствующий результат.")
    original = EvaluationBatch(results=[], outcomes=[mapping(r, result=[invented])])
    audit = BatchAudit(criteria=[3], original=original.model_copy(deep=True), corrected=original.model_copy(deep=True))

    class Locator:
        calls = 0
        async def generate(self, schema, _prompt, _payload):
            self.calls += 1
            return schema(replacements=[citations.Replacement(location="outcome:1:result:0",
                evidence=Evidence(unit="task:1:expected", quote=r.snapshot.units[2].text),
                explanation="В сдаваемом результате указан артефакт, подтверждающий требуемое умение.")]), CallMetrics("fake", 1, 1, 1)

    client = Locator()
    asyncio.run(citations.repair(r, audit, Packed({}, visible(r)), client))
    assert client.calls == 1 and audit.citation_changes[0].method == "model"
    assert audit.original.outcomes[0].result[0] == invented
    assert audit.corrected.outcomes[0].status == "confirmed"  # The locator cannot change a status.


def test_intended_handoff_or_wrong_role_cannot_replace_an_actual_result():
    r = report()
    original = EvaluationBatch(results=[], outcomes=[mapping(r, result=[Evidence(unit="task:1:result", quote="Результат только обещан, а не представлен.")])])
    audit = BatchAudit(criteria=[3], original=original.model_copy(deep=True), corrected=original.model_copy(deep=True))

    class WrongRole:
        async def generate(self, schema, *_args):
            return schema(replacements=[citations.Replacement(location="outcome:1:result:0",
                evidence=Evidence(unit="input:requirements", quote=r.snapshot.units[0].text),
                explanation="Этот фрагмент описывает планируемый результат, но не фактическую сдачу.")]), CallMetrics("fake", 1, 1, 1)

    asyncio.run(citations.repair(r, audit, Packed({}, visible(r)), WrongRole()))
    assert not audit.citation_changes
    assert engine.validated_outcomes(audit.corrected.outcomes, r.snapshot, visible(r))[0].status == "uncertain"


def test_negative_gap_is_subject_to_the_same_role_binding_as_a_positive_mapping():
    r = report()
    invalid = mapping(r, result=[Evidence(unit="input:requirements", quote=r.snapshot.units[0].text)]).model_copy(update={"status": "gap"})
    assert engine.validated_outcomes([invalid], r.snapshot, visible(r))[0].status == "uncertain"


def negative(r):
    return EvaluationBatch(results=[ModelVerdict(criterion=3, state="assessed", mark=-1,
        reason="Проверяющий потребовал заранее заданного исхода", evidence=[Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)])],
        outcomes=[mapping(r).model_copy(update={"status": "gap"})])


def test_a_negative_first_judgment_cannot_become_critical_without_review():
    r = report()
    engine.accept(r, negative(r), [3], visible(r))
    assert r.verdicts[2].state == "unverified" and r.verdicts[2].mark is None
    assert not r.verdicts[2].confirmed_blocker
    assert r.outcomes[0].status == "uncertain"


def test_disputed_criticality_is_unknown_not_a_positive_pass():
    r = report()
    decision = CriticalDecision(criterion=3, disposition="unverified", reason="Требование усилено: проверить событие не означает добиться события.")
    engine.accept(r, negative(r), [3], visible(r), [decision])
    assert r.verdicts[2].state == "unverified" and r.verdicts[2].mark is None
    assert summary(r)["blockers"] == []


def test_a_genuine_required_success_can_still_be_a_confirmed_critical_defect():
    r = report()
    r.snapshot.units[0].text = "Предъявите работающий импорт данных и его проверку."
    decision = CriticalDecision(criterion=3, disposition="confirmed", reason="Обязательная работающая реализация отсутствует.",
        requirement=Evidence(unit="input:requirements", quote=r.snapshot.units[0].text),
        evidence=[Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)])
    engine.accept(r, negative(r), [3], visible(r), [decision])
    assert r.verdicts[2].confirmed_blocker and r.verdicts[2].critical_review == "confirmed"
    assert summary(r)["recommendation"] == "rework"


def test_unconfirmed_requirement_quote_never_confirms_criticality():
    r = report()
    decision = CriticalDecision(criterion=3, disposition="confirmed", reason="Рецензент тоже придумал требование.",
        requirement=Evidence(unit="input:requirements", quote="Всегда добивайтесь наступления события."),
        evidence=[Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)])
    engine.accept(r, negative(r), [3], visible(r), [decision])
    assert r.verdicts[2].state == "unverified" and not r.verdicts[2].confirmed_blocker


def test_one_source_bound_cause_is_counted_once_without_hiding_criteria():
    r = report()
    cause = Cause(kind="missing_support", subject="схему данных", exclusive=True,
        anchor=Evidence(unit="task:1:steps", quote="Перед анализом используйте схему данных schema.pdf."))
    for n in [6, 12, 34, 37, 38]:
        r.verdicts[n - 1].mark, r.verdicts[n - 1].cause = -1, cause
    result = summary(r)
    assert result["finding_count"] == result["problems"] == 1
    assert result["criterion_problems"] == 5
    assert result["findings"][0]["criteria"] == [6, 12, 34, 37, 38]
    assert len(result["findings"][0]["observations"]) == 5


def test_same_paragraph_does_not_merge_distinct_objects_or_mixed_causes():
    r = report()
    anchor = Evidence(unit="task:1:steps", quote="Перед анализом используйте схему данных schema.pdf.")
    for n, subject in [(12, "схему данных"), (34, "schema.pdf")]:
        r.verdicts[n - 1].mark = -1
        r.verdicts[n - 1].cause = Cause(kind="missing_support", subject=subject, anchor=anchor, exclusive=True)
    assert summary(r)["finding_count"] == 2
    r.verdicts[33].cause = r.verdicts[11].cause.model_copy(update={"exclusive": False})
    assert summary(r)["finding_count"] == 2


def test_case_sensitive_resource_names_are_not_merged():
    r = report()
    r.snapshot.units[1].text = "Для первого запуска нужен Data.csv, для второго data.csv."
    anchor = Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)
    for number, name in [(12, "Data.csv"), (34, "data.csv")]:
        r.verdicts[number - 1].mark = -1
        r.verdicts[number - 1].cause = Cause(kind="missing_support", subject=name, anchor=anchor, exclusive=True)
    assert summary(r)["finding_count"] == 2


def test_advisory_criteria_never_enter_causal_counts():
    r = report()
    r.verdicts[40].mark, r.verdicts[40].confirmed_blocker = -1, True
    r.verdicts[40].cause = Cause(kind="missing_support", subject="схему данных", exclusive=True,
        anchor=Evidence(unit="task:1:steps", quote="Перед анализом используйте схему данных schema.pdf."))
    assert summary(r)["finding_count"] == 0 and summary(r)["blockers"] == []


@pytest.mark.parametrize("kind,state", [("unknown_input", "no_data"), ("environment", "unverified")])
def test_an_explicitly_unknown_condition_cannot_be_counted_as_a_project_defect(kind, state):
    r = report()
    item = ModelVerdict(criterion=22, state="assessed", mark=-1, reason="Условия пока неизвестны.",
        evidence=[Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)],
        cause=Cause(kind=kind, subject="схему данных", anchor=Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)))
    engine.accept(r, EvaluationBatch(results=[item]), [22], visible(r))
    assert r.verdicts[21].state == state and r.verdicts[21].mark is None
    assert summary(r)["finding_count"] == 0


def test_critical_review_runs_separately_and_no_successful_outcome_is_invented():
    r = report()
    r.verdicts[2].state, r.verdicts[2].mark = "pending", None

    class TwoRoles:
        calls = []
        async def generate(self, schema, _prompt, _payload):
            self.calls.append(schema)
            if schema is EvaluationBatch:
                return negative(r), CallMetrics("fake", 1, 1, 1)
            assert schema is critical_review.Review
            return schema(decisions=[CriticalDecision(criterion=3, disposition="unverified", reason="Требование усилено первым проверяющим.")]), CallMetrics("fake", 1, 1, 1)

    client = TwoRoles()
    asyncio.run(engine.run(r, None, client, code_findings=[]))
    assert client.calls == [EvaluationBatch, critical_review.Review]
    assert r.verdicts[2].state == "unverified" and r.verdicts[2].mark is None
    assert len(r.batch_audits) == 1 and r.batch_audits[0].original.results[0].mark == -1


def test_interruption_resumes_the_saved_judge_answer_instead_of_repaying_it():
    r = report()
    r.verdicts[11].state, r.verdicts[11].mark = "pending", None

    class Interrupting:
        calls = []
        interrupted = False
        async def generate(self, schema, _prompt, _payload):
            self.calls.append(schema)
            if schema is EvaluationBatch:
                return schema(results=[ModelVerdict(criterion=12, state="assessed", mark=0, reason="Проверить опору",
                    evidence=[Evidence(unit="task:1:steps", quote="Несуществующая цитата в ответе первого судьи.")])]), CallMetrics("fake", 1, 1, 1)
            if not self.interrupted:
                self.interrupted = True
                raise asyncio.CancelledError
            assert schema is citations.Corrections
            return schema(replacements=[]), CallMetrics("fake", 1, 1, 1)

    client = Interrupting()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(engine.run(r, None, client, code_findings=[]))
    assert r.state == "interrupted" and not r.batch_audits[0].finished
    resumed = report()
    resumed.verdicts[11].state, resumed.verdicts[11].mark = "pending", None
    asyncio.run(engine.run(resumed, None, client, previous=r, code_findings=[]))
    assert client.calls.count(EvaluationBatch) == 1
    assert resumed.verdicts[11].state == "unverified" and resumed.batch_audits[0].finished
