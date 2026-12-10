"""A scripted model tests preservation/recovery without claiming semantic accuracy of an LLM."""
import asyncio
import json

import pytest
from project_generator_lab.content import flow, store, task_guard
from project_generator_lab.content.handoff import SourceText
from project_generator_lab.content.models import (
    ContractCheck,
    ContractDecision,
    CorpusTaskDraft,
    GroundedCriticFinding,
    Summary,
    TaskContent,
    TaskOpening,
)
from project_generator_lab.content.writer import Writer
from project_generator_lab.core.llm import CallMetrics, ModelUnavailable
from project_generator_lab.tests.content.fixtures import FakeModel, FakeSearch
from project_generator_lab.tests.content.test_corpus_and_batch import new_draft


class Generator(FakeModel):
    def __init__(self, repair="valid"):
        super().__init__()
        self.repair = repair
        self.repairs = 0
        self.writes = 0

    async def generate(self, schema, system, payload):
        data = json.loads(payload)
        if issubclass(schema, TaskOpening) and "allowed_fields" in data:
            self.repairs += 1
            task = CorpusTaskDraft.model_validate(data["task"])
            if self.repair == "outage" and self.repairs == 1:
                raise ModelUnavailable("repair gateway unavailable")
            if self.repair != "noop":
                task.expected = ["Предъявлено наблюдаемое свидетельство основного результата."]
                task.peer_checks = ["Пир проверяет свидетельство и отдельно сравнительную отрицательную ветку."]
            if self.repair == "escape":
                task.materials[0].path = "replacement.csv"
            if self.repair == "wrong_tool":
                task.steps = ["Используй другой инструмент вместо согласованного."]
            return task, CallMetrics("writer", 1, 2, 3)
        self.writes += int(issubclass(schema, TaskOpening))
        return await super().generate(schema, system, payload)


class Checker:
    def __init__(self, first="aligned", second="aligned", outage="", change=None):
        self.first, self.second, self.outage, self.change = first, second, outage, change
        self.phases = []
        self.failed = False

    async def generate(self, schema, _system, payload):
        assert schema is ContractDecision
        data = json.loads(payload)
        phase = data["phase"]
        self.phases.append(phase)
        if self.change:
            self.change()
            self.change = None
        if phase == self.outage and not self.failed:
            self.failed = True
            raise ModelUnavailable("review gateway unavailable")
        state = self.first if phase == "check" else self.second
        checks = [ContractCheck(requirement_id=k, state="conflict" if state == "conflict" else "preserved",
            source_quote=v, task_field="expected", task_quote=data["task"]["expected"],
            reason="Скриптовое решение проверяет маршрут, не предметную истинность.") for k, v in data["requirements"].items()]
        return schema(state=state, reason="Проверка всех исходных условий.", checks=checks), CallMetrics("reviewer", 1, 2, 3)


@pytest.fixture
def draft(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "CONTENT_DIR", tmp_path)
    draft = new_draft()
    draft.summary = Summary(title="Разбор данных", annotation="Подготовь проверяемый результат по исходным данным.")
    store.save(draft)
    return draft


def write(draft, generator, checker):
    asyncio.run(flow.write_task(draft.id, 1, Writer(generator, reviewer=checker)))
    return store.load(draft.id)


def test_aligned_task_preserves_handoff_and_does_not_need_repair(draft):
    before = draft.handoff.model_dump_json()
    generator, checker = Generator(), Checker()
    ready = write(draft, generator, checker)
    assert ready.handoff.model_dump_json() == before
    assert generator.writes == 1 and not generator.repairs and checker.phases == ["check"]
    assert ready.task_guard_audits[0].state == "aligned" and ready.task_guard_audits[0].installed


def test_confirmed_conflict_gets_one_repair_and_full_recheck(draft):
    before = draft.handoff.model_dump_json()
    generator, checker = Generator(), Checker(first="conflict")
    ready = write(draft, generator, checker)
    audit = ready.task_guard_audits[0]
    assert generator.repairs == 1 and checker.phases == ["check", "postcheck"]
    assert audit.first.state == "conflict" and audit.second.state == "aligned" and audit.applied
    assert ready.task(1).expected == audit.proposed.expected != audit.initial.expected
    assert ready.handoff.model_dump_json() == before


