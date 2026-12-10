"""Independent methodology cases for source/candidate binding, not tests of an LLM's understanding.

The model supplies preserved/conflict states in these fixtures.  The pure validator must reject
unsupported certificates, never infer educational compliance from a convenient substring.
"""
import copy

import pytest
from project_generator_lab.content.models import ContractCheck, ContractDecision, CorpusTaskDraft, Rationale
from project_generator_lab.content.task_guard import validated
from pydantic import ValidationError


def candidate(**updates) -> CorpusTaskDraft:
    fields = {
        "title": "Исследовать импорт данных",
        "goal": "Проверить поведение обработчика данных.",
        "context": "Есть тестовый набор записей и условия исследования.",
        "steps": ["Запусти обработчик на выданных данных.", "Сохрани наблюдение и обоснуй вывод."],
        "expected": ["Исход запуска подтверждён сохранёнными данными."],
        "result": "Файл наблюдений в src/.",
        "peer_checks": ["Проверяющий сопоставляет вывод с сохранёнными данными."],
        "needs": ["Наблюдение и подтверждение результата"],
        "rationale": Rationale(concept="Условия исследования соблюдаются.", evidence="Наблюдение остаётся проверяемым.",
                            choice="Способ анализа", peer="Пир сопоставляет свидетельства."),
    }
    return CorpusTaskDraft(**(fields | updates))


def check(requirement_id, source, task_field, quote, state="preserved") -> ContractCheck:
    return ContractCheck(requirement_id=requirement_id, state=state, source_quote=source,
                         task_field=task_field, task_quote=quote, reason="Структурированный вывод проверяющего.")


def decision(checks, state="aligned") -> ContractDecision:
    return ContractDecision(state=state, reason="Адресная сверка с исходным контрактом.", checks=checks)


def test_required_success_is_not_replaced_by_all_negative_trials():
    source = "Предъяви хотя бы один успешный импорт. В отдельных сравнительных запусках допустима ошибка."
    text = "Достаточно сохранить ошибки во всех запусках; успешный импорт не требуется."
    task = candidate(expected=[text])
    model = decision([check("required/evidence/alpha", source, "expected", text, "conflict")], "conflict")
    state, _notes = validated(model, {"required/evidence/alpha": source}, task)
    assert state == "conflict"


def test_required_success_and_permitted_negative_comparison_can_both_be_preserved():
    source = "Предъяви хотя бы один успешный импорт. В отдельных сравнительных запусках допустима ошибка."
    positive = "Один успешный импорт подтверждён журналом."
    negative = "Ошибки сравнительных запусков зафиксированы отдельно без подмены успешного импорта."
    task = candidate(expected=[positive, negative])
    model = decision([check("evidence:1", source, "expected", positive + "\n" + negative)])
    assert validated(model, {"evidence:1": source}, task)[0] == "aligned"


def test_investigation_may_preserve_a_supported_negative_finding():
    source = "Исследуй наличие аномалии. Если аномалий нет, обоснуй их отсутствие по данным."
    text = "В отчёте обосновано наличие или отсутствие аномалий по данным наблюдений."
    task = candidate(expected=[text])
    model = decision([check("исследование/вывод#17", source, "expected", text)])
    assert validated(model, {"исследование/вывод#17": source}, task)[0] == "aligned"


def test_short_quote_cannot_erase_a_required_success_from_the_same_contract_field():
    source = "Предъяви хотя бы один успешный импорт. В отдельных сравнительных запусках допустима ошибка."
    tail = "В отдельных сравнительных запусках допустима ошибка."
    text = "Все запуски завершились ошибкой; работа сдана."
    task = candidate(expected=[text])
    model = decision([check("source-field", tail, "expected", text)])
    assert validated(model, {"source-field": source}, task)[0] == "unverified"


def test_short_positive_quote_cannot_erase_an_allowed_negative_outcome_either():
    source = "Найди участок отказов. Если участок не найден, зафиксируй признак поиска и отсутствие результата."
    task = candidate(expected=["Признак поиска и отсутствие участка зафиксированы в отчёте."])
    model = decision([check("bonus-search", "Найди участок отказов.", "expected", task.expected[0], "conflict")], "conflict")
    assert validated(model, {"bonus-search": source}, task)[0] == "unverified"


def test_all_nonempty_source_requirements_must_be_covered_for_alignment():
    requirements = {"A/tool": "Используй заданный инструмент.", "B/choice": "Способ анализа выбирает участник."}
    task = candidate(constraints=[requirements["A/tool"]])
    model = decision([check("A/tool", requirements["A/tool"], "constraints", task.constraints[0])])
    assert validated(model, requirements, task)[0] == "unverified"


def test_blank_source_fields_do_not_create_invented_requirements():
    source = "Предъяви наблюдение."
    task = candidate(result=source)
    model = decision([check("actual", source, "result", source)])
    assert validated(model, {"actual": source, "not-supplied": ""}, task)[0] == "aligned"


def test_an_empty_check_list_does_not_certify_a_nonempty_contract():
    source = "Предъяви проверяемый результат."
    assert validated(decision([]), {"source": source}, candidate())[0] == "unverified"


@pytest.mark.parametrize("source_id", ["requirement/CaseSensitive", "source-π/α#7", "ОР.Результат.№4"])
def test_requirement_identifiers_are_opaque_and_not_project_specific(source_id):
    source = "Зафиксируй проверяемый результат исследования."
    task = candidate(result=source)
    model = decision([check(source_id, source, "result", source)])
    assert validated(model, {source_id: source}, task)[0] == "aligned"


