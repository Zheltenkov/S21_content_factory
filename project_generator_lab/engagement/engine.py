"""Bounded analysis and independent critique over an immutable source snapshot."""
import asyncio
import logging
import time
from pathlib import Path

from ..content.models import now
from ..core.llm import ModelClient, ModelUnavailable
from ..evaluation.context import ContextLimit, Packed, pack, retrieve
from ..evaluation.engine import evidence_errors
from ..evaluation.inputs import contract
from ..evaluation.models import Snapshot
from ..evaluation.snapshot import hashed
from . import registry, store
from .models import Assessment, Batch, EngagementReport, Fragment

VERSION = "1.1"
PROMPT = Path(__file__).with_name("prompt.md")
MAX_CONTEXT = 350_000
logger = logging.getLogger(__name__)


def initial(run_id: str, owner: str, snapshot: Snapshot, model: str) -> EngagementReport:
    profile = registry.load()
    prompt = PROMPT.read_text(encoding="utf-8")
    return EngagementReport(run_id=run_id, owner_id=owner, profile=profile, profile_digest=registry.digest(profile),
                            snapshot=snapshot, model=model, engine_version=VERSION,
                            prompt_digest=hashed(prompt), prompt_snapshot=prompt,
                            verdicts=[Assessment(criterion=c.id) for c in profile.criteria])


def compatible(old: EngagementReport, new: EngagementReport) -> bool:
    return all(getattr(old, field) == getattr(new, field) for field in
               ("owner_id", "run_id", "model", "engine_version", "profile_digest", "prompt_digest")) and old.snapshot.digest == new.snapshot.digest


def checked(batch: Batch, report: EngagementReport, packed: Packed) -> list[Assessment]:
    """Require one result per criterion, literal visible evidence and actual generated content."""
    values: list[Assessment] = []
    inputs = contract(report.snapshot)
    for criterion in report.profile.criteria:
        matches = [v for v in batch.results if v.criterion == criterion.id]
        if len(matches) != 1:
            values.append(Assessment(criterion=criterion.id, state="error", reason="Критерий пропущен или повторён в ответе модели."))
            continue
        value = matches[0].model_copy(deep=True)
        # Audience-dependent judgments cannot be made from an invented learner profile.
        if criterion.id in {"E1", "E4"} and (inputs is None or not inputs.audience.available):
            value = Assessment(criterion=criterion.id, state="no_data", reason="Аудитория проекта не подтверждена входными данными.",
                               suggestion="Уточните аудиторию и её входную подготовку в параметрах проекта.")
        elif criterion.id == "E4" and (inputs is None or not inputs.prerequisites.available):
            value = Assessment(criterion=criterion.id, state="no_data", reason="Входная подготовка аудитории не подтверждена.",
                               suggestion="Уточните уровень и стартовые навыки. Отсутствие этих данных само по себе не является дефектом задания.")
        elif value.state in {"pending", "error"} or not value.reason:
            value = Assessment(criterion=criterion.id, state="error", reason="Модель не вернула содержательный вывод по критерию.")
        elif value.state in {"supported", "risk", "not_applicable"}:
            bad = evidence_errors(value.evidence, report.snapshot, packed.visible)
            actual = any(e.unit.startswith(("file:", "task:")) for e in value.evidence)
            if not value.evidence or bad or value.state in {"supported", "risk"} and not actual:
                value = Assessment(criterion=criterion.id, state="unverified",
                                   reason="Основание вывода не подтверждено показанным текстом готового проекта.",
                                   suggestion="Проверьте исходный фрагмент и уточните основание замечания.")
            elif value.state == "risk" and not value.suggestion:
                value.state = "unverified"
                value.reason += " Модель не предложила конкретную правку."
        # Even unknown results must never display fabricated references as if they were read.
        if evidence_errors(value.evidence, report.snapshot, packed.visible):
            value.evidence = []
        values.append(value)
    return values


async def generate(report: EngagementReport, client: ModelClient, packed: Packed) -> Batch:
    """At most two invocations per phase, including one optional exact-source expansion."""
    criteria = [c.model_dump() for c in report.profile.criteria]
    for attempt in range(2):
        payload = packed.text(criteria, MAX_CONTEXT)
        started = time.monotonic()
        report.calls += 1
        store.save(report)
        try:
            batch, metrics = await client.generate(Batch, report.prompt_snapshot, payload)
        except (ModelUnavailable, ValueError) as error:
            report.failed_calls += 1
            report.elapsed_ms += round((time.monotonic() - started) * 1000)
            report.input_tokens += getattr(error, "input_tokens", 0) or 0
            report.output_tokens += getattr(error, "output_tokens", 0) or 0
            raise
        report.input_tokens += metrics.input_tokens
        report.output_tokens += metrics.output_tokens
        report.elapsed_ms += metrics.elapsed_ms
        if not batch.requests:
            store.save(report)
            return batch
        if attempt == 1:
            raise ContextLimit("Модель запросила дополнительные источники после допустимого раунда чтения.")
        for request in batch.requests:
            fragment = retrieve(request, report.snapshot)
            packed.fragments.append(fragment)
            if isinstance(fragment.get("text"), str) and fragment["text"]:
                text = str(fragment["text"])
                packed.visible.setdefault(request.unit, []).append(text)
                saved = Fragment(unit=request.unit, text=text)
                if saved not in report.fragments:
                    # Resume cannot grow the checkpoint indefinitely through repeated requests.
                    if len(report.fragments) >= 16:
                        raise ContextLimit("Достигнут лимит сохранённых фрагментов E1–E6.")
                    report.fragments.append(saved)
        store.save(report)
    raise AssertionError("Unreachable engagement phase")


async def run(report: EngagementReport, client: ModelClient) -> None:
    try:
        packed = pack(report.snapshot, [], [], MAX_CONTEXT)
        for fragment in report.fragments:
            packed.visible.setdefault(fragment.unit, []).append(fragment.text)
            packed.fragments.append(fragment.model_dump())
        if packed.payload.get("source_coverage"):
            note = "Некоторые крупные источники доступны профилями и фрагментами. Выводы ограничены показанным содержимым."
            if note not in report.notes:
                report.notes.append(note)
        if report.phase == "analysis":
            packed.payload["phase"] = "analysis"
            report.proposals = checked(await generate(report, client, packed), report, packed)
            report.phase = "critique"
            store.save(report)
        packed.payload["phase"] = "critique"
        packed.payload["proposals"] = [p.model_dump() for p in report.proposals]
        final = checked(await generate(report, client, packed), report, packed)
        # A critic may correct the first pass, but every final witness is checked independently above.
        report.verdicts = final
        report.phase = "done"
        report.state = "partial" if any(v.state == "error" for v in final) else "complete"
        report.completed_at = now()
    except asyncio.CancelledError:
        report.state = "interrupted"
        report.notes.append("Проверка остановлена. Первый проход и прочитанные фрагменты сохранены.")
        raise
    except (ModelUnavailable, ContextLimit, ValueError) as error:
        report.state = "partial"
        report.notes.append(f"Проверка E1–E6 не завершена: {error}")
    except Exception:
        logger.exception("Engagement failed run=%s report=%s phase=%s", report.run_id, report.id, report.phase)
        report.state = "partial"
        report.notes.append("Не удалось завершить проверку. Сохранённый результат можно повторно открыть.")
    finally:
        store.save(report)


def summary(report: EngagementReport, stale: bool) -> dict[str, object]:
    return {"stale": stale, "experimental": True, "blocks_workflow": False,
            "observed_interest": "not_measured", "progress": sum(v.state != "pending" for v in report.verdicts),
            "total": 6}
