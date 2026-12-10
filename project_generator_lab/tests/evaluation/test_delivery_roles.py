"""Artifact presence, intended recipient and learner exposure are independent facts."""
import json

import pytest
from project_generator_lab.evaluation import engine
from project_generator_lab.evaluation.assessment import normalized
from project_generator_lab.evaluation.inputs import Fact, FileRole, Inputs, contract, exposure_qualification
from project_generator_lab.evaluation.models import Context, Evaluation, EvaluationBatch, Evidence, ModelVerdict, Unit
from project_generator_lab.evaluation.repository import Identity, read
from project_generator_lab.evaluation.snapshot import build
from project_generator_lab.tests.evaluation.test_evaluation import draft as draft  # noqa: F401
from project_generator_lab.tests.evaluation.test_repository import source


def witness(snapshot, unit_id):
    unit = next(u for u in snapshot.units if u.id == unit_id)
    return Evidence(unit=unit.id, quote=unit.text[:100])


def test_generated_author_archive_does_not_prove_checklist_exposure(draft):
    frozen = build(draft, Context(full_sources=True))
    inputs = contract(frozen)
    assert inputs is not None and inputs.package_kind == "author"
    checklist = inputs.files["check-list.yml"]
    assert checklist.purpose == "reviewer" and checklist.delivery == "unknown"
    assert checklist.basis == "declaration" and checklist.sources == ["input:delivery_policy"]
    assert inputs.distribution.state == "declared"
    for path in ["README.md", *[f"materials/{m.path}" for m in draft.materials]]:
        assert inputs.files[path].delivery == "issued"
        assert inputs.files[path].basis == "declaration"
    assert exposure_qualification(35, [witness(frozen, "file:check-list.yml")], [], frozen) is not None
    assert exposure_qualification(35, [witness(frozen, "file:check-list.yml")], ["check-list.yml"], frozen) is not None


def test_unknown_checklist_exposure_is_not_an_automatic_content_failure_or_pass(draft):
    frozen = build(draft, Context(full_sources=True))
    report = engine.initial(draft, frozen, "fake", True)
    item = ModelVerdict(criterion=35, state="assessed", mark=-1, reason="Первый судья приписал авторский чек-лист участнику.",
                        evidence=[witness(frozen, "file:check-list.yml")])
    engine.accept(report, EvaluationBatch(results=[item]), [35])
    assert report.verdicts[34].state == "unverified" and report.verdicts[34].mark is None


def test_same_expected_value_in_learner_instructions_is_not_a_keyword_trigger(draft):
    frozen = build(draft, Context(full_sources=True))
    readme = next(u for u in frozen.units if u.id == "file:README.md")
    readme.text += "\nПример: для входа [2, 1] ожидается [1, 2]. Это формат проверяемого вывода."
    ref = Evidence(unit=readme.id, quote="Пример: для входа [2, 1] ожидается [1, 2].")
    assert exposure_qualification(35, [ref], [], frozen) is None
    assert exposure_qualification(26, [witness(frozen, "file:check-list.yml")], [], frozen) is None


@pytest.mark.parametrize("body,purpose", [
    ("def solve(items):\n    return sorted(items)\n", "reviewer"),
    ("PRIVATE_TEST_CREDENTIAL = 'dummy-example-only'\n", "input"),
])
def test_explicitly_student_issued_solution_or_secret_is_still_assessable(tmp_path, body, purpose):
    source(tmp_path)
    (tmp_path / "exposed.txt").write_text(body, encoding="utf-8")
    inputs = Inputs(origin="repository", package_kind="student",
        files={"exposed.txt": FileRole(purpose=purpose, delivery="issued", basis="manifest", sources=["input:provided"])})
    frozen = read(tmp_path, inputs=inputs).snapshot
    assert contract(frozen).files["exposed.txt"].delivery == "issued"
    evidence = [witness(frozen, "file:exposed.txt")]
    assert exposure_qualification(35, evidence, [], frozen) is None
    assert exposure_qualification(35, evidence, ["exposed.txt"], frozen) is None
    report = engine.initial(Identity("00000000-0000-4000-8000-000000000235", "local"), frozen, "fake", True)
    engine.accept(report, EvaluationBatch(results=[ModelVerdict(criterion=35, state="assessed", mark=-1,
        reason="Решение или секрет действительно объявлены частью выдачи участнику.", evidence=evidence)]), [35])
    assert report.verdicts[34].state == "assessed" and report.verdicts[34].mark == -1


