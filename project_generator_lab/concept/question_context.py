"""Validate an explicit UI question reference before spending a model call."""

from fastapi import HTTPException

from .answer_cards import answer_revision
from .models import Question, Run
from .thread import QuestionContext, Thread


def current_question(thread: Thread, run: Run, context: QuestionContext) -> Question:
    questions = [*(run.input_card.questions if run.input_card else []),
                 *(run.concept.questions if run.concept else [])]
    if (str(context.run_id) != run.id or context.revision != answer_revision(thread)
            or context.number > len(questions)):
        raise HTTPException(409, "Вопрос или входы изменились. Обновите карточку; ваш текст сохранён в поле чата.")
    question = questions[context.number - 1]
    if (question.key, question.question) != (context.key, context.question):
        raise HTTPException(409, "Вопрос изменился. Сверьте ответ с текущей карточкой.")
    return question
