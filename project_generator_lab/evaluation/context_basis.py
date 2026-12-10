"""Evidence gate shared by fresh judgments and read-only projections of old reports."""
from dataclasses import dataclass
from typing import Literal

from .inputs import contract
from .models import ContextBasis, Evidence, Snapshot


@dataclass(frozen=True)
class Qualification:
    state: Literal["no_data", "unverified"]
    reason: str
    question: str


def literal(evidence: Evidence | None, snapshot: Snapshot, visible: dict[str, list[str]] | None) -> bool:
    return bool(evidence and any(u.id == evidence.unit and evidence.quote in u.text for u in snapshot.units)
                and (visible is None or any(evidence.quote in text for text in visible.get(evidence.unit, []))))


def project_text(evidence: Evidence | None, snapshot: Snapshot) -> bool:
    # A plan or input declaration cannot masquerade as issued learner instructions.
    return bool(evidence and evidence.unit.startswith(("task:", "file:"))
                and any(u.id == evidence.unit and u.kind != "inputs" for u in snapshot.units))


def qualify(number: int, basis: ContextBasis | None, snapshot: Snapshot,
            visible: dict[str, list[str]] | None = None) -> Qualification | None:
    if number not in {22, 28}:
        return None
    inputs = contract(snapshot)
    fact = (inputs.environment_rules if number == 22 else inputs.grading_rules) if inputs else None
    known = bool(fact and fact.available)
    rule, observation = (basis.rule, basis.observation) if basis else (None, None)
    grounded = (literal(rule, snapshot, visible) and literal(observation, snapshot, visible)
                and project_text(observation, snapshot) and rule is not None and observation is not None
                and rule.quote.strip() != observation.quote.strip())
    if grounded and basis:
        if basis.kind == "project_contradiction" and project_text(rule, snapshot):
            return None
        if (basis.kind == "external_rule" and fact and fact.available and rule
                and rule.unit in fact.sources and rule.quote in fact.value):
            return None
    subject = "подтверждённые условия и правила среды" if number == 22 else "правила оценивания платформы"
    question = ("Укажите допустимую среду, ограничения и подтверждающий документ либо две несовместимые инструкции проекта."
                if number == 22 else "Укажите правила rating и частичного зачёта с источником либо явное противоречие в правилах самого проекта.")
    return Qualification(state="unverified" if known else "no_data",
        reason=f"Отрицательная оценка не подтверждена: нужны {subject} с источником или явное противоречие внутри проекта. Отсутствие сведений не является доказанным дефектом.",
        question=question)
