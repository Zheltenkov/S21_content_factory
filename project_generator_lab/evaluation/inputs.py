"""Source-bound assessment inputs and delivery roles; unknown facts are never negative grades."""
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from ..core.contracts import Contract
from .models import Evidence, Snapshot, Unit

INPUT_UNIT = "input:contract"


class Fact(Contract):
    state: Literal["missing", "declared", "confirmed", "conflicting"] = "missing"
    value: str = ""
    sources: list[str] = Field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.state in {"declared", "confirmed"} and bool(self.value) and bool(self.sources)


class FileRole(Contract):
    purpose: Literal["instructions", "input", "starter", "tool", "learner_output", "reference", "reviewer", "scaffold", "unknown"] = "unknown"
    delivery: Literal["issued", "not_issued", "unknown"] = "unknown"
    basis: Literal["manifest", "reference", "declaration", "location_hint", "unknown"] = "unknown"
    sources: list[str] = Field(default_factory=list)


class Inputs(Contract):
    version: str = "3"
    origin: Literal["generator", "repository"]
    package_kind: Literal["student", "author", "unknown"] = "unknown"
    outcomes: Fact = Field(default_factory=Fact)
    audience: Fact = Field(default_factory=Fact)
    prerequisites: Fact = Field(default_factory=Fact)
    workload: Fact = Field(default_factory=Fact)
    curriculum: Fact = Field(default_factory=Fact)
    approved_files: Fact = Field(default_factory=Fact)
    distribution: Fact = Field(default_factory=Fact)
    format: Fact = Field(default_factory=Fact)
    environment_rules: Fact = Field(default_factory=Fact)
    grading_rules: Fact = Field(default_factory=Fact)
    task_mode: Literal["numbered", "whole_project"] = "numbered"
    optional_known: bool = True
    story_known: bool = True
    theory_known: bool = True
    files: dict[str, FileRole] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)

    def unit(self) -> Unit:
        return Unit(id=INPUT_UNIT, title="Основания проверки и роли файлов", kind="inputs", text=self.model_dump_json())


def contract(snapshot: Snapshot) -> Inputs | None:
    unit = next((u for u in snapshot.units if u.id == INPUT_UNIT), None)
    if unit is None:
        return None
    result = Inputs.model_validate_json(unit.text)
    sources = {u.id for u in snapshot.units}
    for field in ("outcomes", "audience", "prerequisites", "workload", "curriculum", "approved_files", "distribution", "format",
                  "environment_rules", "grading_rules"):
        fact = getattr(result, field)
        if any(source not in sources for source in fact.sources):
            raise ValueError(f"Неизвестный источник входного параметра: {field}")
    for path, role in result.files.items():
        if any(source not in sources for source in role.sources):
            raise ValueError(f"Неизвестный источник роли файла: {path}")
    # Older generator snapshots labelled the author's ZIP itself as a confirmed student distribution.
    # Correct only that known provenance pattern on read; external declarations remain authoritative.
    if (result.origin == "generator" and result.version == "2" and result.package_kind == "student"
            and result.distribution.sources == ["inventory"]):
        checklist_units = {u.id.removeprefix("file:") for u in snapshot.units
                           if u.kind == "checklist" and u.id.startswith("file:")}
        for path in sorted(checklist_units):
            legacy_role = result.files.get(path)
            if (legacy_role and legacy_role.purpose == "instructions" and legacy_role.basis == "manifest"
                    and legacy_role.sources == [f"inventory:{path}"]):
                legacy_role.purpose, legacy_role.delivery, legacy_role.basis = "reviewer", "unknown", "location_hint"
                result.notes.append("Исторический авторский ZIP не подтверждает выдачу чек-листа участнику: " + path)
    return result


@dataclass(frozen=True)
class ExposureQualification:
    """A missing distribution fact is uncertainty, never a successful criterion or a content repair."""
    reason: str
    question: str
    state: Literal["unverified"] = "unverified"


