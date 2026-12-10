"""Check answer presentation without selecting an answer or inventing unknown facts."""
from .models import Brief, Finding, Question


def choice_issues(questions: list[Question]) -> list[Finding]:
    schema = Brief.model_json_schema()
    categorical = {"format"}
    # Derive closed choices from the input contract, not from project-specific words.
    for name, prop in schema["properties"].items():
        if "$ref" in prop:
            prop = schema["$defs"][prop["$ref"].rsplit("/", 1)[-1]]
        if prop.get("type") == "boolean" or "enum" in prop:
            categorical.add(name)
    findings = []
    reserved = {"свой ответ", "другое", "пока неизвестно", "пропустить"}
    for question in questions:
        options = [" ".join(option.casefold().split()).strip(" .:!?") for option in question.options]
        missing = not options and bool(set(question.depends_on) & categorical)
        invalid = bool(options) and (len(options) not in {2, 3} or len(set(options)) != len(options)
                                    or any(not option or option in reserved for option in options))
        if missing or invalid:
            findings.append(Finding(severity="warning", origin="system", rule_id="answer_choices",
                message="Нужны понятные варианты ответа: " + question.question,
                suggestion="Предложи три разных решения, а для действительно двоичного выбора — два. "
                "Не выбирай за человека и не добавляй варианты «Другое» или «Пока неизвестно». "
                "Если нужен точный факт без разумных альтернатив, оставь свободный ответ."))
    return findings
