"""Proposal execution and resumable rechecks through the existing validators."""
import asyncio
import json
import logging
from collections.abc import Coroutine
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import HTTPException

from ..content import api as content_api
from ..content import edits
from ..content import store as content_store
from ..content.models import ContentDraft, ContentMessage
from ..content.task_contracts import contracts
from ..core import usage
from ..evaluation import api as evaluation
from ..evaluation import engine as evaluation_engine
from ..evaluation import store as evaluation_store
from ..evaluation.snapshot import build
from . import api as engagement
from . import repair_guard, store
from .models import EngagementReport
from .repair_models import Repair, clarification_context
from .repair_store import save

logger = logging.getLogger(__name__)
jobs: dict[str, asyncio.Task[None]] = {}


def scope_parts(repair: Repair, report: EngagementReport, draft: ContentDraft) -> list[str]:
    """A repository-wide witness never grants permission to rewrite every task."""
    available = {f"task:{t.number}" for t in draft.tasks} | {f"material:{m.path}" for m in draft.materials}
    available.update(p for p in ("summary", "frame", "checklist") if getattr(draft, p) is not None)
    if draft.theory:
        available.update(f"topic:{t.number}" for t in draft.theory.topics)
        if draft.theory.quoted():
            available.add("theory")
    if repair.target_parts:
        requested = set(repair.target_parts)
        # The explicit UI choice includes the actual topic IDs used by Writer.
        if "theory" in requested and draft.theory:
            requested.remove("theory")
            requested.update(p for p in available if p == "theory" or p.startswith("topic:"))
        if not requested <= available:
            return []
        return sorted(requested)
    units = {u.id: u for u in report.snapshot.units}
    parts: set[str] = set()
    for reference in repair.assessment.evidence:
        source = units[reference.unit]
        if source.part in available:
            parts.add(source.part)
        elif source.part == "full":
            quote = " ".join(reference.quote.split())
            matching = {p for p in available if any(quote in " ".join(text.split())
                        for text in repair_guard.fields(draft, p).values())}
            if len(matching) != 1:
                return []
            parts.update(matching)
    return sorted(parts)

def resume_state(repair: Repair) -> None:
    """Reconcile the two atomic files if the process stopped between their writes."""
    if repair.run_id in jobs:
        return
    if repair.state == "applying":
        digest = content_store.load(repair.run_id).digest()
        repair.state = "applied" if digest == repair.after_digest else "proposed" if digest == repair.content_digest else "partial"
        if repair.state == "proposed":
            repair.after_digest = ""
            repair.after_snapshot_digest = ""
        save(repair)
    elif repair.state in {"proposing", "checking"}:
        repair.state = "interrupted"
        repair.notes.append("Работа прервана. Сохранённые стадии доступны; готовый текст повторно не применяется.")
        save(repair)


def launch(run_id: str, work: Coroutine[object, object, None]) -> None:
    task = asyncio.create_task(work, context=usage.under(run_id))
    jobs[run_id] = task
    task.add_done_callback(lambda done: jobs.pop(run_id, None) if jobs.get(run_id) is done else None)


