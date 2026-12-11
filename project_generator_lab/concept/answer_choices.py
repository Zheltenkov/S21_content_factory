"""Check answer presentation without selecting an answer or inventing unknown facts."""
from .models import Brief, Finding, Question


def actionable_questions(questions: list[Question], brief: Brief) -> list[Question]:
    """Absent optional programme results remain context, not another mandatory interview.

    Keep real choices, explicitly critical questions and mixed dependencies. Never infer
    programme outcomes from the project's outcomes or from a programme's name.
    """
    return [q for q in questions if not (
        not q.blocking and not q.options and not brief.program_outcomes.strip()
        and ("program_outcomes" in q.depends_on or (not q.depends_on and q.key in {"program.outcomes", "program_outcomes"}))
        and set(q.depends_on) <= {"program_outcomes", "program", "block"}
    )]


def choice_issues(questions: list[Question]) -> list[Finding]:
    findings = []
    reserved = {"свой ответ", "другое", "пока неизвестно", "пропустить"}
    for question in questions:
        options = [" ".join(option.casefold().split()).strip(" .:!?") for option in question.options]
        missing = not options
        invalid = bool(options) and (len(options) not in {2, 3} or len(set(options)) != len(options)
                                    or any(not option or option in reserved for option in options))
        if missing or invalid:
            findings.append(Finding(severity="warning", origin="system", rule_id="answer_choices",
                message="Нужны понятные варианты ответа: " + question.question,
                suggestion="Предложи три разных решения, а для действительно двоичного выбора — два. "
                "Не выбирай за человека и не добавляй варианты «Другое» или «Пока неизвестно». "
                "Если неизвестен точный внешний факт, предложи условные способы организовать работу или подтвердить его. "
                "Не утверждай доступность среды, версии или источника без основания."))
    return findings
