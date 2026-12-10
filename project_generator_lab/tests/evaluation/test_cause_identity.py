"""Named objects are source-bound identities; shared words and broad paragraphs are not proof."""
import json

import pytest
from project_generator_lab.evaluation.findings import cause_key, identity_gaps
from project_generator_lab.evaluation.models import Cause, Evidence, Unit
from project_generator_lab.evaluation.policy import summary
from project_generator_lab.tests.evaluation.test_consilium_fixes import report

ACTION = "Собери цепочку в Atlas и сохрани снимок её выполнения."
GUIDE = "краткий обзор интерфейса Atlas"


def source_report():
    r = report()
    r.snapshot.units[1].text = ACTION
    r.snapshot.units.append(Unit(id="input:required-support", title="Согласованные опоры", kind="inputs", part="task:1",
                                 text=f"Перед первой сборкой нужен {GUIDE}. Пример решения не выдаётся."))
    r.snapshot.units.append(Unit(id="file:README.md:copy", title="Копия инструкции", kind="readme", text=ACTION))
    return r


def set_cause(r, number, subject, *, quote=GUIDE, anchor="task:1:steps", kind="missing_support", exclusive=True):
    r.verdicts[number-1].mark = -1
    r.verdicts[number-1].cause = Cause(kind=kind, subject=subject, exclusive=exclusive,
        anchor=Evidence(unit=anchor, quote=ACTION), object_ref=Evidence(unit="input:required-support", quote=quote))


def test_different_labels_and_readme_copy_bind_to_one_named_primary_object():
    r = source_report()
    for n, subject, anchor in [(6, "освоение интерфейса", "file:README.md:copy"),
                               (12, "начальная опора", "task:1:steps"), (34, "инструкция по сборке", "task:1:steps")]:
        set_cause(r, n, subject, anchor=anchor)
    found = summary(r)["findings"]
    assert len(found) == 1 and found[0]["criteria"] == [6, 12, 34]
    assert found[0]["title"] == f"Общая причина: {GUIDE}"
    assert len(found[0]["observations"]) == 3
    assert {e["unit"] for e in found[0]["evidence"]} >= {"input:required-support"}


def test_identity_is_invariant_to_labels_order_and_source_unit_order():
    r = source_report()
    set_cause(r, 12, "первое название")
    first = cause_key(r.verdicts[11], r)
    r.verdicts[11].cause.subject = "совсем другое отображаемое название"
    r.snapshot.units.reverse()
    assert first and cause_key(r.verdicts[11], r) == first


def test_distinct_objects_in_the_same_requirement_paragraph_stay_separate():
    r = source_report()
    r.snapshot.units[-2].text = f"Для работы нужны {GUIDE} и схема формата событий. Другое условие."
    set_cause(r, 12, "подготовка", quote=GUIDE)
    set_cause(r, 34, "подготовка", quote="схема формата событий")
    assert summary(r)["finding_count"] == 2


@pytest.mark.parametrize("quote", [
    "AtlasFlow", "Data.csv и schema.json", "краткий обзор; схема формата", "первая строка\nвторая строка",
    "Сначала изучи руководство и пример для Atlas.",
])
def test_invalid_or_non_atomic_object_reference_does_not_merge_by_matching_labels(quote):
    r = source_report()
    r.snapshot.units[-2].text += " Дополнение: " + quote
    for n in [12, 34]:
        set_cause(r, n, "одинаковое название", quote=quote)
    assert summary(r)["finding_count"] == 2


def test_an_object_quote_absent_from_primary_requirements_does_not_bind():
    r = source_report()
    for n in [12, 34]:
        set_cause(r, n, "одно название", quote="Матрица отсутствующих данных")
    assert summary(r)["finding_count"] == 2


def test_a_bare_tool_name_is_not_a_unique_support_resource():
    r = source_report()
    r.snapshot.units[-2].text = "Перед первой сборкой открой AtlasFlow, затем выполни задание."
    for n in [12, 34]:
        set_cause(r, n, "одно название", quote="AtlasFlow")
    assert summary(r)["finding_count"] == 2


def test_whole_shared_paragraph_is_not_an_atomic_source_object():
    r = source_report()
    paragraph = r.snapshot.units[-2].text
    for n in [12, 34]:
        set_cause(r, n, "одно название", quote=paragraph)
    assert summary(r)["finding_count"] == 2


def test_a_repeated_object_name_in_one_source_is_ambiguous():
    r = source_report()
    r.snapshot.units[-2].text += " Повтор: " + GUIDE
    for n in [12, 34]:
        set_cause(r, n, "опора")
    assert summary(r)["finding_count"] == 2


def test_same_object_with_different_mechanisms_or_mixed_causes_stays_separate():
    r = source_report()
    set_cause(r, 12, "опора")
    set_cause(r, 34, "опора", kind="conflicting_rules")
    assert summary(r)["finding_count"] == 2
    set_cause(r, 34, "опора", exclusive=False)
    assert summary(r)["finding_count"] == 2


def test_case_sensitive_file_objects_remain_distinct():
    r = source_report()
    r.snapshot.units[-2].text = "Для запуска нужны assets/Data.csv и assets/data.csv."
    set_cause(r, 12, "файл", quote="assets/Data.csv")
    set_cause(r, 34, "файл", quote="assets/data.csv")
    assert summary(r)["finding_count"] == 2