def exposure_qualification(number: int, evidence: list[Evidence], delivery_claims: list[str],
                           snapshot: Snapshot) -> ExposureQualification | None:
    """Qualify exposure-dependent remarks without suppressing known student-facing secrets/solutions.

    Explicit claims identify the files essential to an exposure judgment. When omitted, a reviewer-only
    witness cannot by itself establish student exposure. A concrete issued non-reviewer file remains
    assessable; its content still needs a semantic judgment, not a filename or keyword classifier.
    """
    if number != 35:
        return None
    inputs = contract(snapshot)
    if inputs is None:
        return None

    def issued(path: str) -> bool:
        role = inputs.files.get(path)
        if role is None or role.delivery != "issued":
            return False
        # Referencing a file is not publication. An explicit external student-package declaration
        # may establish the whole scope; generator author bundles cannot infer that from inventory.
        return bool(role.sources and role.basis in {"manifest", "declaration"}
                    or inputs.origin == "repository" and inputs.package_kind == "student" and inputs.distribution.available)

    uncertain = [path for path in delivery_claims if not issued(path)]
    units = {u.id: u for u in snapshot.units}
    if not delivery_claims:
        cited_paths = {e.unit.removeprefix("file:") for e in evidence if e.unit.startswith("file:")}
        cited_paths.update(e.unit.removeprefix("inventory:") for e in evidence if e.unit.startswith("inventory:"))
        reviewer_paths = {path for path in cited_paths
                          if path in inputs.files and inputs.files[path].purpose == "reviewer"
                          or f"file:{path}" in units and units[f"file:{path}"].kind == "checklist"}
        # An issued README can merely provide task context, while the alleged answer is in an unknown
        # checklist. Mixed witnesses need explicit essential delivery_claims instead of a guessed cause.
        uncertain = sorted(path for path in reviewer_paths if not issued(path))
        peer_only = any(e.unit.startswith("task:") and e.unit.endswith((":peer_checks", ":check"))
                        for e in evidence)
        if peer_only and not any(issued(path) for path in reviewer_paths) and not uncertain:
            uncertain = ["условия P2P без подтверждённого канала выдачи"]
    if not uncertain:
        return None
    return ExposureQualification(
        reason="Не подтверждено, что участник получает материалы, от выдачи которых зависит замечание: "
               + ", ".join(uncertain) + ". Наличие в авторском архиве или просмотр проверяющим не доказывают выдачу учащемуся.",
        question="Уточните получателя и момент доступа к этим материалам. Ожидаемые значения тестового ввода "
                 "сами по себе не означают случайно выданное готовое решение.")


def missing_for(number: int, inputs: Inputs | None) -> list[str]:
    if inputs is None:
        return []  # Historical snapshots retain their recorded interpretation until a fresh check.
    fields: dict[int, tuple[str, ...]] = {1:("outcomes",), 2:("outcomes",), 3:("outcomes",),
        5:("audience",), 6:("audience", "workload"), 7:("audience", "workload"),
        8:("curriculum",), 35:("distribution",), 40:("approved_files",)}
    titles = {"outcomes":"исходные образовательные результаты", "audience":"целевая аудитория", "workload":"плановая трудоёмкость",
              "curriculum":"учебный план", "distribution":"подтверждённый состав выдачи участнику", "approved_files":"утверждённый перечень файлов"}
    # A concrete exposed file can prove a negative finding even when the whole distribution is unknown.
    # References from instructions and filename hints alone do not establish such exposure.
    known_exposure = any(role.delivery == "issued" and role.basis in {"manifest", "declaration"} and role.sources
                         and role.purpose != "scaffold" for role in inputs.files.values())
    missing = [titles[field] for field in fields.get(number, ()) if not getattr(inputs, field).available
               and not (number == 35 and field == "distribution" and known_exposure)]
    if number in {53,54} and not inputs.format.available:
        missing.append("индивидуальный или групповой формат")
    if number in {3,4,19} and not inputs.optional_known:
        missing.append("явная обязательность и бонусная часть")
    return missing
