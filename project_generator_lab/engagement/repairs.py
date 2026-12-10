"""HTTP composition for explicit proposals, version-checked application and rechecking."""
import hashlib
from uuid import UUID

from fastapi import APIRouter, HTTPException

from ..content import edits
from ..content import store as content_store
from ..content.models import ContentMessage, now
from ..content.task_contracts import contracts
from ..core.access import current_owner
from ..core.storage import read_owned
from ..evaluation import api as evaluation
from ..evaluation.snapshot import build
from . import api as engagement
from . import repair_guard, store
from .models import EngagementReport
from .repair_engine import jobs, launch, lifespan, propose_patch, recheck, resume_state
from .repair_models import Apply, ClarificationRecord, Propose, Repair, clarification_context
from .repair_store import folder, load, save, view

router = APIRouter(lifespan=lifespan)

def report_for(run_id: str, body: Propose) -> EngagementReport:
    content_store.load(run_id)
    report = read_owned(store.folder(run_id) / f"{body.report_id}.json", EngagementReport, current_owner.get(),
                        "Отчёт E1–E6 не найден", "Не удалось прочитать отчёт E1–E6")
    if report.run_id != run_id or report.id != str(body.report_id):
        raise HTTPException(409, "Идентификаторы отчёта расходятся")
    current = engagement.current_report(run_id)
    if report.state != "complete" or body.snapshot_digest != report.snapshot.digest or not engagement.engine.compatible(report, current):
        raise HTTPException(409, "Замечание относится к прежней или незавершённой проверке. Проверьте текущую версию.")
    return report


@router.get("/api/content/{run_id}/task-contracts")
async def get_contracts(run_id: UUID) -> dict[str, object]:
    return contracts(content_store.load(str(run_id)))


@router.get("/api/content/{run_id}/engagement/repairs")
async def list_repairs(run_id: UUID) -> list[dict[str, object]]:
    key = str(run_id)
    content_store.load(key)
    result = []
    for path in sorted(folder(key).glob("*.json"), key=lambda p: p.stat().st_mtime):
        repair = load(key, path.stem)
        resume_state(repair)
        result.append(view(repair))
    return result


@router.post("/api/content/{run_id}/engagement/repairs", status_code=202)
async def propose(run_id: UUID, body: Propose) -> dict[str, object]:
    key, rid = str(run_id), str(body.request_id)
    async with content_store.lock(key):
        draft = content_store.load(key)
        if (folder(key) / f"{rid}.json").exists():
            existing = load(key, rid)
            if (existing.report_id, existing.criterion, existing.snapshot_digest, existing.target_parts) != (str(body.report_id), body.criterion, body.snapshot_digest, body.target_parts):
                raise HTTPException(409, "Этот идентификатор запроса уже используется для другого замечания")
            if (existing.responds_to != (str(body.responds_to) if body.responds_to else "")
                    or (existing.clarifications[-1].model_dump(include={"answer", "sources"}) if existing.clarifications else None)
                    != (body.clarification.model_dump() if body.clarification else None)):
                raise HTTPException(409, "Этот идентификатор запроса уже используется для другого уточнения")
            resume_state(existing)
            return view(existing)
        if draft.busy or key in jobs:
            raise HTTPException(409, "Дождитесь завершения текущей работы")
        report = report_for(key, body)
        if bool(body.responds_to) != bool(body.clarification):
            raise HTTPException(422, "Для ответа укажите исходную правку, текст уточнения и источник")
        clarifications = []
        if body.responds_to and body.clarification:
            parent = load(key, str(body.responds_to))
            resume_state(parent)
            if (parent.state != "needs_input" or parent.criterion != body.criterion
                    or parent.snapshot_digest != body.snapshot_digest):
                raise HTTPException(409, "Уточнение относится к другому замечанию или прежней версии проекта")
            if len(parent.clarifications) >= 10:
                raise HTTPException(422, "Достигнут предел уточнений; согласуйте обновлённые входы проекта")
            clarifications = [*parent.clarifications, ClarificationRecord(**body.clarification.model_dump(), reply_to=parent.id)]
        finding = next(v for v in report.verdicts if v.criterion == body.criterion)
        if finding.state != "risk" or not finding.suggestion or not finding.evidence:
            raise HTTPException(422, "Для правки нужно конкретное замечание с подтверждённой цитатой")
        repair = Repair(id=rid, run_id=key, owner_id=draft.owner_id, report_id=report.id, criterion=body.criterion,
                        snapshot_digest=report.snapshot.digest, content_digest=draft.digest(), assessment=finding,
                        target_parts=body.target_parts, responds_to=str(body.responds_to) if body.responds_to else "",
                        clarifications=clarifications)
        if len(clarification_context(repair)) > 60000:
            raise HTTPException(422, "Уточнения слишком велики. Сократите выдержки или обновите входные документы.")
        save(repair)
        launch(key, propose_patch(repair, report))
        return view(repair)


