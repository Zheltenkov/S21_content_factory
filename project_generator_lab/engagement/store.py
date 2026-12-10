"""Owner-scoped E checkpoints beside content; interrupted work can be resumed."""
import logging
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException

from ..content import store as content_store
from ..core.access import current_owner
from ..core.storage import Locks, read_owned, write_model
from .models import EngagementReport

lock = Locks()
logger = logging.getLogger(__name__)


def folder(run_id: str) -> Path:
    return content_store.CONTENT_DIR / "engagement" / str(UUID(run_id))


def save(report: EngagementReport) -> None:
    write_model(folder(report.run_id) / f"{UUID(report.id)}.json", report)


def latest(run_id: str) -> tuple[EngagementReport | None, list[str]]:
    reports: list[EngagementReport] = []
    warnings: list[str] = []
    for path in folder(run_id).glob("*.json"):
        try:
            report = read_owned(path, EngagementReport, current_owner.get(), "Отчёт E1–E6 не найден", "Повреждён отчёт E1–E6")
            if report.run_id != run_id or report.id != path.stem:
                raise ValueError("Mismatched engagement checkpoint")
            reports.append(report)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            warnings.append(f"Не удалось прочитать отчёт {path.name}; исходный файл сохранён.")
        except (OSError, ValueError):
            warnings.append(f"Не удалось прочитать отчёт {path.name}; исходный файл сохранён.")
    newest = max(reports, key=lambda value: value.created_at) if reports else None
    if newest:
        newest.history_warnings = warnings
    return newest, warnings


def recover() -> None:
    for path in (content_store.CONTENT_DIR / "engagement").glob("*/*.json"):
        try:
            report = EngagementReport.model_validate_json(path.read_text(encoding="utf-8"))
            if report.id != path.stem or report.run_id != path.parent.name:
                raise ValueError("Mismatched engagement checkpoint")
        except (OSError, ValueError):
            logger.warning("Unreadable engagement checkpoint: %s", path.name)
            continue
        if report.state == "running":
            report.state = "interrupted"
            report.notes.append("Проверка E1–E6 прервана перезапуском сервера. Готовый первый проход сохранён.")
            save(report)
