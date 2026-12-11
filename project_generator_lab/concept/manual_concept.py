"""Manual concept text revisions: immutable source version, explicit review, no generation on save."""

from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import Field

from .answer_cards import answer_revision
from .collaboration import effective_resolutions, resolved
from .dialogue import view
from .models import Concept, Contract, Event, RevisionChange
from .planning import build_evidence, fingerprint
from .review_context import PROMPT as MANUAL_REVIEW_CONTEXT
from .thread import Message, api, latest_run, load_thread, lock, now, save_thread
from .validation import source_registry

router = APIRouter()
TEXT_FIELDS = ("title", "program_summary", "project_role", "student_result")
TASK_TEXT_FIELDS = ("title", "action", "deliverable", "peer_check", "independent_choice", "support", "program_link")


class ConceptEdit(Contract):
    request_id: UUID
    run_id: UUID
    revision: str = Field(min_length=1, max_length=128)
    before: Concept
    concept: Concept


def protected_structure(concept: Concept) -> dict[str, object]:
    """Text edits cannot silently change OR mappings, hours, task count, evidence or boundaries."""
    fields = concept.model_dump(exclude=set(TEXT_FIELDS))
    fields["tasks"] = [task.model_dump(exclude=set(TASK_TEXT_FIELDS)) for task in concept.tasks]
    return fields


@router.post("/api/threads/{thread_id}/concept")
async def save_concept(thread_id: UUID, body: ConceptEdit) -> dict[str, object]:
    async with lock(str(thread_id)):
        thread = load_thread(thread_id)
        run = latest_run(thread)
        # The operation UUID is also the new version UUID: retry after a lost acknowledgement is read-only.
        if run.id == str(body.request_id):
            if (
                run.request.parent_run_id == body.run_id
                and run.baseline_concept == body.before
                and run.concept is not None
                and protected_structure(body.before) == protected_structure(body.concept)
                and run.concept.model_copy(update={"questions": body.concept.questions}) == body.concept
            ):
                return view(thread, run)
            raise HTTPException(409, "Этот запрос уже использован для другой редакции.")
        if run.id != str(body.run_id) or body.revision != answer_revision(thread) or run.concept != body.before:
            raise HTTPException(
                409, "Замысел или входы изменились. Ваш черновик сохранён: сверьте его с текущей версией."
            )
        if run.status not in {"review", "interrupted"} or not run.concept:
            raise HTTPException(409, "Редактировать можно только неподтверждённый черновик замысла.")
        original_inputs, current_inputs = run.request.brief.model_dump(), thread.draft.model_dump()
        changed = {key for key in original_inputs if original_inputs[key] != current_inputs[key]}
        if set(changed) - {"notes"} or any(message.status == "pending" for message in thread.messages):
            raise HTTPException(409, "Сначала учтите изменения входов и примите решение по ожидающим правкам.")
        if protected_structure(body.before) != protected_structure(body.concept):
            raise HTTPException(
                422, "Редактор меняет только текст замысла. ОР, часы, состав заданий, источники и границы сохраняются."
            )
        texts = [str(getattr(body.concept, key)) for key in TEXT_FIELDS]
        texts.extend(
            str(getattr(task, key)) for task in body.concept.tasks for key in TASK_TEXT_FIELDS if key != "program_link"
        )
        if any(len(text) > 12000 for text in texts) or not body.concept.title.strip():
            raise HTTPException(422, "Укажите название замысла; каждое текстовое поле должно содержать не более 12000 символов.")
        if len(body.concept.model_dump_json()) > 200000:
            raise HTTPException(422, "Черновик слишком большой: сократите текст.")
        if run.concept == body.concept and not changed:
            return view(thread, run)

        # Keep the approved task contract, material roles and frozen prompts; explicitly accepted notes get fresh evidence.
        child = run.model_copy(deep=True)
        child.id = str(body.request_id)
        child.request.request_id = body.request_id
        child.request.parent_run_id = body.run_id
        if changed:
            # Explicitly saving the correction also accepts the latest clarification text. All other inputs stay frozen.
            child.request.brief = thread.draft.model_copy(deep=True)
            child.input_approved_at = now()
            child.evidence, child.context_warnings = build_evidence(child.request)
            child.source_registry = source_registry(child.request, child.evidence)
            child.prompt_snapshots["manual_review_context"] = MANUAL_REVIEW_CONTEXT.read_text(encoding="utf-8")
        child.request.resolved_questions = [
            *effective_resolutions(run),
            *(answer for message in thread.messages if message.status == "applied" for answer in message.answers),
        ][-200:]
        child.fingerprint = fingerprint(child.request)
        child.created_at = now()
        child.concept = body.concept.model_copy(deep=True)
        child.baseline_concept = run.concept.model_copy(deep=True)
        child.baseline_approved_at = None
        child.approved_at = None
        child.review = None
        child.review_attempts = []
        child.finding_decisions = []
        child.freshness = None
        child.skill_block = None
        child.status = "interrupted"
        child.error = "Правки сохранены. Запустите повторную проверку замысла."
        child.auto_continue = False
        values = child.request.brief.model_dump()
        for questions in (child.input_card, child.concept):
            if questions:
                questions.questions = [
                    question
                    for question in questions.questions
                    if not resolved(question.question, question.key, values, child.request.resolved_questions)
                ]
        child.changes = [
            RevisionChange(
                location="concept", before=run.concept.model_dump_json(), after=body.concept.model_dump_json()
            )
        ]
        if changed:
            child.changes.append(RevisionChange(location="brief.notes", before=run.request.brief.notes,
                                                after=child.request.brief.notes))
        else:
            # A later text-only correction still carries a historical interpreter card; keep that provenance visible.
            child.changes.extend(change.model_copy(deep=True) for change in run.changes if change.location == "brief.notes")
        child.events = [
            Event(stage="inputs_approval", status="done", message="Исходные ОР и ограничения сохранены без изменений."),
            Event(
                stage="design",
                status="done",
                message="Текст замысла отредактирован методологом. Нужна повторная проверка.",
            ),
        ]
        # Save the version before publishing its pointer. A failed pointer write leaves a recoverable orphan only.
        path = api().RUNS_DIR / f"{child.id}.json"
        if path.exists():
            # Never overwrite another project, including on collision with an explicitly supplied operation UUID.
            existing = api().load_run(body.request_id)
            if (
                existing.request.parent_run_id != body.run_id
                or existing.baseline_concept != body.before
                or existing.concept != child.concept
                or existing.request != child.request
            ):
                raise HTTPException(409, "Этот идентификатор уже используется. Обновите страницу и повторите правку.")
            child = existing
        else:
            api().save_run(child)
        thread.runs.append(child.id)
        thread.messages.append(
            Message(
                id=body.request_id.hex,
                role="system",
                run_id=child.id,
                text="Правки замысла сохранены. Следующий шаг — повторная проверка без генерации заданий заново.",
            )
        )
        save_thread(thread)
        return view(thread, child)