@router.get("/api/content/{run_id}/engagement/repairs/{repair_id}")
async def get_repair(run_id: UUID, repair_id: UUID) -> dict[str, object]:
    repair = load(str(run_id), str(repair_id))
    resume_state(repair)
    return view(repair)


@router.post("/api/content/{run_id}/engagement/repairs/{repair_id}/apply", status_code=202)
async def apply_repair(run_id: UUID, repair_id: UUID, body: Apply | None = None) -> dict[str, object]:
    key = str(run_id)
    async with content_store.lock(key):
        repair = load(key, str(repair_id))
        resume_state(repair)
        draft = content_store.load(key)
        if key in jobs:
            if repair.state in {"proposing", "checking"}:
                return view(repair)
            raise HTTPException(409, "Другая правка уже обрабатывается")
        if draft.busy or key in engagement.jobs or key in evaluation.jobs:
            raise HTTPException(409, "Дождитесь завершения генерации или проверки")
        if view(repair)["stale"]:
            raise HTTPException(409, "Предложение или проверка устарели: изменены входы, текст, модель либо правила E1–E6.")
        if repair.after_digest:
            if draft.digest() != repair.after_digest or engagement.current_report(key).snapshot.digest != repair.after_snapshot_digest:
                raise HTTPException(409, "После этой правки проект уже изменён. Нужна новая проверка.")
            if repair.state == "complete":
                return view(repair)
        else:
            if repair.state != "proposed" or engagement.current_report(key).snapshot.digest != repair.snapshot_digest:
                raise HTTPException(409, "Предложение не готово или относится к прежней версии проекта")
            message = ContentMessage(role="assistant", text=f"Правка по замечанию {repair.criterion}",
                                     patches=repair.patches, status="pending")
            edits.apply(draft, message)
            guard = repair.preservation
            if (guard is None or guard.candidate_digest != draft.digest() or guard.version != repair_guard.VERSION
                    or guard.prompt_digest != hashlib.sha256(repair_guard.PROMPT.encode()).hexdigest()
                    or guard.context_digest != hashlib.sha256(clarification_context(repair).encode()).hexdigest()):
                raise HTTPException(409, "Для этого варианта правки нет актуальной проверки сохранения требований")
            if guard.state == "conflict":
                raise HTTPException(422, "Правка противоречит утверждённому контракту: " + guard.reason)
            if guard.state == "unverified" and not (body and body.confirm_unverified_contract):
                raise HTTPException(409, "Проверьте сохранение ОР и ограничений вручную и явно подтвердите сверку")
            if guard.state == "unverified":
                repair.contract_confirmed_at = now()
            if repair.clarifications:
                # Supplemental evidence is traceable, distinct from the unchanged approved handoff and learner package.
                draft.messages.append(ContentMessage(role="methodologist", kind="repair_clarification",
                    text=clarification_context(repair), id="clarification-" + repair.id))
            draft.messages.append(message)
            previous = evaluation.store.latest(key)
            repair.approved_files = previous.snapshot.approved_files if previous else None
            repair.after_digest, repair.state = draft.digest(), "applying"
            repair.after_snapshot_digest = build(draft, evaluation.context(key)).digest
            if repair.after_digest == repair.content_digest:
                raise HTTPException(422, "Предложение не меняет учебный текст")
            # Write intent before content so interruption can be reconciled without applying twice.
            save(repair)
            content_store.save(draft)
            repair.state = "applied"
            save(repair)
        launch(key, recheck(repair))
        return view(repair)

