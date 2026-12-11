"""Supplement older cards with real alternatives without rewriting their frozen questions."""

import hashlib
import json
from pathlib import Path
from typing import Annotated

from fastapi import HTTPException
from pydantic import Field, model_validator

from ..core.contracts import Contract
from ..core.llm import ModelClient, ModelUnavailable
from ..core.storage import write_model
from .models import Run
from .question_context import current_question
from .thread import QuestionContext, Thread, api, thread_path

PROMPT = Path(__file__).parent / "prompts" / "question_choices.md"


class QuestionChoices(Contract):
    options: list[Annotated[str, Field(min_length=5, max_length=400)]] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def distinct_solutions(self) -> "QuestionChoices":
        values = [" ".join(value.casefold().split()).strip(" .:!?") for value in self.options]
        if len(set(values)) != len(values) or any(value in {"свой ответ", "другое", "пока неизвестно", "пропустить"} for value in values):
            raise ValueError("Нужны разные содержательные решения, а не служебные ответы.")
        return self


async def complete_choices(thread: Thread, run: Run, context: QuestionContext) -> QuestionChoices:
    question = current_question(thread, run, context)
    if run.status not in {"input_review", "review"}:
        raise HTTPException(409, "Дождитесь завершения текущего этапа и обновите карточку.")
    if 2 <= len(question.options) <= 3:
        return QuestionChoices(options=question.options)
    system = PROMPT.read_text(encoding="utf-8")
    payload = {"question": question.model_dump(), "brief": thread.draft.for_concept()}
    # The cache is scoped to the owned thread and exact question, inputs and prompt version. Reloads are free.
    digest = hashlib.sha256((system + json.dumps(payload, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
    path = thread_path(thread.id).parent / "question-options" / thread.id / f"{digest}.json"
    if path.is_file():
        return QuestionChoices.model_validate_json(path.read_text(encoding="utf-8"))
    try:
        client: ModelClient = api().ModelClient()
        result, _ = await client.generate(QuestionChoices, system, json.dumps(payload, ensure_ascii=False))
    except ModelUnavailable as error:
        raise HTTPException(503, "Не удалось подготовить варианты. Повторите попытку или напишите ответ в чате.") from error
    write_model(path, result)
    return result
