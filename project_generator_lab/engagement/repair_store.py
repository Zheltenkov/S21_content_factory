"""Atomic, owner-scoped repair checkpoints and read-only presentation."""
import hashlib
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException

from ..content import store as content_store
from ..core.access import current_owner
from ..core.storage import read_owned, write_model
from . import api as engagement
from . import repair_guard, store
from .models import EngagementReport
from .repair_models import Repair


def folder(run_id: str) -> Path:
    return content_store.CONTENT_DIR / "engagement-repairs" / str(UUID(run_id))


def save(repair: Repair) -> None:
    write_model(folder(repair.run_id) / f"{UUID(repair.id)}.json", repair)


def load(run_id: str, repair_id: str) -> Repair:
    content_store.load(run_id)
    repair = read_owned(folder(run_id) / f"{UUID(repair_id)}.json", Repair, current_owner.get(),
                        "Правка не найдена", "Не удалось прочитать сохранённую правку")
    if repair.id != repair_id or repair.run_id != run_id:
        raise HTTPException(409, "Идентификаторы сохранённой правки расходятся")
    return repair


def view(repair: Repair) -> dict[str, object]:
    current = engagement.current_report(repair.run_id)
    expected = repair.after_digest or repair.content_digest
    expected_snapshot = repair.after_snapshot_digest or repair.snapshot_digest
    source = read_owned(store.folder(repair.run_id) / f"{UUID(repair.report_id)}.json", EngagementReport,
                        current_owner.get(), "Исходная проверка не найдена", "Не удалось прочитать исходную проверку")
    # After application the original content differs, but its model/profile/prompt must still be current.
    configuration_matches = engagement.engine.compatible(source, current.model_copy(update={"snapshot": source.snapshot}))
    guard_matches = True
    if repair.state == "proposed" and not repair.after_digest:
        guard = repair.preservation
        guard_matches = bool(guard and guard.version == repair_guard.VERSION
                             and guard.prompt_digest == hashlib.sha256(repair_guard.PROMPT.encode()).hexdigest())
    return {**repair.model_dump(), "stale": (content_store.load(repair.run_id).digest() != expected
            or current.snapshot.digest != expected_snapshot or not configuration_matches or not guard_matches),
            "source_stale": current.snapshot.digest != repair.snapshot_digest,
            "quality_confirmed": False}

