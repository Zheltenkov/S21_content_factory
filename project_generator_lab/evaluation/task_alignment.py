"""A second, evidence-bound comparison before a negative criterion 26 is accepted."""
import time
from pathlib import Path

from ..core.llm import ModelClient, ModelUnavailable
from .context import ContextLimit
from .models import BatchAudit, Evaluation, TaskComparison
from .review_context import build
from .store import save

PROMPT = Path(__file__).with_name("alignment_prompt.md")
MAX_REVIEW_CHARS = 120000
# A separate schema name in traces distinguishes this role from the first judge.
class Comparison(TaskComparison):
    pass


async def review(report: Evaluation, audit: BatchAudit, client: ModelClient) -> None:
    candidates = [v for v in audit.corrected.results if v.criterion == 26 and v.state == "assessed" and v.mark in {-1, 0}]
    if len(candidates) != 1:
        audit.alignment_state = "not_requested"
        return
    try:
        context = build(report, candidates[0], MAX_REVIEW_CHARS)
    except ContextLimit:
        audit.alignment_state = "limited"
        audit.notes.append("Сверка задания и чек-листа не выполнена: адресный контекст превышает лимит.")
        return
    audit.alignment_state, audit.alignment_visible = "pending", context.visible
    report.calls += 1
    save(report)
    started = time.monotonic()
    try:
        result, metrics = await client.generate(Comparison, PROMPT.read_text(encoding="utf-8"), context.payload)
        report.input_tokens += metrics.input_tokens
        report.output_tokens += metrics.output_tokens
        report.elapsed_ms += metrics.elapsed_ms
    except (ModelUnavailable, ValueError) as error:
        report.failed_calls += 1
        report.input_tokens += getattr(error, "input_tokens", 0) or 0
        report.output_tokens += getattr(error, "output_tokens", 0) or 0
        report.elapsed_ms += round((time.monotonic()-started)*1000)
        audit.alignment_state = "failed"
        audit.notes.append("Сверка задания и чек-листа не завершена; отрицательное замечание не подтверждено.")
        return
    audit.alignment, audit.alignment_state = result, "completed"