def test_reviewer_role_does_not_hide_an_explicit_student_distribution(tmp_path):
    source(tmp_path)
    inputs = Inputs(origin="repository", package_kind="student", files={
        "check-list.yml": FileRole(purpose="reviewer", delivery="issued", basis="declaration", sources=["input:provided"])})
    frozen = read(tmp_path, inputs=inputs).snapshot
    role = contract(frozen).files["check-list.yml"]
    assert role.purpose == "reviewer" and role.delivery == "issued" and role.basis == "declaration"
    assert exposure_qualification(35, [witness(frozen, "file:check-list.yml")], [], frozen) is None


@pytest.mark.parametrize("basis", ["declaration", "manifest"])
def test_a_known_exposed_file_is_not_skipped_when_the_whole_author_distribution_is_unknown(tmp_path, basis):
    source(tmp_path)
    (tmp_path / "reference.py").write_text("def solve(items):\n    return sorted(items)\n", encoding="utf-8")
    inputs = Inputs(origin="repository", package_kind="author", files={
        "reference.py": FileRole(purpose="reviewer", delivery="issued", basis=basis, sources=["input:provided"])})
    frozen = read(tmp_path, inputs=inputs).snapshot
    assert not contract(frozen).distribution.available
    report = engine.initial(Identity("00000000-0000-4000-8000-000000000236", "local"), frozen, "fake", True)
    assert report.verdicts[34].state == "pending"
    evidence = [witness(frozen, "file:reference.py")]
    engine.accept(report, EvaluationBatch(results=[ModelVerdict(criterion=35, state="assessed", mark=-1,
        reason="Конкретное решение явно выдано участнику, несмотря на авторскую папку.", evidence=evidence)]), [35])
    assert report.verdicts[34].state == "assessed" and report.verdicts[34].mark == -1


def test_one_known_exposed_file_does_not_prove_the_whole_author_distribution_is_safe(tmp_path):
    source(tmp_path)
    inputs = Inputs(origin="repository", package_kind="author", files={
        "README.md": FileRole(purpose="instructions", delivery="issued", basis="declaration", sources=["input:provided"])})
    frozen = read(tmp_path, inputs=inputs).snapshot
    report = engine.initial(Identity("00000000-0000-4000-8000-000000000237", "local"), frozen, "fake", True)
    engine.accept(report, EvaluationBatch(results=[ModelVerdict(criterion=35, state="assessed", mark=1,
        reason="Модель необоснованно объявила всю выдачу безопасной.", evidence=[witness(frozen, "file:README.md")])]), [35])
    assert report.verdicts[34].state == "unverified" and report.verdicts[34].mark is None


def test_filename_recognition_does_not_publish_external_author_checklist(tmp_path):
    source(tmp_path)
    frozen = read(tmp_path, inputs=Inputs(origin="repository", package_kind="author")).snapshot
    role = contract(frozen).files["check-list.yml"]
    assert role.purpose == "reviewer" and role.delivery == "unknown" and role.basis == "location_hint"
    assert exposure_qualification(35, [witness(frozen, "file:check-list.yml")], [], frozen) is not None


def test_legacy_generator_manifest_is_reinterpreted_without_rewriting_history(draft):
    frozen = build(draft, Context(full_sources=True))
    inputs = contract(frozen)
    inputs.version, inputs.package_kind = "2", "student"
    inputs.distribution = Fact(state="confirmed", value="Фактически собранный комплект участника", sources=["inventory"])
    for path, role in inputs.files.items():
        role.purpose = "instructions" if path in {"README.md", "check-list.yml"} else role.purpose
        role.delivery, role.basis, role.sources = "issued", "manifest", [f"inventory:{path}"]
    contract_unit = next(u for u in frozen.units if u.id == "input:contract")
    contract_unit.text = inputs.model_dump_json()
    before = frozen.model_dump_json()
    interpreted = contract(frozen)
    assert interpreted.files["check-list.yml"].purpose == "reviewer"
    assert interpreted.files["check-list.yml"].delivery == "unknown"
    assert frozen.model_dump_json() == before
    assert json.loads(contract_unit.text)["files"]["check-list.yml"]["delivery"] == "issued"
    report = engine.initial(draft, frozen, "fake", True)
    report.verdicts[34].state, report.verdicts[34].mark = "assessed", -1
    report.verdicts[34].evidence = [witness(frozen, "file:check-list.yml")]
    projected = next(v for v in normalized(report) if v.criterion == 35)
    assert projected.state == "unverified" and projected.mark is None
    assert report.verdicts[34].mark == -1


