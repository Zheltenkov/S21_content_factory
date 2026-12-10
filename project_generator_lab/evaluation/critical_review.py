"""A bounded second judgment before a model claim can become a critical recommendation."""
import time
from pathlib import Path

from pydantic import Field

from ..core.contracts import Contract
from ..core.llm import ModelClient, ModelUnavailable
from .context import ContextLimit, Packed
from .models import BatchAudit, CriticalDecision, Evaluation
from .review_context import build
from .store import save

PROMPT = Path(__file__).with_name("critical_prompt.md")
MAX_REVIEW_CHARS = 120000


class Review(Contract):
    decisions: list[CriticalDecision] = Field(default_factory=list, max_length=8)


async def review(report: Evaluation, audit: BatchAudit, packed: Packed, client: ModelClient) -> None:
    candidates = [v for v in audit.corrected.results if v.criterion <= 40 and v.state == "assessed"
                  and v.mark == -1 and report.profile.criteria[v.criterion - 1].blocker
                  and (not v.cause or v.cause.kind not in {"unknown_input", "environment"})
                  and (v.criterion != 20 or v.checked_answer_error)]
    if not candidates:
        return
    audit.critical_state = "pending"
    limited = False
    # Each claim has its own source scope and durable checkpoint; one large claim cannot consume all reviews.
    for candidate in candidates:
        number = candidate.criterion
        if number in audit.critical_completed:
            continue
        try:
            context = build(report, candidate, MAX_REVIEW_CHARS, audit.corrected.outcomes)
        except ContextLimit:
            limited = True
            audit.notes.append(f"Критерий {number}: критический вывод не проверен — адресный контекст превышает лимит.")
            continue
        audit.critical_visible[str(number)] = context.visible
        report.calls += 1
        save(report)
        started = time.monotonic()
        try:
            result, metrics = await client.generate(Review, PROMPT.read_text(encoding="utf-8"), context.payload)
        except (ModelUnavailable, ValueError) as error:
            report.failed_calls += 1
            report.input_tokens += getattr(error, "input_tokens", 0) or 0
            report.output_tokens += getattr(error, "output_tokens", 0) or 0
            report.elapsed_ms += round((time.monotonic() - started) * 1000)
            audit.critical_state = "failed"
            audit.notes.append(f"Критерий {number}: независимая проверка критичности не завершена; готовые решения сохранены.")
            return
        report.input_tokens += metrics.input_tokens
        report.output_tokens += metrics.output_tokens
        report.elapsed_ms += metrics.elapsed_ms
        if len(result.decisions) != 1 or result.decisions[0].criterion != number:
            report.failed_calls += 1
            audit.critical_state = "failed"
            audit.notes.append(f"Критерий {number}: рецензент не вернул единственное решение по запрошенному критерию.")
            return
        audit.critical.extend(result.decisions)
        audit.critical_completed.append(number)
        save(report)
    audit.critical_state = "limited" if limited else "completed"
