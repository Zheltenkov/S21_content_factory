"""Read-only field projection of written content for evidence binding and change inspection.

Both validators compare quotations with this representation. It intentionally keeps the
existing string form of lists and nested values, while omitting approval and author rationale.
Neither validator owns this view of the content domain.
"""

from pydantic import BaseModel

from .models import ContentDraft


def fields(draft: ContentDraft, part: str) -> dict[str, str]:
    """Return inspectable fields of an existing part without changing the draft.

    Addresses are the same ones used by content patches. A missing or unsupported part
    has no evidence fields. Metadata is excluded so status changes cannot become quotes.
    """
    obj: BaseModel | None
    if part.startswith("task:"):
        obj = draft.task(int(part.partition(":")[2]))
    elif part.startswith("material:"):
        obj = draft.material(part.partition(":")[2])
    elif part.startswith("topic:"):
        obj = draft.theory.topic(int(part.partition(":")[2])) if draft.theory else None
    else:
        obj = getattr(draft, part, None) if part in {"summary", "frame", "theory", "checklist"} else None
    if obj is None:
        return {}
    return {key: "\n".join(map(str, value)) if isinstance(value, list) else str(value)
            for key, value in obj.model_dump().items() if key not in {"status", "rationale"} and value is not None}
