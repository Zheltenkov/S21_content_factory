"""Read-only task contracts derived from the approved handoff, including legacy drafts."""
from pydantic import Field

from ..core.contracts import Contract
from .models import ContentDraft


class TaskContract(Contract):
    number: int
    title: str
    required: bool
    outcome_numbers: list[int]
    outcomes: list[str]
    action: str
    deliverable: str
    peer_check: str
    independent_choice: str
    support: str
    prerequisites: str
    audience: str
    tools: str
    constraints: str
    format: str
    group_size: int | None
    program_link: str
    hours: float
    source: str
    generated: bool = False
    material_paths: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)


def task_contract(draft: ContentDraft, number: int) -> TaskContract:
    """Preserve agreed wording. Unknown conditions become questions, never invented requirements."""
    plan = next(t for t in draft.handoff.tasks if t.number == number)
    outcomes = draft.handoff.outcomes
    questions = []
    if not plan.outcome_numbers or any(n < 1 or n > len(outcomes) for n in plan.outcome_numbers):
        questions.append("Уточните связь задания с образовательными результатами замысла.")
    if not plan.support:
        questions.append("В замысле не указаны исходные данные или опоры для начала задания.")
    if not plan.peer_check:
        questions.append("Уточните, какое наблюдение пира подтверждает результат задания.")
    if not draft.handoff.start_level and not draft.handoff.start_skills:
        questions.append("Входная подготовка аудитории не указана.")
    return TaskContract(
        number=number, title=plan.title, required=not plan.optional,
        outcome_numbers=plan.outcome_numbers,
        outcomes=[outcomes[n - 1] for n in plan.outcome_numbers if 1 <= n <= len(outcomes)],
        action=plan.action, deliverable=plan.deliverable, peer_check=plan.peer_check,
        independent_choice=plan.independent_choice, support=plan.support,
        prerequisites="\n".join(filter(None, [draft.handoff.start_level, draft.handoff.start_skills])),
        audience=draft.handoff.audience, tools=draft.handoff.tools, constraints=draft.handoff.constraints,
        format=draft.handoff.format, group_size=draft.handoff.group_size, program_link=plan.program_link,
        hours=plan.hours,
        source=f"handoff.task:{number}", generated=draft.task(number) is not None,
        material_paths=[f"materials/{m.path}" for m in draft.materials if number in m.tasks],
        questions=questions,
    )


def source_text(value: object) -> str:
    """Readable, deterministic sources: preserve real newlines instead of Python repr escapes."""
    if isinstance(value, dict):
        return "\n\n".join(f"{key}:\n{source_text(item)}" for key, item in sorted(value.items()))
    if isinstance(value, list):
        return "\n\n".join(f"{index}. {source_text(item)}" for index, item in enumerate(value, 1))
    return str(value)


def requirements(draft: ContentDraft, number: int) -> dict[str, str]:
    """Entire original fields retain success requirements AND allowed negative branches together."""
    contract = task_contract(draft, number)
    values = {f"task:{number}:{field}": str(getattr(contract, field))
              for field in ("action", "deliverable", "peer_check", "independent_choice", "tools", "constraints",
                            "support", "prerequisites", "audience", "program_link", "format", "group_size", "hours", "required")
              if getattr(contract, field) not in (None, "", [])}
    values.update({f"outcome:{n}": draft.handoff.outcomes[n-1]
                   for n in contract.outcome_numbers if 1 <= n <= len(draft.handoff.outcomes)})
    # A customer restriction may occur only in an attachment. Do not infer that the plan replaced it.
    for key in ("customer_requirements", "student_result", "output_package", "checking", "project_role",
                "prerequisites", "later_use", "out_of_scope", "skills", "review_notes", "rules"):
        value = getattr(draft.handoff, key, None)
        if value not in (None, "", [], {}):
            values[f"project:{key}"] = source_text(value)
    for index, source in enumerate(draft.handoff.sources):
        if source.role in {"requirement", "customer"} and source.text:
            values[f"source:{index}:{source.name}"] = source.text
    return values


def critic_requirements(draft: ContentDraft, number: int) -> dict[str, str]:
    values = requirements(draft, number)
    source = task_contract(draft, number)
    for field in ("support", "prerequisites", "audience", "program_link"):
        if getattr(source, field):
            values[f"task:{number}:{field}"] = str(getattr(source, field))
    return values

def contracts(draft: ContentDraft) -> dict[str, object]:
    return {"version": "1.0", "basis": "Согласованный замысел", "content_digest": draft.digest(),
            "tasks": [task_contract(draft, t.number).model_dump() for t in draft.handoff.tasks],
            "note": "Контракт задаёт намерение. Соответствие готового текста проверяется по фактическим действиям и сдаче."}
