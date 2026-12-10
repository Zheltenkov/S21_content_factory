"""Exact, scoped evidence for second readings, separate from the judge's broad context."""
import json
from dataclasses import dataclass

from .context import ContextLimit
from .models import Evaluation, Evidence, ModelVerdict, OutcomeMapping

# Program-wide summaries duplicate local requirements; include them only if the claim actually cites them.
GLOBAL_CONTEXT = {"input:curriculum", "input:concept", "input:registry"}


@dataclass
class ReviewContext:
    payload: str
    visible: dict[str, list[str]]


def build(report: Evaluation, claim: ModelVerdict, limit: int,
          chains: list[OutcomeMapping] | None = None) -> ReviewContext:
    """Keep complete relevant instructions. Bulk sources use exact quote windows with explicit coverage."""
    snapshot = report.snapshot
    references = [*claim.evidence, *([claim.cause.anchor] if claim.cause else [])]
    tasks = {int(e.unit.split(":")[1]) for e in references
             if e.unit.startswith("task:") and len(e.unit.split(":")) >= 3 and e.unit.split(":")[1].isdigit()}
    # Without a bound task, an absence claim must see all tasks instead of a favourable subset.
    if not tasks:
        tasks = set(snapshot.task_numbers)
    task_parts = {f"task:{n}" for n in tasks}
    cited = {e.unit for e in references}
    visible: dict[str, list[str]] = {}
    sources: list[dict[str, str]] = []
    coverage: list[dict[str, object]] = []
    for unit in snapshot.units:
        relevant_task = unit.id.startswith("task:") and ":".join(unit.id.split(":")[:2]) in task_parts
        primary_input = unit.kind == "inputs" and unit.id not in GLOBAL_CONTEXT and not unit.id.startswith("source:")
        # External projects without split tasks need the whole README for a legitimate absence judgment.
        whole_project = not snapshot.task_numbers and unit.kind == "readme"
        checklist = claim.criterion == 26 and unit.kind == "checklist"
        if relevant_task or primary_input or whole_project or checklist or unit.id in cited:
            texts = [unit.text]
            if unit.id in cited and not (relevant_task or primary_input or whole_project or checklist) and len(unit.text) > 24000:
                # Windows are contiguous original bytes of text, never a model summary or a synthetic quote.
                refs: list[Evidence] = [e for e in references if e.unit == unit.id and e.quote in unit.text]
                windows = {(max(0, unit.text.index(e.quote)-500),
                            min(len(unit.text), unit.text.index(e.quote)+len(e.quote)+500)) for e in refs}
                texts = [unit.text[start:end] for start, end in sorted(windows)]
            if texts:
                visible[unit.id] = texts
                sources.extend({"id": unit.id, "kind": unit.kind, "text": text} for text in texts)
                coverage.append({"id": unit.id, "view": "full" if texts == [unit.text] else "exact_windows",
                                 "characters": len(unit.text)})
        else:
            coverage.append({"id": unit.id, "view": "not_supplied", "characters": len(unit.text)})
    payload = json.dumps({"candidates": [claim.model_dump()], "outcomes": snapshot.outcomes,
                          "chains": [m.model_dump() for m in (chains if chains is not None else report.outcomes) if set(m.tasks) & tasks],
                          "task_scope": sorted(tasks), "sources": sources, "source_coverage": coverage}, ensure_ascii=False)
    if len(payload) > limit:
        raise ContextLimit("Полные релевантные требования и свидетельства превышают адресный лимит")
    return ReviewContext(payload, visible)
