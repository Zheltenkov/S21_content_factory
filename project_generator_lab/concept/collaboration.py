"""Durable answers and source precedence, independent of a model's chat history."""

import hashlib
import json
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from ..core.contracts import Contract

if TYPE_CHECKING:
    from .models import Run
    from .thread import Message


class Resolution(Contract):
    message_id: str = ""
    number: int = 0
    key: str = ""
    question: str
    answer: str
    # A received answer may explicitly leave an input unknown; it is not a confirmed project fact.
    state: Literal["answered", "unknown"] = "answered"
    basis: dict[str, str] = Field(default_factory=dict)


def signature(text: str) -> str:
    return " ".join(re.findall(r"[\wё]+", text.casefold().replace("ё", "е")))


def basis(values: Mapping[str, object], dependencies: list[str]) -> dict[str, str]:
    # An explicit dependency list permits precise reopening. With no list the answer is still passed to the model,
    # but code suppresses only the same wording, never guesses that different questions are equivalent.
    return {key: hashlib.sha256(json.dumps(values[key], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            for key in dependencies if key in values}


def resolved(question: str, key: str, values: Mapping[str, object], answers: list[Resolution]) -> bool:
    for answer in reversed(answers):
        same = signature(question) == signature(answer.question)
        # A semantic key may suppress a reworded question only with explicit, unchanged dependencies.
        same_key = bool(key and answer.key == key and answer.basis)
        if (same or same_key) and all(basis(values, [name]).get(name) == digest for name, digest in answer.basis.items()):
            return True
    return False


def received_numbers(messages: list["Message"], run_id: str) -> set[int]:
    """Received answers cease to be questions while their edits wait; rejected edits reopen them."""
    return {a.number for m in messages if m.run_id == run_id and m.status != "rejected" for a in m.answers}


def effective_resolutions(run: "Run") -> list[Resolution]:
    """Crossing a stage with an unanswered question means unknown, without mutating the frozen request.

    Saved approval timestamps are the durable evidence of continuing. Merely showing a question is not a skip.
    Explicit source-bound answers take precedence; computed unknowns are passed to the next writer as annotations.
    """
    values = run.request.brief.model_dump()
    # History stays in the request. Writers see the last still-applicable answer, not a superseded unknown/fact.
    latest: dict[str, Resolution] = {}
    for answer in run.request.resolved_questions:
        if all(basis(values, [name]).get(name) == digest for name, digest in answer.basis.items()):
            identity = f"key:{answer.key}" if answer.key and answer.basis else f"question:{signature(answer.question)}"
            latest[identity] = answer
    answers = list(latest.values())
    questions = [*(run.input_card.questions if run.input_card else []),
                 *(run.concept.questions if run.concept else [])]
    input_count = len(run.input_card.questions) if run.input_card else 0
    for number, question in enumerate(questions, 1):
        passed = run.input_approved_at if number <= input_count else run.approved_at
        if passed and not resolved(question.question, question.key, values, answers):
            answers.append(Resolution(number=number, key=question.key, question=question.question,
                                      answer="Пока неизвестно: ответ не указан при переходе к следующему этапу.",
                                      state="unknown", basis=basis(values, question.depends_on)))
    return answers