def test_p2p_fragment_without_a_delivery_claim_cannot_prove_student_exposure(draft):
    frozen = build(draft, Context(full_sources=True))
    ref = witness(frozen, "task:1:peer_checks")
    result = exposure_qualification(35, [ref], [], frozen)
    assert result is not None and result.state == "unverified"


def test_an_issued_readme_context_does_not_prove_exposure_of_a_cited_unknown_checklist(draft):
    frozen = build(draft, Context(full_sources=True))
    evidence = [witness(frozen, "file:README.md"), witness(frozen, "file:check-list.yml")]
    assert exposure_qualification(35, evidence, [], frozen) is not None
    # An explicit claim can establish which artifact is actually at issue; unrelated reviewer context
    # must not waive a real exposed solution in that independently declared learner-facing file.
    assert exposure_qualification(35, evidence, ["README.md"], frozen) is None
    assert exposure_qualification(35, evidence, ["check-list.yml"], frozen) is not None


def test_explicit_essential_exposure_survives_storage_and_historical_projection(tmp_path):
    source(tmp_path)
    fake_secret = "PRIVATE_TEST_CREDENTIAL = 'dummy-only-value'"
    readme = tmp_path / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8") + "\n" + fake_secret, encoding="utf-8")
    inputs = Inputs(origin="repository", package_kind="author", files={
        "README.md": FileRole(purpose="instructions", delivery="issued", basis="declaration", sources=["input:provided"]),
        "check-list.yml": FileRole(purpose="reviewer", delivery="unknown", basis="declaration", sources=["input:provided"])})
    frozen = read(tmp_path, inputs=inputs).snapshot
    report = engine.initial(Identity("00000000-0000-4000-8000-000000000238", "local"), frozen, "fake", True)
    engine.accept(report, EvaluationBatch(results=[ModelVerdict(criterion=35, state="assessed", mark=-1,
        reason="В явно выдаваемый README попали учетные данные; чек-лист — лишь контекст.",
        evidence=[Evidence(unit="file:README.md", quote=fake_secret), witness(frozen, "file:check-list.yml")],
        delivery_claims=["README.md"])]), [35])
    assert report.verdicts[34].state == "assessed" and report.verdicts[34].mark == -1
    restored = Evaluation.model_validate_json(report.model_dump_json())
    projected = next(v for v in normalized(restored) if v.criterion == 35)
    assert projected.state == "assessed" and projected.mark == -1


def test_full_author_manifest_and_missing_learner_dependencies_remain_checked(draft):
    frozen = build(draft, Context(full_sources=True))
    approved = [f.path for f in frozen.files if f.present]
    report = engine.initial(draft, build(draft, Context(full_sources=True), approved), "fake", False)
    assert "расходится" not in report.verdicts[39].reason
    draft.tasks[0].steps.append("Прочитай [необходимые данные](materials/new_input.csv).")
    report = engine.initial(draft, build(draft, Context(full_sources=True)), "fake", False)
    assert report.verdicts[30].confirmed_blocker
    assert any(f.path == "materials/new_input.csv" and not f.present for f in report.snapshot.files)


@pytest.mark.parametrize("path", ["review/private.yaml", "assessor.evidence"])
def test_legacy_role_correction_uses_source_kind_and_provenance_not_a_filename(path):
    from project_generator_lab.tests.evaluation.test_consilium_fixes import report

    frozen = report().snapshot
    text = "Материал проверяющего с ожидаемым результатом проверки."
    frozen.units.extend([Unit(id=f"file:{path}", title=path, text=text, kind="checklist"),
                         Unit(id=f"inventory:{path}", title="Опись", text="Файл присутствует в авторском архиве.", kind="inventory"),
                         Unit(id="inventory", title="Полная опись", text="Файлы архива.", kind="inventory")])
    inputs = Inputs(version="2", origin="generator", package_kind="student",
        distribution=Fact(state="confirmed", value="Собранный архив", sources=["inventory"]),
        files={path: FileRole(purpose="instructions", delivery="issued", basis="manifest", sources=[f"inventory:{path}"])})
    frozen.units.append(inputs.unit())
    assert contract(frozen).files[path].delivery == "unknown"
    assert exposure_qualification(35, [Evidence(unit=f"file:{path}", quote=text)], [], frozen) is not None
    # A genuine explicit declaration is not silently reversed even in a generator-origin history.
    inputs.files[path].basis = "declaration"
    next(u for u in frozen.units if u.id == "input:contract").text = inputs.model_dump_json()
    assert contract(frozen).files[path].delivery == "issued"
    assert exposure_qualification(35, [Evidence(unit=f"file:{path}", quote=text)], [], frozen) is None