@pytest.mark.parametrize("state", ["conflict", "unverified"])
def test_failed_postcheck_preserves_original_candidate(draft, state):
    generator, checker = Generator(), Checker(first="conflict", second=state)
    ready = write(draft, generator, checker)
    audit = ready.task_guard_audits[0]
    assert not audit.applied and audit.state == state
    assert ready.task(1).expected == audit.initial.expected != audit.proposed.expected


def test_unknown_first_check_does_not_start_repair_or_block_the_draft(draft):
    generator, checker = Generator(), Checker(first="unverified")
    ready = write(draft, generator, checker)
    assert ready.task(1).status == "draft" and not generator.repairs
    assert ready.task_guard_audits[0].state == "unverified"
    assert any("не подтверждено" in note for note in ready.messages[-1].notes)


@pytest.mark.parametrize("repair", ["noop", "escape"])
def test_noop_and_out_of_scope_repairs_cannot_be_called_successful(draft, repair):
    generator, checker = Generator(repair), Checker(first="conflict")
    ready = write(draft, generator, checker)
    audit = ready.task_guard_audits[0]
    assert not audit.applied and checker.phases == ["check"] and generator.repairs == 1
    assert ready.task(1).expected == audit.initial.expected
    assert not any(m.path == "replacement.csv" for m in ready.materials)


@pytest.mark.parametrize("outage", ["check", "repair", "postcheck"])
def test_resume_reuses_each_successful_phase(draft, outage):
    generator = Generator("outage" if outage == "repair" else "valid")
    checker = Checker(first="aligned" if outage == "check" else "conflict", outage=outage)
    with pytest.raises(ModelUnavailable):
        write(draft, generator, checker)
    partial = store.load(draft.id)
    assert partial.task(1) is None and len(partial.task_guard_audits) == 1
    ready = write(draft, generator, checker)
    assert generator.writes == 1 and ready.task_guard_audits[0].installed
    if outage == "postcheck":
        assert generator.repairs == 1 and checker.phases == ["check", "postcheck", "postcheck"]
    if outage == "repair":
        assert generator.repairs == 2 and checker.phases == ["check", "postcheck"]


def test_concurrent_edit_of_a_written_dependency_invalidates_candidate(draft):
    other = TaskContent(number=2, title="Иная работа", goal="Подготовить данные", steps=["Собери исходные данные."],
                        result="src/data.csv", peer_checks=["Пир читает файл."])
    draft.tasks.append(other)
    store.save(draft)

    def change():
        current = store.load(draft.id)
        current.task(2).result = "src/new-data.csv"
        store.save(current)

    generator, checker = Generator(), Checker(change=change)
    with pytest.raises(ModelUnavailable, match="изменились"):
        write(draft, generator, checker)
    current = store.load(draft.id)
    assert current.task(1) is None and current.task(2).result == "src/new-data.csv"
    assert current.task_guard_audits[0].state == "stale"


def test_already_approved_task_is_never_rewritten(draft):
    ready = write(draft, Generator(), Checker())
    ready.task(1).status = "approved"
    store.save(ready)
    generator, checker = Generator(), Checker()
    after = write(draft, generator, checker)
    assert not generator.writes and not checker.phases
    assert after.task(1) == ready.task(1)


def test_repair_that_changes_the_tool_is_rejected_by_full_postcheck(draft):
    ready = write(draft, Generator("wrong_tool"), Checker(first="conflict", second="conflict"))
    audit = ready.task_guard_audits[0]
    assert audit.second and not audit.applied and ready.task(1).steps == audit.initial.steps


@pytest.mark.parametrize("limit", ["payload", "source"])
def test_unreviewable_contract_does_not_spend_a_reviewer_call(draft, monkeypatch, limit):
    if limit == "payload":
        monkeypatch.setattr(task_guard, "MAX_CONTEXT_CHARS", 100)
    else:
        draft.handoff.tasks[0].deliverable = "x" * 12001
        store.save(draft)
    checker = Checker()
    ready = write(draft, Generator(), checker)
    assert not checker.phases and ready.task_guard_audits[0].state == "unverified"


