"""The guard receives actual agreed inputs; rechecks stay bound to the applied snapshot."""
import asyncio

from fastapi.testclient import TestClient
from project_generator_lab import app as app_module
from project_generator_lab.content import store as content_store
from project_generator_lab.content.handoff import SourceText
from project_generator_lab.content.models import Material, Theory, TheoryTopic
from project_generator_lab.engagement import api, repair_engine, repair_guard, repairs
from project_generator_lab.tests.engagement.test_repairs import proposal, wait
from project_generator_lab.tests.engagement.test_repairs import scenario as _scenario

repair_scenario = _scenario


def test_guard_retains_customer_requirements_and_global_acceptance(draft):
    h = draft.handoff
    h.customer_requirements = "Работать без Интернета и внешних API."
    h.start_skills = "Участник знает только основы Python."
    h.checking = "Защита с демонстрацией решения."
    h.output_package = "Исходный код и журнал проверок."
    h.program_outcomes = "Разрабатывать воспроизводимые программы."
    h.tasks[0].program_link = "Сначала локальный запуск, затем интеграция."
    h.sources = [SourceText(name="Требования", role="requirement", text="Только локальные данные.")]
    result = repair_guard.requirements(draft, ["task:1"])
    for key in ("customer_requirements", "start_skills", "checking", "output_package", "program_outcomes"):
        assert result[f"project:{key}"] == getattr(h, key)
    assert result["task:1:program_link"] == h.tasks[0].program_link
    assert result["source:0:Требования"] == "Только локальные данные."


def test_unmapped_shared_material_still_receives_project_outcomes(draft):
    draft.materials.append(Material(path="guide.md", kind="reference", purpose="Общая опора",
                                    contains="Общие инструкции", content="Общие инструкции", tasks=[]))
    result = repair_guard.requirements(draft, ["material:guide.md"])
    expected = {f"OR:{n}" for task in draft.handoff.tasks for n in task.outcome_numbers}
    assert expected and expected <= set(result)


def test_theory_scope_matches_topic_ids_used_by_writer(repair_scenario):
    draft, source, _ = repair_scenario
    draft.theory = Theory(topics=[TheoryTopic(number=1, title="Направление поиска", text="Краткое направление самостоятельного исследования.", tasks=[1])])
    repair = repairs.Repair(run_id=draft.id, owner_id=draft.owner_id, id="scope", report_id=source.id,
                            criterion="E2", snapshot_digest=source.snapshot.digest, content_digest=draft.digest(),
                            assessment=source.verdicts[1], target_parts=["topic:1"])
    assert repair_engine.scope_parts(repair, source, draft) == ["topic:1"]
    repair.target_parts = ["theory"]
    assert repair_engine.scope_parts(repair, source, draft) == ["topic:1"]
    assert repair_guard.fields(draft, "topic:1")["text"] == draft.theory.topics[0].text
    assert any(key.startswith("OR:") for key in repair_guard.requirements(draft, ["topic:1"]))


def test_cropped_mandatory_source_cannot_get_preserved_status(repair_scenario):
    draft, _, _ = repair_scenario
    draft.handoff.sources = [SourceText(name="Ограничения", role="customer", text="Начало", total_chars=100)]
    candidate = draft.model_copy(deep=True)
    candidate.tasks[0].result += " Сохраняйте журнал проверки."
    result = asyncio.run(repair_guard.assess(draft, candidate, ["task:1"]))
    assert result.state == "unverified" and result.version == repair_guard.VERSION


def test_changed_input_during_recheck_never_certifies_applied_version(repair_scenario, monkeypatch):
    draft, source, _ = repair_scenario
    original = api.start_report

    async def changing_input(run_id, body):
        current = content_store.load(str(run_id))
        current.handoff.constraints += " Новое ограничение после применения."
        content_store.save(current)
        return await original(run_id, body)

    monkeypatch.setattr(api, "start_report", changing_input)
    with TestClient(app_module.app) as client:
        _, url, _ = proposal(client, draft, source)
        assert client.post(url + "/apply").status_code == 202
        result = wait(client, url, {"applying", "applied", "checking"})
        assert result["state"] == "partial" and result["stale"] is True
        assert result["core_state"] != "complete"


def test_unchanged_title_cannot_certify_a_changed_task_result(repair_scenario, monkeypatch):
    import json

    from project_generator_lab.core.llm import CallMetrics
    from project_generator_lab.engagement.repair_models import Witness

    draft, _, _ = repair_scenario
    candidate = draft.model_copy(deep=True)
    candidate.tasks[0].result += " Вместо программы сдаётся пересказ."

    class TitleOnly:
        async def generate(self, schema, _prompt, payload):
            data = json.loads(payload)
            key = next(iter(data["requirements"]))
            title = data["after"]["task:1"]["title"]
            return schema(state="preserved", reason="Название осталось прежним", requirements_checked=list(data["requirements"]),
                          evidence=[Witness(requirement_id=key, source_quote=data["requirements"][key], part="task:1",
                                            field="title", before_quote=title, after_quote=title)]), CallMetrics("test", 1, 1, 1)

    monkeypatch.setattr(repair_guard, "client_factory", TitleOnly)
    result = asyncio.run(repair_guard.assess(draft, candidate, ["task:1"]))
    assert result.state == "unverified"
