"""Conservative identity of a named source object, separate from the model's display label.

Literal binding verifies provenance, not semantic equivalence. A model must select a narrow
named object from primary requirements; this module refuses ambiguous or overly broad spans.
"""
import hashlib
import json
import re

from .models import Cause, Evidence, Snapshot, Unit

TASK_PART = re.compile(r"task:([1-9]\d*)\Z")
REPOSITORY_OBJECT = re.compile(r"(?:[\w.-]+/)*[\w.-]+\.[A-Za-z0-9]+\Z")
NAMED_PATH = re.compile(r"(?<![\w/])(?:[\w.-]+/)*[\w.-]+\.[A-Za-z0-9]+(?![\w/])")


def task_scope(anchor: Evidence, snapshot: Snapshot) -> str:
    """A README copy aliases a task only when that exact quote resolves to one task."""
    source = next((u for u in snapshot.units if u.id == anchor.unit), None)
    if source is None or anchor.quote not in source.text:
        return ""
    direct = ":".join(source.id.split(":")[:2]) if source.id.startswith("task:") else source.part
    if TASK_PART.fullmatch(direct) and int(direct.split(":")[1]) in snapshot.task_numbers:
        return direct
    matches = {":".join(u.id.split(":")[:2]) for u in snapshot.units
               if u.id.startswith("task:") and anchor.quote in u.text}
    return next(iter(matches)) if len(matches) == 1 else ""


def named_span(reference: Evidence, source: Unit) -> bool:
    """Reject structurally broad lists, several named resources and bare tools without guessing synonyms."""
    quote = reference.quote
    if source.text.count(quote) != 1 or quote != quote.strip() or any(c in quote for c in "\r\n;\x00"):
        return False
    if quote.endswith((".", "!", "?")) or quote == source.text.strip() and source.kind != "requirement_object":
        return False
    if len(set(NAMED_PATH.findall(quote))) > 1 or len(set(re.findall(r"`([^`]+)`", quote))) > 1:
        return False
    # A one-token tool/product is not an atomic missing guide, schema or example. Named files are explicit objects.
    if len(quote.split()) < 2 and not REPOSITORY_OBJECT.fullmatch(quote):
        return False
    # A name can contain a dot (file/edition); several complete sentences are a requirement paragraph, not a name.
    return not re.search(r"[.!?]\s", quote)


def owner_scope(reference: Evidence, source: Unit, snapshot: Snapshot) -> str:
    """Use declared task ownership or the actual approved task field that contains the named span."""
    if TASK_PART.fullmatch(source.part) and int(source.part.split(":")[1]) in snapshot.task_numbers:
        return source.part
    try:
        data = json.loads(source.text)
    except (ValueError, TypeError, RecursionError):
        return ""
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        return ""
    owners: set[str] = set()
    for task in data["tasks"]:
        if not isinstance(task, dict):
            continue
        number = task.get("number")
        if not isinstance(number, int) or isinstance(number, bool) or number not in snapshot.task_numbers:
            continue
        for field in ("support", "deliverable", "peer_check", "action", "constraints", "prerequisites"):
            text = task.get(field)
            if isinstance(text, str) and reference.quote in text:
                owners.add(f"task:{number}")
    return next(iter(owners)) if len(owners) == 1 else ""


def object_key(cause: Cause, snapshot: Snapshot) -> str:
    """One named primary object, one task and one mechanism; invalid new references never fall back silently."""
    reference = cause.object_ref
    if reference is None:
        return ""
    source = next((u for u in snapshot.units if u.id == reference.unit), None)
    if source is None or source.kind not in {"inputs", "requirement_object"} or not named_span(reference, source):
        return ""
    scope = task_scope(cause.anchor, snapshot)
    if not scope or owner_scope(reference, source, snapshot) != scope:
        return ""
    # Coarse kind + file name cannot distinguish two independent problems inside that file.
    # Keep the actual condition, but alias its README/task copies through the proven task scope.
    signature = "\0".join((cause.kind, scope, reference.unit, reference.quote, cause.anchor.quote))
    return "cause:" + hashlib.sha256(signature.encode()).hexdigest()[:20]