def test_grounded_internal_contradiction_keeps_its_importance_path(draft):
    ready = write(draft, Generator(), Checker())
    task = ready.task(1)
    task.expected = ["При пустом входе предъявлена явная отметка отсутствия значения."]
    task.peer_checks = ["Пир запускает только непустой пример."]
    finding = GroundedCriticFinding(part="task:1", severity="important", basis="internal",
        message="Обещанная ветка не проверяется.", task_field="expected", task_quote=task.expected[0],
        other_part="task:1", other_field="peer_checks", other_quote=task.peer_checks[0])
    assert task_guard.grounded_finding(ready, finding)
    assert not task_guard.grounded_finding(ready, finding.model_copy(update={"other_quote": "Вымышленная строка."}))


def test_contract_critic_cannot_quote_only_the_positive_half(draft):
    draft.handoff.tasks[0].deliverable = "Предъяви результат поиска. Если аномалии нет, зафиксируй её отсутствие."
    store.save(draft)
    ready = write(draft, Generator(), Checker())
    task = ready.task(1)
    finding = GroundedCriticFinding(part="task:1", severity="important", basis="contract", requirement_id="task:1:deliverable",
        source_quote="Предъяви результат поиска.", task_field="expected", task_quote=task.expected[0],
        message="Авторский критик усилил требование.")
    assert not task_guard.grounded_finding(ready, finding)


def test_customer_conditions_and_full_sources_cannot_be_omitted_from_a_pass(draft):
    from project_generator_lab.tests.content.test_contract_methodology import candidate as make_candidate
    draft.handoff.customer_requirements = "Данные заказчика обрабатываются исключительно локально."
    draft.handoff.sources = [SourceText(name="Политика.txt", role="customer",
        text="Запрещено передавать персональные данные внешним сервисам."),
        SourceText(name="Подсказки проверяющему.txt", role="reviewer", text="Секретный эталон.")]
    agreed = task_guard.requirements(draft, 1)
    assert agreed["project:customer_requirements"] == draft.handoff.customer_requirements
    assert agreed["source:0:Политика.txt"] == draft.handoff.sources[0].text
    assert all("Секретный эталон" not in value for value in agreed.values())
    assert {"task:1:format", "task:1:hours", "task:1:required"} <= set(agreed)
    candidate = make_candidate(expected=["Отчёт представлен."])
    omitted = {key for key in agreed if key.startswith(("project:", "source:"))}
    # This mechanical test verifies complete coverage, not the semantic accuracy of a live judge.
    decision = ContractDecision(state="aligned", reason="Сверены только условия плана.", checks=[
        ContractCheck(requirement_id=key, state="preserved", source_quote=value,
            task_field="expected", task_quote=candidate.expected[0], reason="Цитата кандидата.")
        for key, value in agreed.items() if key not in omitted])
    assert task_guard.validated(decision, agreed, candidate)[0] == "unverified"


def test_sampling_and_writing_instructions_participate_in_resume_identity(draft):
    before = task_guard.context_digest(draft, 1)
    draft.handoff.generation.temperature = 0.77
    assert task_guard.context_digest(draft, 1) != before


def test_whole_review_retains_grounded_internal_findings_and_original_evidence(draft):
    ready = write(draft, Generator(), Checker())
    task = ready.task(1)
    task.expected = ["Отсутствие значения явно отмечено в результате."]
    task.peer_checks = ["Проверяется только непустой вход."]
    before = ready.digest()
    store.save(ready)
    critic = FakeModel()
    critic.findings = [GroundedCriticFinding(part="task:1", severity="important", basis="internal",
        message="Предусмотренная ветка результата не проверяется.", task_field="expected", task_quote=task.expected[0],
        other_part="task:1", other_field="peer_checks", other_quote=task.peer_checks[0])]
    search = FakeSearch()
    search.fail = True  # Isolate this author-critic test from the network and factual review.
    asyncio.run(flow.run_review(draft.id, Writer(Generator(), reviewer=critic, search=search)))
    reviewed = store.load(draft.id)
    assert reviewed.review.findings[0].severity == "important"
    raw = reviewed.review.method_report.findings[0]
    assert raw.basis == "internal" and raw.task_quote == task.expected[0] and raw.other_quote == task.peer_checks[0]
    assert reviewed.digest() == before  # Audit metadata alone must not invalidate the content signature.
