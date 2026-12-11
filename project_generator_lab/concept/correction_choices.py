"""Read-only alternatives for one authoritative finding; applying stays an explicit editor action."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import Field, model_validator

from ..core.contracts import Contract
from ..core.llm import ModelUnavailable
from ..core.storage import write_model
from .answer_cards import answer_revision
from .models import Brief, Run
from .thread import FIELDS, Thread, api, latest_run, load_thread, lock, thread_path

router = APIRouter()
PROMPT = Path(__file__).parent / "prompts" / "correction_choices.md"
TASK_FIELDS = {"action", "deliverable", "peer_check", "independent_choice", "support"}
# These are clarifications, not a channel for silently changing outcomes, hours or mandatory scope.
BRIEF_FIELDS = {"start_level", "start_skills", "audience", "notes"}


class CorrectionRequest(Contract):
    run_id: UUID
    revision: str = Field(min_length=1, max_length=128)
    source: Literal["finding", "decision"]
    index: int = Field(ge=0)
    task_number: int | None = Field(default=None, ge=1)


class CorrectionText(Contract):
    field: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=12000)


class CorrectionOption(Contract):
    title: str = Field(min_length=5, max_length=160)
    explanation: str = Field(min_length=5, max_length=700)
    edits: list[CorrectionText] = Field(min_length=1, max_length=3)
    evidence_ids: list[str] = Field(min_length=1, max_length=12)


class CorrectionChoices(Contract):
    options: list[CorrectionOption] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def distinct_options(self) -> "CorrectionChoices":
        titles = [" ".join(option.title.casefold().split()) for option in self.options]
        edits = [tuple(sorted((e.field, e.value.strip()) for e in option.edits)) for option in self.options]
        if len(set(titles)) != len(titles) or len(set(edits)) != len(edits):
            raise ValueError("Нужны разные варианты исправления.")
        if any(len({e.field for e in option.edits}) != len(option.edits) for option in self.options):
            raise ValueError("Поле не должно повторяться внутри варианта.")
        return self


class CorrectionResult(Contract):
    choices: CorrectionChoices
    allowed_fields: list[str]
    # Keep the exact model inputs and accounting with the cache, outside immutable project versions.
    payload: str
    prompt: str
    metrics: dict[str, str | int]


def correction_payload(thread: Thread, run: Run, body: CorrectionRequest) -> tuple[dict[str, object], set[str]]:
    """Resolve server-owned findings and restrict the edit surface before any model invocation."""
    if run.id != str(body.run_id) or answer_revision(thread) != body.revision:
        raise HTTPException(409, "Проект изменился. Обновите страницу перед выбором правки.")
    if run.status not in {"review", "interrupted"} or not run.concept or not run.review:
        raise HTTPException(409, "Дождитесь проверки замысла.")
    if any(m.status == "pending" for m in thread.messages):
        raise HTTPException(409, "Сначала примите или отклоните ожидающие правки.")
    items = run.review.findings if body.source == "finding" else run.concept.decisions
    if body.index >= len(items):
        raise HTTPException(409, "Замечание уже изменилось. Обновите страницу.")
    item = items[body.index]
    if body.source == "decision" and getattr(item, "kind", None) != "conflict":
        raise HTTPException(422, "Выберите противоречие или замечание проверяющего.")
    source = item.model_dump()
    evidence_ids = set(item.evidence_ids)
    evidence_ids.update({"form.notes", "form.outcomes", "form.constraints", "form.hours"})
    if body.task_number is not None:
        n = body.task_number
        locations = source.get("concept_locations", [])
        if (body.source != "finding" or n > len(run.concept.tasks)
                or not any(loc == f"tasks.{n}" or loc.startswith(f"tasks.{n}.") for loc in locations)):
            raise HTTPException(422, "Это задание не связано с выбранным замечанием.")
        # Match the manual-save guard: a suggestion cannot hide unrelated changed requirements.
        current_inputs = thread.draft.model_dump()
        if any(current_inputs[key] != value for key, value in run.request.brief.model_dump().items()
               if key != "notes"):
            raise HTTPException(409, "Сначала согласуйте изменения исходных условий.")
        allowed = TASK_FIELDS
        target = run.concept.tasks[n - 1].model_dump()
    else:
        allowed = {ref[5:] for ref in item.evidence_ids if ref.startswith("form.")} & BRIEF_FIELDS
        allowed.add("notes")
        target = {key: getattr(thread.draft, key) for key in sorted(allowed)}
    # Current form evidence overrides the historical snapshot, including the latest human answers.
    evidence = [e.model_dump() for e in run.evidence if e.id in evidence_ids]
    for key in {ref[5:] for ref in evidence_ids if ref.startswith("form.")}:
        if key in FIELDS:
            evidence = [e for e in evidence if e["id"] != f"form.{key}"]
            evidence.append({"id": f"form.{key}", "text": getattr(thread.draft, key)})
    payload: dict[str, object] = {"source": source, "scope": "task" if body.task_number else "brief", "target": target,
               "allowed_fields": sorted(allowed), "brief": thread.draft.for_concept(),
               # Evidence is an ID-keyed set: iteration order must not change the paid cache key across workers.
               "concept": run.concept.model_dump(), "evidence": sorted(evidence, key=lambda item: str(item["id"]))}
    return payload, allowed


def validate_corrections(result: CorrectionChoices, allowed: set[str], evidence_ids: set[str], task: bool,
                         brief: Brief) -> None:
    """Reject the entire response, never silently drop unsafe fields from an otherwise plausible option."""
    for option in result.options:
        if any(edit.field not in allowed for edit in option.edits):
            raise ValueError("Предложение меняет защищённые или посторонние поля.")
        if not task and len(option.edits) != 1:
            raise ValueError("Исправление исходных данных открывается по одному полю.")
        if not set(option.evidence_ids) <= evidence_ids:
            raise ValueError("Нет проверяемого источника предложения.")
        if not task:
            edit = option.edits[0]
            Brief.model_validate({**brief.model_dump(), edit.field: edit.value})
            if edit.field == "notes" and brief.notes and brief.notes not in edit.value:
                raise ValueError("Предложение стирает ранее сохранённые уточнения.")


@router.post("/api/threads/{thread_id}/correction-options")
async def correction_options(thread_id: UUID, body: CorrectionRequest) -> dict[str, object]:
    async with lock(str(thread_id)):
        thread = load_thread(thread_id)
        run = latest_run(thread)
        payload, allowed = correction_payload(thread, run, body)
        system = PROMPT.read_text(encoding="utf-8")
        packed = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256((system + packed).encode()).hexdigest()
        path = thread_path(thread.id).parent / "correction-options" / thread.id / f"{digest}.json"
        evidence = payload["evidence"]
        assert isinstance(evidence, list)
        ids = {item["id"] for item in evidence}
        if path.is_file():
            try:
                saved = CorrectionResult.model_validate_json(path.read_text(encoding="utf-8"))
                result = saved.choices
                validate_corrections(result, allowed, ids, body.task_number is not None, thread.draft)
            except (ValueError, OSError) as error:
                # A damaged cache must not silently trigger another paid request or change the project.
                raise HTTPException(503, "Сохранённые варианты не читаются. Исправьте текст вручную; проект не изменён.") from error
        else:
            try:
                result, metrics = await api().ModelClient().generate(CorrectionChoices, system, packed)
                validate_corrections(result, allowed, ids, body.task_number is not None, thread.draft)
            except (ModelUnavailable, ValueError) as error:
                raise HTTPException(503, "Не удалось подготовить надёжные варианты. Можно исправить текст вручную или повторить запрос.") from error
            write_model(path, CorrectionResult(choices=result, allowed_fields=sorted(allowed), payload=packed,
                                               prompt=system, metrics=asdict(metrics)))
        validate_corrections(result, allowed, ids, body.task_number is not None, thread.draft)
        return {**result.model_dump(), "run_id": run.id, "revision": body.revision,
                "task_number": body.task_number, "cached_key": digest}
