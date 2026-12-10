"""Exact rebinding first; at most one source-bounded model request for unresolved citations."""
import json
import time
from pathlib import Path

from pydantic import Field

from ..core.contracts import Contract
from ..core.llm import ModelClient, ModelUnavailable
from .context import Packed
from .models import BatchAudit, CitationChange, Evaluation, EvaluationBatch, Evidence, Snapshot
from .store import save

PROMPT = Path(__file__).with_name("citation_prompt.md")
MAX_REPAIR_CHARS = 80000


class Replacement(Contract):
    location: str
    evidence: Evidence
    explanation: str = Field(min_length=12, max_length=1500)


class Corrections(Contract):
    replacements: list[Replacement] = Field(default_factory=list, max_length=80)


def references(batch: EvaluationBatch, snapshot: Snapshot) -> list[tuple[str, Evidence, set[str] | None]]:
    """A result can only be witnessed by actual task output, never by an intended handoff."""
    result: list[tuple[str, Evidence, set[str] | None]] = []
    for v in batch.results:
        result.extend((f"criterion:{v.criterion}:{i}", e, None) for i, e in enumerate(v.evidence))
    for m in batch.outcomes:
        tasks = set(m.tasks) & set(snapshot.task_numbers) - set(snapshot.optional_tasks)
        for field, allowed_fields in (("action", {"steps"}), ("result", {"expected", "result"}), ("peer", {"peer_checks", "check"})):
            allowed = {f"task:{n}:{f}" for n in tasks for f in allowed_fields}
            result.extend((f"outcome:{m.outcome}:{field}:{i}", e, allowed) for i, e in enumerate(getattr(m, field)))
    return result


def valid(e: Evidence, snapshot: Snapshot, visible: dict[str, list[str]], allowed: set[str] | None) -> bool:
    return ((allowed is None or e.unit in allowed)
            and any(u.id == e.unit and e.quote in u.text for u in snapshot.units)
            and any(e.quote in text for text in visible.get(e.unit, [])))


def replace(batch: EvaluationBatch, location: str, value: Evidence) -> None:
    bits = location.split(":")
    if bits[0] == "criterion":
        next(v for v in batch.results if v.criterion == int(bits[1])).evidence[int(bits[2])] = value
    else:
        item = next(m for m in batch.outcomes if m.outcome == int(bits[1]))
        getattr(item, bits[2])[int(bits[3])] = value


def issue_context(batch: EvaluationBatch, location: str, report: Evaluation) -> dict[str, object]:
    """The locator needs the claim's meaning, not just a broken string and field name."""
    bits = location.split(":")
    snapshot = report.snapshot
    if bits[0] == "outcome":
        number = int(bits[1])
        mapping = next(m for m in batch.outcomes if m.outcome == number)
        return {"outcome": number, "wording": snapshot.outcomes[number - 1] if 1 <= number <= len(snapshot.outcomes) else "",
                "link_role": bits[2], "claim": mapping.reason, "tasks": mapping.tasks,
                "chain": mapping.model_dump()}
    number = int(bits[1])
    verdict = next(v for v in batch.results if v.criterion == number)
    return {"criterion": number, "rubric": next(c.model_dump() for c in report.profile.criteria if c.number == number),
            "claim": verdict.reason}


async def repair(report: Evaluation, audit: BatchAudit, packed: Packed, client: ModelClient) -> None:
    pending = []
    for location, e, allowed in references(audit.corrected, report.snapshot):
        if valid(e, report.snapshot, packed.visible, allowed):
            continue
        candidates = [u.id for u in report.snapshot.units
                      if valid(Evidence(unit=u.id, quote=e.quote), report.snapshot, packed.visible, allowed)]
        if len(candidates) == 1:
            after = Evidence(unit=candidates[0], quote=e.quote)
            replace(audit.corrected, location, after)
            audit.citation_changes.append(CitationChange(location=location, before=e, after=after, method="exact_unique"))
        else:
            pending.append((location, e, allowed))
    if not pending:
        return
    # Only already-visible source text is eligible, including fragments obtained by the normal reader.
    units = {u.id: u for u in report.snapshot.units}
    issues: list[dict[str, object]] = []
    source_ids: set[str] = set()
    included = []
    payload = ""
    # Keep local chain repairs possible even when another issue would require a huge global source.
    for loc, e, allowed in sorted(pending, key=lambda item: (item[2] is None, item[0])):
        context = issue_context(audit.corrected, loc, report)
        if allowed is not None and (not allowed or not context.get("wording")):
            audit.notes.append(f"Привязка {loc}: нет однозначного ОР или допустимого обязательного задания.")
            continue
        if allowed is not None:
            task_ids = {uid.split(":")[1] for uid in allowed if uid.startswith("task:")}
            relevant = set(allowed) | {uid for uid in packed.visible if uid.startswith("task:") and uid.split(":")[1] in task_ids}
        else:
            number = int(loc.split(":")[1])
            relevant = {ref.unit for v in audit.corrected.results if v.criterion == number for ref in v.evidence}
            relevant.update(uid for uid, u in units.items() if u.part and u.part == getattr(units.get(e.unit), "part", ""))
        ids = source_ids | relevant
        issue: dict[str, object] = {"location": loc, "before": e.model_dump(), "allowed_units": sorted(allowed) if allowed is not None else None,
                                    "context": context, "unavailable_units": sorted(relevant - set(packed.visible))}
        candidate = json.dumps({"issues": [*issues, issue], "sources": [
            {"id": uid, "title": units[uid].title, "text": packed.visible[uid]}
            for uid in sorted(ids) if uid in packed.visible and uid in units]}, ensure_ascii=False)
        if len(candidate) > MAX_REPAIR_CHARS:
            audit.notes.append(f"Привязка {loc} превышает лимит контекста; источник не обрезался, ссылка не принята.")
            continue
        issues.append(issue)
        source_ids, payload = ids, candidate
        included.append((loc, e, allowed))
    if not issues:
        return
    report.calls += 1
    save(report)
    started = time.monotonic()
    try:
        result, metrics = await client.generate(Corrections, PROMPT.read_text(encoding="utf-8"), payload)
        report.input_tokens += metrics.input_tokens
        report.output_tokens += metrics.output_tokens
        report.elapsed_ms += metrics.elapsed_ms
    except (ModelUnavailable, ValueError) as error:
        report.failed_calls += 1
        report.input_tokens += getattr(error, "input_tokens", 0) or 0
        report.output_tokens += getattr(error, "output_tokens", 0) or 0
        report.elapsed_ms += round((time.monotonic() - started) * 1000)
        audit.notes.append("Адресное исправление цитат не завершено; исходные ссылки оставлены неподтверждёнными.")
        return
    for location, before, allowed in included:
        matches = [r for r in result.replacements if r.location == location]
        if len(matches) == 1 and valid(matches[0].evidence, report.snapshot, packed.visible, allowed):
            after = matches[0].evidence
            replace(audit.corrected, location, after)
            audit.citation_changes.append(CitationChange(location=location, before=before, after=after, method="model",
                                                        explanation=matches[0].explanation))
