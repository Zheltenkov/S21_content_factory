"""Literal evidence survives nested source formatting without weakening citation checks."""
from project_generator_lab.content import task_guard
from project_generator_lab.content.models import ContractCheck, ContractDecision
from project_generator_lab.content.task_contracts import requirements, source_text
from project_generator_lab.tests.content.test_contract_methodology import candidate
from project_generator_lab.tests.content.test_corpus_and_batch import new_draft


def test_nested_rules_keep_real_newlines_backslashes_quotes_and_both_branches():
    value = {"z": ["Успешный запуск обязателен.", "Отдельный отрицательный опыт разрешён."],
             "a": {"text": "Первая строка\nВторая: 'пример'", "path": r"data\new.csv"}}
    text = source_text(value)
    assert "Первая строка\nВторая: 'пример'" in text
    assert r"data\new.csv" in text
    assert all(item in text for item in value["z"])
    assert text == source_text(dict(reversed(list(value.items()))))


def test_rules_quote_binds_exactly_without_unescaping_model_output():
    draft = new_draft()
    draft.handoff.rules = {"school": "Первая строка\nВторая строка"}
    source = requirements(draft, 1)["project:rules"]
    task = candidate(result="Предъяви воспроизводимый результат.")
    check = ContractCheck(requirement_id="project:rules", state="preserved", source_quote=source,
        task_field="result", task_quote=task.result, reason="Скриптовое решение для проверки привязки.")
    decision = ContractDecision(state="aligned", reason="Проверка привязки", checks=[check])
    assert task_guard.validated(decision, {"project:rules": source}, task)[0] == "aligned"
    check.source_quote = source.replace("\n", r"\n")
    assert task_guard.validated(decision, {"project:rules": source}, task)[0] == "unverified"


def test_material_state_and_contract_serialization_invalidate_cached_check(monkeypatch):
    draft = new_draft()
    from project_generator_lab.content.models import Summary
    draft.summary = Summary(title="Разбор данных", annotation="Разбор исходных данных по условиям.")
    before = task_guard.context_digest(draft, 1)
    original = task_guard.requirements
    monkeypatch.setattr(task_guard, "requirements", lambda d, n: original(d, n) | {"new": "Условие"})
    assert task_guard.context_digest(draft, 1) != before
    assert all(m["status"] == "planned" and not m["content_available"]
               for m in task_guard.material_status(draft))


def test_ready_material_state_also_invalidates_cached_check():
    from project_generator_lab.content.models import Material, Summary
    draft = new_draft()
    draft.summary = Summary(title="Разбор данных", annotation="Разбор исходных данных по условиям.")
    draft.materials = [Material(path="example.txt", kind="data", purpose="Исходный пример",
                                contains="Данные для разбора", tasks=[1])]
    before = task_guard.context_digest(draft, 1)
    draft.materials[0].content = "Исходные данные"
    draft.materials[0].status = "draft"
    assert task_guard.context_digest(draft, 1) != before
    assert task_guard.material_status(draft)[0]["content_available"]
