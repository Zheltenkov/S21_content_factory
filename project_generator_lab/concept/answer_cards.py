"""Deterministic answers to explicit cards; no model, stage transition or inferred field mutation."""

import hashlib
import json
from collections import Counter
from typing import Literal

from fastapi import HTTPException

from .answers import recorded_answers
from .collaboration import Resolution, basis
from .models import Run
from .patches import apply_patches, build_patches, supersede
from .thread import Message, QuestionAnswerRequest, Thread


def answer_revision(thread: Thread) -> str:
    """Bind the card to all current inputs and pending edits, not just the notes field."""
    state = {"draft": thread.draft.model_dump(),
             "pending": [m.model_dump() for m in thread.messages if m.status == "pending"]}
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def only_recorded_answers(message: Message, thread: Thread, run: Run) -> bool:
    """Only a pure answer-note proposal can be replaced without losing unrelated human decisions."""
    if len(message.patches) != 1 or not message.answers or message.run_id != run.id:
        return False
    patch = message.patches[0]
    if patch.field != "notes" or patch.origin != "answer" or patch.before != thread.draft.notes:
        return False
    questions = [*(run.input_card.questions if run.input_card else []), *(run.concept.questions if run.concept else [])]
    expected: list[str] = []
    heads: list[str] = []
    for answer in message.answers:
        if not 1 <= answer.number <= len(questions) or questions[answer.number - 1].question != answer.question:
            return False
        head = f"Ответ на вопрос «{answer.question}»:"
        content = f"Пока неизвестно: {answer.answer}" if answer.state == "unknown" else answer.answer
        heads.append(head)
        expected.append(f"{head} {' '.join(content.split())}")
    # Account for replacement of an earlier answer; all unrelated notes must survive byte-for-byte and in order.
    kept = [line for line in thread.draft.notes.rstrip().splitlines() if line and not line.startswith(tuple(heads))]
    proposed = str(patch.after or "").splitlines()
    return proposed[:len(kept)] == kept and Counter(proposed[len(kept):]) == Counter(expected)


def save_answer(thread: Thread, run: Run, request: QuestionAnswerRequest) -> None:
    """Record exactly the human's answer in the existing notes/patch/resolution lifecycle."""
    message_id = request.request_id.hex
    previous = next((m for m in thread.messages if m.id == message_id), None)
    state: Literal["unknown", "answered"] = "unknown" if request.unknown else "answered"
    if previous:
        # An HTTP retry must not append twice or resurrect a rejected proposal.
        if previous.run_id == str(request.run_id) and any(
            (a.number, a.question, a.key, a.answer, a.state)
            == (request.number, request.question, request.key, request.answer, state) for a in previous.answers
        ):
            return
        raise HTTPException(409, "Этот идентификатор запроса уже использован для другого ответа.")
    if str(request.run_id) != run.id or request.revision != answer_revision(thread):
        raise HTTPException(409, "Задание изменилось. Обновите карточку; ваш ответ можно сохранить после сверки.")
    questions = [*(run.input_card.questions if run.input_card else []), *(run.concept.questions if run.concept else [])]
    if request.number > len(questions):
        raise HTTPException(409, "Вопрос больше не относится к текущей версии. Обновите карточку.")
    question = questions[request.number - 1]
    if (question.question, question.key) != (request.question, request.key):
        raise HTTPException(409, "Вопрос изменился. Сверьте ответ с новой карточкой.")

    # Work on a copy so validation or a conflicting pending patch cannot partly change the thread.
    updated = thread.model_copy(deep=True)
    waiting = [m for m in updated.messages if m.status == "pending" and any(p.field == "notes" for p in m.patches)]
    # Superseding rejects a whole message, not one patch. Refuse mixed or free-form proposals instead of dropping them.
    if len(waiting) > 1 or any(not only_recorded_answers(m, updated, run) for m in waiting):
        raise HTTPException(409, "Есть несогласованные правки уточнений или других полей. Сначала примените или отклоните их; затем сохраните ответ.")
    waiting_notes = next((p for m in reversed(waiting) for p in m.patches if p.field == "notes"), None)
    content = f"Пока неизвестно: {request.answer}" if request.unknown else request.answer
    changes, notes = recorded_answers(updated.draft, run, f"Вопрос {request.number}: {' '.join(content.split())}", [], waiting=waiting_notes)
    patches, validation_notes = build_patches(updated.draft, changes)
    if validation_notes:
        raise HTTPException(422, " ".join(validation_notes))
    # Carry answers whose notes survive replacement of the previous pending notes proposal.
    carried = [a.model_copy(deep=True) for m in waiting for a in m.answers if a.number != request.number]
    supersede(updated.messages, {p.field for p in patches})
    values = {**updated.draft.model_dump(), **{p.field: p.after for p in patches}}
    answer = Resolution(message_id=message_id, number=request.number, key=question.key, question=question.question,
                        answer=request.answer, state=state, basis=basis(values, question.depends_on))
    reply = ("Условие сохранено как неизвестное. Оно не стало подтверждённым требованием."
             if request.unknown else "Ответ сохранён в уточнениях методолога.")
    message = Message(id=message_id, role="assistant", run_id=run.id, text=reply, kind="answer",
                      patches=patches, answers=[*carried, answer], notes=notes,
                      status="pending" if patches else "applied")
    updated.messages.append(Message(role="methodologist", text=f"Вопрос {request.number}: {content}", run_id=run.id))
    updated.messages.append(message)
    if patches and updated.draft.collaboration_mode == "assisted":
        apply_patches(updated, message)
    elif patches:
        message.text += " Примените ответ к рабочему заданию, когда будете готовы."
    thread.draft, thread.messages = updated.draft, updated.messages
