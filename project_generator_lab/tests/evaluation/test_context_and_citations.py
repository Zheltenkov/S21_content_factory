"""Independent domains exercise semantic citation context and external-rule uncertainty."""
import asyncio
import json

import pytest
from project_generator_lab.content import store as content_store
from project_generator_lab.core.llm import CallMetrics
from project_generator_lab.evaluation import citations, engine
from project_generator_lab.evaluation.assessment import normalized
from project_generator_lab.evaluation.context import Packed
from project_generator_lab.evaluation.inputs import Fact, Inputs, contract
from project_generator_lab.evaluation.models import (
    BatchAudit,
    ContextBasis,
    EvaluationBatch,
    Evidence,
    ModelVerdict,
    Unit,
)
from project_generator_lab.evaluation.policy import summary
from project_generator_lab.tests.evaluation.test_consilium_fixes import mapping, report, visible


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(content_store, "CONTENT_DIR", tmp_path)


def claim(r, number, basis=None, mark=-1):
    witness = Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text)
    return ModelVerdict(criterion=number, state="assessed", mark=mark,
        reason="Судья сделал вывод по неизвестной внешней политике.", evidence=[witness], context_basis=basis)


@pytest.mark.parametrize("number", [22, 28])
@pytest.mark.parametrize("mark", [-1, 0])
def test_unknown_environment_or_platform_is_not_a_negative_or_partial_grade(number, mark):
    r = report()
    engine.accept(r, EvaluationBatch(results=[claim(r, number, mark=mark)]), [number], visible(r))
    v = r.verdicts[number - 1]
    assert v.state == "no_data" and v.mark is None and not v.confirmed_blocker
    assert v.suggestion and summary(r)["finding_count"] == 0


def test_one_rating_number_cannot_prove_the_absence_of_partial_credit():
    r = report()
    r.snapshot.units.append(Unit(id="file:check-list.yml", title="Чек-лист", kind="checklist", text="rating: 6\nПроверьте две независимые части."))
    number = Evidence(unit="file:check-list.yml", quote="rating: 6")
    basis = ContextBasis(kind="external_rule", rule=number, observation=number)
    v = claim(r, 28, basis)
    v.evidence = [number]
    engine.accept(r, EvaluationBatch(results=[v]), [28], visible(r))
    assert r.verdicts[27].state == "no_data" and summary(r)["problems"] == 0


@pytest.mark.parametrize("number,rule_text,observed", [
    (22, "Проект запускается только на Python 3.11.", "Для запуска используйте Python 2.7."),
    (28, "Каждая из двух частей приносит три балла независимо от другой.", "При любой ошибке в одной части обе части получают ноль баллов."),
])
def test_explicit_conflicting_project_instructions_remain_defects(number, rule_text, observed):
    r = report()
    r.snapshot.units.extend([Unit(id="file:README.md:rules", title="Условия", kind="readme", text=rule_text),
                             Unit(id="file:CHECK.md", title="Проверка", kind="checklist", text=observed)])
    basis = ContextBasis(kind="project_contradiction", rule=Evidence(unit="file:README.md:rules", quote=rule_text),
                         observation=Evidence(unit="file:CHECK.md", quote=observed))
    engine.accept(r, EvaluationBatch(results=[claim(r, number, basis)]), [number], visible(r))
    assert r.verdicts[number - 1].state == "assessed" and r.verdicts[number - 1].mark == -1
    assert summary(r)["problems"] == 1


@pytest.mark.parametrize("number,field", [(22, "environment_rules"), (28, "grading_rules")])
def test_known_sourced_external_rules_can_support_a_real_conflict(number, field):
    r = report()
    rule_text = "Независимые результаты должны проверяться раздельно."
    actual = "Одна ошибка автоматически отменяет все независимые результаты."
    r.snapshot.units.extend([Unit(id="source:policy", title="Внешнее правило", kind="inputs", text=rule_text),
                             Unit(id="file:CHECK.md", title="Проверка", kind="checklist", text=actual)])
    inputs = Inputs(origin="repository", **{field: Fact(state="confirmed", value=rule_text, sources=["source:policy"])})
    r.snapshot.units.append(inputs.unit())
    basis = ContextBasis(kind="external_rule", rule=Evidence(unit="source:policy", quote=rule_text),
                         observation=Evidence(unit="file:CHECK.md", quote=actual))
    engine.accept(r, EvaluationBatch(results=[claim(r, number, basis)]), [number], visible(r))
    assert r.verdicts[number - 1].mark == -1
    inputs_field = getattr(inputs, field)
    inputs_field.state = "conflicting"
    r.snapshot.units[-1] = inputs.unit()
    engine.accept(r, EvaluationBatch(results=[claim(r, number, basis)]), [number], visible(r))
    assert r.verdicts[number - 1].state == "no_data"


def test_known_rule_with_unverified_quote_remains_unknown_instead_of_passing():
    r = report()
    policy = "Среда поддерживает Python 3.11, а системная установка запрещена."
    r.snapshot.units.append(Unit(id="source:policy", title="Правило среды", kind="inputs", text=policy))
    r.snapshot.units.append(Inputs(origin="repository", environment_rules=Fact(state="declared", value=policy, sources=["source:policy"])).unit())
    basis = ContextBasis(kind="external_rule", rule=Evidence(unit="source:policy", quote="Несуществующее утверждение о среде."),
                         observation=Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text))
    engine.accept(r, EvaluationBatch(results=[claim(r, 22, basis)]), [22], visible(r))
    assert r.verdicts[21].state == "unverified" and r.verdicts[21].mark is None