def test_different_conditions_of_one_file_are_not_merged_by_the_file_name():
    r = source_report()
    r.snapshot.units[-2].text = "Для запуска нужна assets/events.csv; описание её формата передано отдельно."
    second_condition = "Сохраняй время в UTC и не меняй часовой пояс при чтении assets/events.csv."
    r.snapshot.units.append(Unit(id="task:1:constraints", title="Другое условие", kind="tasks", part="task:1", text=second_condition))
    set_cause(r, 12, "разделитель", quote="assets/events.csv", kind="conflicting_rules")
    set_cause(r, 34, "часовой пояс", quote="assets/events.csv", kind="conflicting_rules")
    r.verdicts[33].cause.anchor = Evidence(unit="task:1:constraints", quote=second_condition)
    assert summary(r)["finding_count"] == 2


def test_same_quote_in_two_tasks_is_not_a_proven_readme_alias():
    r = source_report()
    r.snapshot.task_numbers.append(2)
    r.snapshot.units.append(Unit(id="task:2:steps", title="Другая работа", kind="tasks", part="task:2", text=ACTION))
    set_cause(r, 12, "опора", anchor="file:README.md:copy")
    set_cause(r, 34, "опора")
    assert summary(r)["finding_count"] == 2


def test_primary_object_owned_by_another_task_cannot_merge_local_remarks():
    r = source_report()
    r.snapshot.task_numbers.append(2)
    r.snapshot.units[-2].part = "task:2"
    for n in [12, 34]:
        set_cause(r, n, "опора")
    assert summary(r)["finding_count"] == 2


def test_planned_json_task_field_can_bind_an_object_without_invented_scope_metadata():
    r = source_report()
    source = r.snapshot.units[-2]
    source.part = ""
    source.text = json.dumps({"tasks": [{"number": 1, "support": f"Нужен {GUIDE}."}]}, ensure_ascii=False)
    for n, label in [(12, "опора"), (34, "инструкция")]:
        set_cause(r, n, label)
    assert summary(r)["finding_count"] == 1


def test_generated_text_cannot_declare_its_own_primary_requirement_identity():
    r = source_report()
    r.snapshot.units[-2].kind = "readme"
    for n in [12, 34]:
        set_cause(r, n, "опора")
    assert summary(r)["finding_count"] == 2


def test_unreadable_deep_json_source_cannot_break_report_presentation():
    r = source_report()
    r.snapshot.units[-2].part = ""
    r.snapshot.units[-2].text = '{"name": "' + GUIDE + '", "tasks": ' + '[' * 2000 + '0' + ']' * 2000 + '}'
    for n, label in [(12, "опора"), (34, "инструкция")]:
        set_cause(r, n, label)
    assert summary(r)["finding_count"] == 2


def test_legacy_label_variants_are_exposed_as_ambiguity_without_rewriting_counts():
    r = source_report()
    for n, label, anchor in [(6, "интерфейс", "file:README.md:copy"),
                             (12, "опора", "task:1:steps"), (34, "документация", "task:1:steps")]:
        set_cause(r, n, label, anchor=anchor)
        r.verdicts[n-1].cause.object_ref = None
    before = summary(r)["finding_count"]
    gaps = identity_gaps(r, r.verdicts)
    assert before == 3 and summary(r)["finding_count"] == before
    assert len(gaps) == 1 and gaps[0]["criteria"] == [6, 12, 34]
    assert gaps[0]["status"] == "ambiguous_object_binding"
    assert "а не доказанные дубли" in gaps[0]["reason"]


def test_independent_objects_in_a_shared_legacy_paragraph_are_not_declared_duplicates():
    r = source_report()
    for n, label in [(12, "схема данных"), (34, "пример интерфейса")]:
        set_cause(r, n, label)
        r.verdicts[n-1].cause.object_ref = None
    gaps = identity_gaps(r, r.verdicts)
    assert summary(r)["finding_count"] == 2
    assert gaps[0]["status"] == "ambiguous_object_binding"  # A task can genuinely need two separate missing objects.


def test_proven_distinct_or_identical_objects_do_not_require_an_identity_question():
    r = source_report()
    for n, label in [(12, "опора"), (34, "инструкция")]:
        set_cause(r, n, label)
    assert identity_gaps(r, r.verdicts) == []
    r.snapshot.units[-2].text += " Нужна также схема формата событий."
    set_cause(r, 34, "другая опора", quote="схема формата событий")
    assert summary(r)["finding_count"] == 2 and identity_gaps(r, r.verdicts) == []


def test_invalid_anchors_and_mixed_causes_are_not_presented_as_bound_identity_questions():
    r = source_report()
    for n, label in [(12, "опора"), (34, "инструкция")]:
        set_cause(r, n, label)
        r.verdicts[n-1].cause.object_ref = None
    r.verdicts[33].cause.anchor.quote = "В источнике нет такого условия."
    assert identity_gaps(r, r.verdicts) == []
    r.verdicts[33].cause.anchor.quote = ACTION
    r.verdicts[33].cause.exclusive = False
    assert identity_gaps(r, r.verdicts) == []