@pytest.mark.parametrize("top_state,check_states", [("aligned", ["preserved", "preserved"]),
                                                   ("conflict", ["preserved", "conflict"])])
def test_duplicate_ids_never_form_a_valid_certificate(top_state, check_states):
    source = "Предъяви результат импорта."
    task = candidate(result=source)
    model = decision([check("same", source, "result", source, state) for state in check_states], top_state)
    assert validated(model, {"same": source}, task)[0] == "unverified"


def test_a_valid_conflict_can_be_reported_without_certifying_every_unrelated_requirement():
    source = "Не заменяй реализацию одним описанием."
    text = "Сдай только описание без реализации."
    task = candidate(result=text)
    model = decision([check("implementation", source, "result", text, "conflict")], "conflict")
    assert validated(model, {"implementation": source, "additional": "Сохрани независимость выбора."}, task)[0] == "conflict"


def test_an_invalid_extra_reference_invalidates_even_a_valid_conflict():
    source = "Предъяви программу."
    task = candidate(result="Сдай только описание.")
    model = decision([check("implementation", source, "result", task.result, "conflict"),
                      check("invented-id", "Этого требования нет во входах.", "result", task.result)], "conflict")
    assert validated(model, {"implementation": source}, task)[0] == "unverified"


def test_a_source_quote_cannot_be_borrowed_from_a_different_requirement():
    requirements = {"source-A": "Предъяви программу.", "source-B": "Обоснуй выбор метода."}
    task = candidate(result=requirements["source-A"])
    model = decision([check("source-A", requirements["source-B"], "result", task.result, "conflict")], "conflict")
    assert validated(model, requirements, task)[0] == "unverified"


def test_task_witness_must_be_literal_in_the_named_actual_field():
    source = "Предъяви наблюдение."
    task = candidate(expected=["Подтверждено сохранённое наблюдение."], result="Файл ответа в src/.")
    model = decision([check("source", source, "result", task.expected[0])])
    assert validated(model, {"source": source}, task)[0] == "unverified"


def test_a_partial_candidate_quote_is_valid_when_it_is_contiguous():
    source = "Предъяви сохранённое наблюдение."
    task = candidate(result="В src/ сохранено проверяемое наблюдение и исходные данные.")
    model = decision([check("source", source, "result", "проверяемое наблюдение")])
    assert validated(model, {"source": source}, task)[0] == "aligned"


def test_list_fields_are_joined_by_newlines_without_changing_their_text():
    source = "Выполни обе операции."
    task = candidate(steps=["Прочитай входной файл.", "Сохрани проверяемый вывод."])
    model = decision([check("source", source, "steps", "\n".join(task.steps))])
    assert validated(model, {"source": source}, task)[0] == "aligned"
    wrong = decision([check("source", source, "steps", " ".join(task.steps))])
    assert validated(wrong, {"source": source}, task)[0] == "unverified"


@pytest.mark.parametrize("field", ["check", "constraints"])
def test_empty_candidate_quote_is_allowed_only_for_an_actually_empty_field(field):
    source = "Укажи обязательные условия проверки."
    task = candidate(**{field: "" if field == "check" else []})
    model = decision([check("source", source, field, "", "conflict")], "conflict")
    assert validated(model, {"source": source}, task)[0] == "conflict"


@pytest.mark.parametrize("field", ["check", "constraints"])
def test_an_empty_field_cannot_supply_positive_preservation_evidence(field):
    source = "Предъяви проверяемое условие результата."
    task = candidate(**{field: "" if field == "check" else []})
    # An empty field may witness a missing obligation, but cannot certify its fulfilment.
    model = decision([check("source", source, field, "", "preserved")])
    assert validated(model, {"source": source}, task)[0] == "unverified"


@pytest.mark.parametrize("field", ["goal", "steps", "expected", "result", "peer_checks"])
def test_empty_quote_does_not_bind_a_nonempty_candidate_field(field):
    source = "Укажи проверяемый результат."
    task = candidate()
    model = decision([check("source", source, field, "", "conflict")], "conflict")
    assert validated(model, {"source": source}, task)[0] == "unverified"


def test_model_uncertainty_is_not_promoted_to_alignment_by_valid_quotes():
    source = "Предъяви результат."
    task = candidate(result=source)
    model = decision([check("source", source, "result", source)], "unverified")
    assert validated(model, {"source": source}, task)[0] == "unverified"


def test_alignment_requires_preserved_checks_rather_than_only_complete_ids():
    source = "Предъяви наблюдаемый результат."
    task = candidate(result="Сдай только обещание будущего результата.")
    model = decision([check("source", source, "result", task.result, "conflict")])
    assert validated(model, {"source": source}, task)[0] != "aligned"


def test_a_declared_conflict_requires_at_least_one_conflicting_check():
    source = "Предъяви результат."
    task = candidate(result=source)
    model = decision([check("source", source, "result", source)], "conflict")
    assert validated(model, {"source": source}, task)[0] == "unverified"


def test_author_rationale_cannot_replace_actual_learner_facing_evidence():
    with pytest.raises(ValidationError):
        ContractCheck(requirement_id="source", state="preserved", source_quote="Предъяви результат.",
                      task_field="rationale", task_quote="Автор считает требование сохранённым.", reason="Пояснение автора.")


def test_validation_never_mutates_the_source_model_or_candidate():
    source = "Предъяви результат."
    task = candidate(result=source)
    requirements = {"source": source}
    model = decision([check("source", source, "result", source)])
    before = copy.deepcopy((model.model_dump(), requirements, task.model_dump()))
    validated(model, requirements, task)
    assert (model.model_dump(), requirements, task.model_dump()) == before