def test_unknown_rule_sources_are_validated_and_old_input_contracts_still_open():
    r = report()
    old = {"version": "1", "origin": "repository"}
    r.snapshot.units.append(Unit(id="input:contract", title="Старый контракт", kind="inputs", text=json.dumps(old)))
    assert not contract(r.snapshot).grading_rules.available
    broken = Inputs(origin="repository", grading_rules=Fact(state="confirmed", value="Правило платформы", sources=["not-present"]))
    r.snapshot.units[-1] = broken.unit()
    with pytest.raises(ValueError, match="Неизвестный источник"):
        contract(r.snapshot)


def test_old_negative_reports_are_projected_without_rewriting_history():
    r = report()
    for number in [22, 28]:
        r.verdicts[number - 1].mark = -1
    before = r.model_dump_json()
    values = normalized(r)
    assert all(values[n - 1].state == "no_data" and values[n - 1].mark is None for n in [22, 28])
    assert summary(r)["finding_count"] == 0
    assert r.model_dump_json() == before


def test_locator_receives_outcome_meaning_and_saves_its_short_explanation():
    r = report()
    wrong = Evidence(unit="task:1:result", quote="Отсутствующая фраза про формат наблюдения.")
    batch = EvaluationBatch(results=[], outcomes=[mapping(r, result=[wrong])])
    audit = BatchAudit(criteria=[3], original=batch.model_copy(deep=True), corrected=batch.model_copy(deep=True))

    class Locator:
        calls = 0
        async def generate(self, schema, _prompt, payload):
            self.calls += 1
            data = json.loads(payload)
            context = data["issues"][0]["context"]
            assert context["wording"] == r.snapshot.outcomes[0] and context["link_role"] == "result"
            assert context["claim"] == batch.outcomes[0].reason and context["chain"]["peer"]
            assert "task:1:steps" in {s["id"] for s in data["sources"]}
            return schema(replacements=[citations.Replacement(location="outcome:1:result:0",
                evidence=Evidence(unit="task:1:expected", quote=r.snapshot.units[2].text),
                explanation="Протокол фиксирует наблюдение события и обоснование его отсутствия.")]), CallMetrics("fake", 1, 1, 1)

    client = Locator()
    asyncio.run(citations.repair(r, audit, Packed({}, visible(r)), client))
    assert client.calls == 1 and audit.citation_changes[0].explanation
    assert audit.original.outcomes[0].result[0] == wrong


def test_a_large_unrelated_issue_does_not_block_a_small_chain_repair(monkeypatch):
    r = report()
    r.snapshot.units.append(Unit(id="file:long.md", title="Большой материал", kind="materials", text="a" * 20000))
    wrong = Evidence(unit="task:1:result", quote="Отсутствующая фраза про формат наблюдения.")
    batch = EvaluationBatch(results=[ModelVerdict(criterion=12, state="assessed", mark=0, reason="Локальное замечание",
        evidence=[Evidence(unit="file:long.md", quote="Такой строки в большом файле нет.")])], outcomes=[mapping(r, result=[wrong])])
    audit = BatchAudit(criteria=[3, 12], original=batch.model_copy(deep=True), corrected=batch.model_copy(deep=True))
    monkeypatch.setattr(citations, "MAX_REPAIR_CHARS", 10000)

    class Locator:
        async def generate(self, schema, _prompt, payload):
            data = json.loads(payload)
            assert [i["location"] for i in data["issues"]] == ["outcome:1:result:0"]
            assert "file:long.md" not in {s["id"] for s in data["sources"]}
            return schema(replacements=[]), CallMetrics("fake", 1, 1, 1)

    asyncio.run(citations.repair(r, audit, Packed({}, visible(r)), Locator()))
    assert any("criterion:12" in note for note in audit.notes)
    assert not audit.citation_changes


@pytest.mark.parametrize("invalid", ["unseen", "other_source", "different_rule_text", "same_fragment"])
def test_a_known_rule_does_not_authorize_unrelated_or_unseen_conflict_evidence(invalid):
    r = report()
    policy = "В среде разрешён только Python 3.11."
    actual = "Запускайте программу на Python 2.7."
    r.snapshot.units.extend([
        Unit(id="source:policy", title="Правила среды", kind="inputs", text=policy),
        Unit(id="source:other", title="Сторонний материал", kind="inputs", text=policy),
        Unit(id="file:README.md:environment", title="Запуск", kind="readme", text=actual),
    ])
    inputs = Inputs(origin="repository", environment_rules=Fact(state="confirmed", value=policy, sources=["source:policy"]))
    if invalid == "different_rule_text":
        inputs.environment_rules.value = "В проекте допускается любой язык программирования."
    r.snapshot.units.append(inputs.unit())
    observation = Evidence(unit="file:README.md:environment", quote=actual)
    rule = Evidence(unit="source:other" if invalid == "other_source" else "source:policy", quote=policy)
    if invalid == "same_fragment":
        r.snapshot.units[-2].text = policy
        observation.quote = policy
    shown = visible(r)
    if invalid == "unseen":
        shown.pop(observation.unit)
    basis = ContextBasis(kind="external_rule", rule=rule, observation=observation)
    engine.accept(r, EvaluationBatch(results=[claim(r, 22, basis)]), [22], shown)
    assert r.verdicts[21].state == "unverified" and r.verdicts[21].mark is None
    assert summary(r)["finding_count"] == 0


def test_an_input_plan_is_not_a_conflicting_instruction_in_the_finished_project():
    r = report()
    basis = ContextBasis(kind="project_contradiction",
        rule=Evidence(unit="input:requirements", quote=r.snapshot.units[0].text),
        observation=Evidence(unit="task:1:steps", quote=r.snapshot.units[1].text))
    engine.accept(r, EvaluationBatch(results=[claim(r, 28, basis)]), [28], visible(r))
    assert r.verdicts[27].state == "no_data" and r.verdicts[27].mark is None