async def propose_patch(repair: Repair, report: EngagementReport) -> None:
    try:
        seen = content_store.load(repair.run_id)
        allowed = scope_parts(repair, report, seen)
        if not allowed:
            repair.state = "needs_input"
            repair.notes.append("Цитата не определяет единственную область правки. Выберите часть проекта и запросите предложение заново.")
            save(repair)
            return
        instruction = json.dumps({"finding": repair.assessment.model_dump(), "task_contracts": contracts(seen),
                                  "methodologist_clarifications": clarification_context(repair),
                                  "allowed_parts": sorted(allowed),
                                  "instruction": "Предложи минимальную правку только по этому замечанию в allowed_parts. "
                                  "Сохрани ОР, аудиторию, инструменты, нагрузку и требования замысла. "
                                  "Уточнения методолога — дополнительные сведения, не разрешение менять ОР или ограничения. "
                                  "Адрес источника без текста не означает, что документ прочитан или среда проверена. "
                                  "Не добавляй сюжет и сложность ради оценки. Не меняй согласованный контракт задания. "
                                  "Если для устранения причины нужны неизвестная ссылка, отсутствующий материал или решение методолога, "
                                  "верни changes=[] и конкретный вопрос в reply. Не вставляй в учебный текст заглушки, "
                                  "обещания будущей выдачи или фразы о том, что место инструкции пока не указано."}, ensure_ascii=False)
        revision, _metrics = await content_api.settings.writer().revise(seen, instruction, "full")
        if not revision.changes:
            repair.state = "needs_input"
            repair.notes.append(revision.reply)
            save(repair)
            return
        if any(c.part not in allowed for c in revision.changes):
            raise ValueError("Модель предложила изменения вне области замечания. Запросите уточнённую правку.")
        patches, notes = edits.build_patches(seen, revision.changes, typed=clarification_context(repair))
        if not patches:
            raise ValueError("Модель не предложила применимую правку. Уточните замечание в чате.")
        # Validate all proposed values together before presenting them to the methodologist.
        preview = seen.model_copy(deep=True)
        edits.apply(preview, ContentMessage(role="assistant", text="Проверка предложения", patches=patches, status="pending"))
        if engagement.current_report(repair.run_id).snapshot.digest != repair.snapshot_digest:
            raise ValueError("Проект изменился во время подготовки предложения")
        repair.preservation = await repair_guard.assess(seen, preview, sorted({p.part for p in patches}), clarification_context(repair))
        async with content_store.lock(repair.run_id):
            if engagement.current_report(repair.run_id).snapshot.digest != repair.snapshot_digest:
                raise ValueError("Во время подготовки правки проект или входы изменились. Нужна новая проверка.")
            repair.patches, repair.notes, repair.state = patches, notes, "proposed"
            save(repair)
    except asyncio.CancelledError:
        repair.state = "interrupted"
        save(repair)
        raise
    except Exception as error:
        logger.exception("Engagement repair proposal failed: %s", repair.id)
        repair.state = "error"
        repair.notes.append(str(error) if isinstance(error, (ValueError, HTTPException)) else "Не удалось подготовить правку. Исходный текст сохранён.")
        save(repair)


async def recheck(repair: Repair) -> None:
    """Use the existing E and 1–56 entry points, preserving their caches, policies and resumability."""
    try:
        if engagement.current_report(repair.run_id).snapshot.digest != repair.after_snapshot_digest:
            raise ValueError("Входы или текст изменены после применения. Нужна проверка новой версии проекта.")
        repair.state = "checking"
        repair.core_state = ""
        save(repair)
        result = await engagement.start_report(UUID(repair.run_id), engagement.Start())
        repair.checked_report_id = str(result["id"])
        save(repair)
        task = engagement.jobs.get(repair.run_id)
        if task:
            await task
        checked, _ = store.latest(repair.run_id)
        if checked is None or checked.id != repair.checked_report_id:
            raise ValueError("Повторная диагностика не найдена")
        repair.checked_assessment = next(v for v in checked.verdicts if v.criterion == repair.criterion)
        # Keep the approved file contract from the requirements report when rechecking 1–56.
        result = await evaluation.start_evaluation(UUID(repair.run_id), evaluation.Start(
            approved_files=repair.approved_files))
        repair.core_report_id = str(result["id"])
        save(repair)
        task = evaluation.jobs.get(repair.run_id)
        if task:
            await task
        core = evaluation_store.latest(repair.run_id)
        if core is None or core.id != repair.core_report_id:
            raise ValueError("Повторная проверка 1–56 не найдена")
        live = content_store.load(repair.run_id)
        model = evaluation.reviewer_model() or evaluation.model_configuration()[2]
        expected_core = evaluation_engine.initial(live, build(live, evaluation.context(repair.run_id), repair.approved_files), model, True)
        if (not core.use_model or core.snapshot.digest != expected_core.snapshot.digest
                or not evaluation_engine.compatible(core, expected_core)):
            raise ValueError("Проверка 1–56 относится к другому снимку, модели, профилю или режиму. Продолжите актуальную проверку.")
        current = engagement.current_report(repair.run_id)
        if (current.snapshot.digest != repair.after_snapshot_digest or not engagement.engine.compatible(checked, current)
                or content_store.load(repair.run_id).digest() != repair.after_digest):
            raise ValueError("Проект изменился во время повторной проверки. Результат относится к прежней версии.")
        repair.core_state = core.state
        repair.state = "complete" if checked.state == core.state == "complete" else "partial"
        save(repair)
    except asyncio.CancelledError:
        repair.state = "interrupted"
        save(repair)
        raise
    except Exception as error:
        logger.exception("Engagement recheck failed: %s", repair.id)
        repair.state = "partial"
        repair.notes.append(str(error) if isinstance(error, ValueError) else "Повторная проверка не завершена. Правка сохранена; можно продолжить проверку.")
        save(repair)


@asynccontextmanager
async def lifespan(_app):
    yield
    tasks = list(jobs.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

