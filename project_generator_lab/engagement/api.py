"""Independent E1–E6 jobs and exports, available alongside the requirements dashboard."""
import asyncio
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse, Response

from ..content import store as content_store
from ..core import usage
from ..core.contracts import Contract
from ..core.llm import model_configuration, reviewer_model
from ..evaluation import api as evaluation
from ..evaluation.snapshot import build
from . import engine, registry, store
from .models import EngagementReport

router = APIRouter()
jobs: dict[str, asyncio.Task[None]] = {}
client_factory = evaluation.default_client


class Start(Contract):
    force: bool = False


def current_report(run_id: str) -> EngagementReport:
    draft = content_store.load(run_id)
    return engine.initial(run_id, draft.owner_id, build(draft, evaluation.context(run_id)),
                          reviewer_model() or model_configuration()[2])


def view(report: EngagementReport) -> dict[str, object]:
    current = current_report(report.run_id)
    return {"exists": True, **report.model_dump(), "summary": engine.summary(report, not engine.compatible(report, current)),
            "model_ready": bool(model_configuration()[0])}


@router.get("/api/content/{run_id}/engagement")
async def get_report(run_id: UUID) -> dict[str, object]:
    key = str(run_id)
    content_store.load(key)
    report, warnings = store.latest(key)
    if report:
        return view(report)
    return {"exists": False, "profile": registry.load().model_dump(), "model_ready": bool(model_configuration()[0]),
            "history_warnings": warnings}


@router.post("/api/content/{run_id}/engagement", status_code=202)
async def start_report(run_id: UUID, body: Start) -> dict[str, object]:
    key = str(run_id)
    async with store.lock(key), content_store.lock(key):
        draft = content_store.load(key)
        previous, warnings = store.latest(key)
        if key in jobs and not jobs[key].done():
            assert previous is not None
            return view(previous)
        if draft.busy:
            raise HTTPException(409, "Дождитесь завершения записи контента, затем проверьте интерес к проекту.")
        if not model_configuration()[0]:
            raise HTTPException(503, "Для проверки E1–E6 требуется настроенная модель.")
        if any(not task.done() for task in jobs.values()):
            raise HTTPException(429, "Уже выполняется проверка E1–E6. Повторите позже.")
        report = current_report(key)
        if previous and engine.compatible(previous, report) and not body.force:
            if previous.state == "complete":
                return view(previous)
            # Resume the saved analysis instead of paying for another identical first pass.
            report = previous
            report.state = "running"
            report.completed_at = None
        report.history_warnings = warnings
        store.save(report)
        task = asyncio.create_task(engine.run(report, client_factory()), context=usage.under(key))
        jobs[key] = task
        task.add_done_callback(lambda finished: jobs.pop(key, None) if jobs.get(key) is finished else None)
        return view(report)


@router.post("/api/content/{run_id}/engagement/stop")
async def stop_report(run_id: UUID) -> dict[str, object]:
    key = str(run_id)
    async with store.lock(key):
        content_store.load(key)
        report, _ = store.latest(key)
        if report is None:
            raise HTTPException(404, "Проверка E1–E6 ещё не запускалась")
        task = jobs.get(key)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            report = store.latest(key)[0] or report
        if report.state == "running":
            report.state = "interrupted"
            report.notes.append("Проверка остановлена до начала работы модели.")
            store.save(report)
        return view(report)


def markdown(report: EngagementReport) -> str:
    stale = not engine.compatible(report, current_report(report.run_id))
    lines = [f"# Интерес к проекту · {report.snapshot.title}", "", "Экспериментальная диагностика E1–E6.",
             "Наблюдения слушателей ещё не собраны. Замечания и правки — гипотезы для обсуждения.",
             f"Версия профиля {report.profile.version}; состояние {report.state}; {'прежняя версия проекта' if stale else 'актуальная версия'}.", ""]
    titles = {c.id: c.title for c in report.profile.criteria}
    for result in report.verdicts:
        lines.extend([f"## {result.criterion}. {titles[result.criterion]}", result.state, result.reason, ""])
        if result.suggestion:
            lines.extend(["Предлагаемая правка или уточнение", result.suggestion, ""])
        for ref in result.evidence:
            lines.extend([ref.unit, *["> " + line for line in ref.quote.splitlines()], ""])
    lines.extend(["Ограничения", *report.snapshot.limitations, *report.notes, *report.history_warnings])
    return "\n".join(lines)


@router.get("/api/content/{run_id}/engagement/export/{kind}")
async def export_report(run_id: UUID, kind: str) -> Response:
    key = str(run_id)
    content_store.load(key)
    report, _ = store.latest(key)
    if report is None or kind not in {"md", "json"}:
        raise HTTPException(404, "Отчёт E1–E6 не найден")
    if kind == "json":
        from fastapi.responses import JSONResponse

        return JSONResponse(view(report), headers={"Content-Disposition": 'attachment; filename="engagement.json"'})
    return PlainTextResponse(markdown(report), headers={"Content-Disposition": 'attachment; filename="engagement.md"'})


async def stop_all() -> None:
    pending = list(jobs.values())
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
