"""Choices are hypotheses for the methodologist, never invented input facts."""
import asyncio
import json

import pytest
from project_generator_lab.concept.answer_choices import choice_issues
from project_generator_lab.concept.models import InputCard, Question, Run
from project_generator_lab.concept.planning import fingerprint, prepare
from project_generator_lab.core.llm import CallMetrics
from project_generator_lab.tests.concept.test_workbench import request_fixture
from project_generator_lab.tests.concept.workflow_fixtures import input_card


def question(options=(), depends_on=()):
    return Question(question="Как организуем работу?", why="Это меняет подготовку задания.",
                    blocking=False, options=list(options), depends_on=list(depends_on))


@pytest.mark.parametrize("field", ["start_level", "bonus", "format"])
def test_closed_input_can_offer_hypotheses_even_when_answer_is_unknown(field):
    assert choice_issues([question(depends_on=[field])])


@pytest.mark.parametrize("options", [["Сделаем вместе", "Каждый сам"],
                                    ["Начнём с примера", "Дадим справку", "Сразу практика"]])
def test_two_real_alternatives_or_three_choices_do_not_need_fictional_fourth(options):
    assert not choice_issues([question(options)])


@pytest.mark.parametrize("options", [["Один"], ["Да", " да. "], ["Да", "Пока неизвестно"],
                                    ["Да", "Нет", "Другое"], ["...", "Нет"]])
def test_invalid_choices_are_visible_advice_not_an_answer(options):
    findings = choice_issues([question(options)])
    assert findings and all(f.severity == "warning" for f in findings)


def test_external_fact_and_legacy_question_need_conditional_choices():
    assert len(choice_issues([question(depends_on=["software"]), question()])) == 2


@pytest.mark.parametrize("fixed", [True, False])
def test_single_shared_repair_preserves_inputs_and_keeps_warning_on_failure(fixed):
    request = request_fixture()
    run = Run(id=str(request.request_id), request=request, fingerprint=fingerprint(request))
    before = request.model_dump_json()

    class Client:
        calls = []

        async def generate(self, schema, system, payload):
            assert schema is InputCard
            self.calls.append(json.loads(payload))
            card = input_card(request)
            card.questions = [question(["С примером", "Со справкой", "Без подготовки"]
                                       if fixed and len(self.calls) == 2 else [], ["start_level"])]
            return card, CallMetrics("scripted", 1, 1, 1)

    client = Client()
    asyncio.run(prepare(run, lambda _: None, client))
    assert len(client.calls) == 2
    assert request.model_dump_json() == before
    assert len(run.input_attempts) == 2 and not run.input_attempts[0].questions[0].options
    assert bool(choice_issues(run.input_card.questions)) is not fixed


def test_optional_programme_context_does_not_create_a_second_outcomes_interview():
    from project_generator_lab.concept.answer_choices import actionable_questions
    brief = request_fixture().brief
    brief.program_outcomes = ''
    optional = question(depends_on=['program_outcomes', 'program'])
    critical = optional.model_copy(update={'blocking': True})
    mixed = question(depends_on=['program_outcomes', 'constraints'])
    choice = question(['Продолжим по проекту', 'Уточним требования'], ['program_outcomes'])
    keep = question(depends_on=['software'])
    before = brief.model_dump_json()
    legacy = optional.model_copy(update={'key': 'program.outcomes', 'depends_on': []})
    assert actionable_questions([optional, legacy, critical, mixed, choice, keep], brief) == [critical, mixed, choice, keep]
    assert brief.model_dump_json() == before
    brief.program_outcomes = 'Разрабатывать и проверять решение целиком'
    assert actionable_questions([optional], brief) == [optional]
