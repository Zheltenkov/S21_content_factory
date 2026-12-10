"""Bounded, checkpointed preservation of the approved task contract during generation."""
import hashlib
import json
import time
from typing import Literal

from ..core.llm import CallMetrics, ModelUnavailable
from . import store
from .models import (
    ContentDraft,
    ContractDecision,
    CorpusTaskDraft,
    GroundedCriticFinding,
    TaskGuardAudit,
    TaskGuardUsage,
)
from .task_contracts import critic_requirements as critic_requirements
from .task_contracts import requirements as requirements
from .task_contracts import task_contract
from .writer import Writer, dumps, parts, task_payload

MAX_CONTEXT_CHARS = 80000
REPAIR_FIELDS = {"steps", "expected", "result", "peer_checks", "check"}
FIELDS = {"goal", "context", "steps", "expected", "constraints", "result", "peer_checks", "check"}


def hashed(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def task_fields(task: CorpusTaskDraft) -> dict[str, str]:
    data = task.model_dump(include=FIELDS)
    return {key: "\n".join(value) if isinstance(value, list) else str(value) for key, value in data.items()}


def grounded_finding(draft: ContentDraft, finding: GroundedCriticFinding) -> bool:
    """Preserve concrete internal contradictions as well as contract findings; opinions remain visible advice."""
    records: dict[str, dict[str, str]] = {}
    for part in parts(draft, rationale=True):
        fields = part.get("fields")
        if isinstance(fields, dict):
            records[str(part["id"])] = {str(k): "\n".join(v) if isinstance(v, list) and all(isinstance(x, str) for x in v)
                                       else str(v) for k, v in fields.items() if k != "rationale"}
    text = records.get(finding.part, {}).get(finding.task_field, "")
    if not finding.task_quote or finding.task_quote not in text:
        return False
    if finding.basis == "internal":
        other = records.get(finding.other_part, {}).get(finding.other_field, "")
        return bool(finding.other_quote and finding.other_quote in other and
                    (finding.part, finding.task_field, finding.task_quote) !=
                    (finding.other_part, finding.other_field, finding.other_quote))
    if finding.basis == "contract" and finding.part.startswith("task:"):
        bits = finding.part.split(":")
        if len(bits) == 2 and bits[1].isdigit() and int(bits[1]) in {t.number for t in draft.handoff.tasks}:
            agreed = critic_requirements(draft, int(bits[1]))
            return bool(finding.source_quote and finding.source_quote == agreed.get(finding.requirement_id))
    return False


def validated(decision: ContractDecision, agreed: dict[str, str], task: CorpusTaskDraft
              ) -> tuple[Literal["aligned", "conflict", "unverified"], list[str]]:
    """Literal provenance is necessary; the model still bears responsibility for semantic interpretation."""
    errors = []
    agreed = {key: value for key, value in agreed.items() if value}
    actual = task_fields(task)
    seen: set[str] = set()
    for check in decision.checks:
        if check.requirement_id in seen:
            errors.append("Повторяется проверка требования: " + check.requirement_id)
        seen.add(check.requirement_id)
        if check.requirement_id not in agreed or check.source_quote != agreed[check.requirement_id]:
            errors.append("Не предъявлено полное исходное условие: " + check.requirement_id)
        text = actual.get(check.task_field, "")
        if check.task_field not in actual or (check.task_quote not in text if check.task_quote else bool(text)) or (
                check.state == "preserved" and not check.task_quote):
            errors.append("Свидетельство отсутствует в фактическом поле задания: " + check.task_field)
    if errors:
        return "unverified", errors
    if decision.state == "aligned":
        if not agreed or seen != set(agreed) or any(c.state != "preserved" for c in decision.checks):
            return "unverified", ["Не все исходные требования подтверждены по фактическому заданию."]
        return "aligned", []
    if decision.state == "conflict" and any(c.state == "conflict" for c in decision.checks):
        return "conflict", []
    return "unverified", []


def context_digest(draft: ContentDraft, number: int) -> str:
    # Fingerprint exactly what the writer saw, including an approved exemplar and shared material plans.
    return hashed({"payload": task_payload(draft, number), "prompts": draft.prompt_snapshots,
                   "style": draft.style.model_dump() if draft.style else None,
                   "generation": draft.handoff.generation.model_dump(), "requirements": requirements(draft, number),
                   "contract_check_policy": "2", "materials": material_status(draft)})


def material_status(draft: ContentDraft) -> list[dict[str, object]]:
    """A planned filename is not evidence that a supporting file has already been generated."""
    return [{"path": m.path, "status": m.status, "content_available": bool(m.content)} for m in draft.materials]


def base_digest(draft: ContentDraft, number: int) -> str:
    task = draft.task(number)
    return hashed(task.model_dump() if task else None)


def prompt_digest(draft: ContentDraft) -> str:
    return hashed([draft.prompt_snapshots["task_check"], draft.prompt_snapshots["task_repair"]])


async def checkpoint(draft_id: str, audit: TaskGuardAudit) -> None:
    async with store.lock(draft_id):
        current = store.load(draft_id)
        changed = context_digest(current, audit.number) != audit.context_digest or base_digest(current, audit.number) != audit.base_task_digest
        if changed:
            audit.state, audit.phase = "stale", "done"
            audit.notes.append("Входы или задание изменились во время работы; кандидат не применён.")
        existing = next((i for i, item in enumerate(current.task_guard_audits) if item.id == audit.id), None)
        if existing is None:
            current.task_guard_audits.append(audit)
        else:
            current.task_guard_audits[existing] = audit
        store.save(current)
        if changed:
            raise ModelUnavailable("Условия задания изменились во время подготовки. Сохранённый кандидат не применён.")


def record(audit: TaskGuardAudit, stage: str, metrics: CallMetrics) -> None:
    audit.usage.append(TaskGuardUsage(stage=stage, model=metrics.model, input_tokens=metrics.input_tokens,
        output_tokens=metrics.output_tokens, elapsed_ms=metrics.elapsed_ms, schema_repairs=metrics.schema_repairs))


async def prepare(draft_id: str, number: int, writer: Writer) -> tuple[CorpusTaskDraft, CallMetrics, str]:
    """At most one repair. A provider failure resumes its stage instead of regenerating the first task."""
    seen = store.load(draft_id)
    context, base, prompts = context_digest(seen, number), base_digest(seen, number), prompt_digest(seen)
    audit = next((a for a in reversed(seen.task_guard_audits)
                  if a.number == number and a.context_digest == context and a.base_task_digest == base
                  and a.prompt_digest == prompts and not a.installed and a.state != "stale"), None)
    if audit is None:
        if len(seen.task_guard_audits) >= 256:
            raise ModelUnavailable("Достигнут предел истории проверок задания; новые вызовы не отправлены.")
        written, metrics = await writer.task(seen, number)
        audit = TaskGuardAudit(number=number, context_digest=context, base_task_digest=base, prompt_digest=prompts,
                              initial=CorpusTaskDraft.model_validate(written.model_dump()))
        record(audit, "write", metrics)
        await checkpoint(draft_id, audit)
    agreed = requirements(seen, number)
    while audit.phase != "done":
        phase = audit.phase
        candidate = audit.proposed if phase == "postcheck" else audit.initial
        assert candidate is not None
        payload: dict[str, object] = {"requirements": agreed, "task": task_fields(candidate),
                   "contract": task_contract(seen, number).model_dump(),
                   "materials": material_status(seen),
                   "phase": phase,
                   # The repair needs prior findings; the postcheck independently checks the full contract.
                   "prior_check": audit.first.model_dump() if phase == "repair" and audit.first else None}
        if phase == "repair":
            payload["task"] = audit.initial.model_dump()
            payload["allowed_fields"] = sorted(REPAIR_FIELDS)
        text = dumps(payload)
        if len(text) > MAX_CONTEXT_CHARS or len(agreed) > 100 or any(len(v) > 12000 for v in agreed.values()):
            audit.state, audit.phase = "unverified", "done"
            audit.notes.append("Проверка контракта не выполнена: полный контекст превышает лимит, текст не обрезан.")
            await checkpoint(draft_id, audit)
            break
        started = time.monotonic()
        try:
            if phase == "repair":
                proposed, metrics = await writer.compose(seen, CorpusTaskDraft, "task_repair", payload)
                record(audit, phase, metrics)
                audit.proposed = proposed
                changed = {key for key, value in audit.initial.model_dump().items() if proposed.model_dump()[key] != value}
                if not changed:
                    audit.state, audit.phase = "conflict", "done"
                    audit.notes.append("Правка не изменила задание; исходное расхождение не считается устранённым.")
                elif changed - REPAIR_FIELDS:
                    audit.state, audit.phase = "unverified", "done"
                    audit.notes.append("Правка вышла за адресные поля и не применена: " + ", ".join(sorted(changed-REPAIR_FIELDS)))
                else:
                    audit.phase = "postcheck"
            else:
                decision, metrics = await writer.reviewer.generate(ContractDecision, seen.prompt_snapshots["task_check"], text)
                record(audit, phase, metrics)
                state, errors = validated(decision, agreed, candidate)
                audit.notes.extend(errors)
                if any(s.cropped or not s.text.strip() for s in seen.handoff.sources if s.role in {"requirement", "customer"}):
                    if state == "aligned":
                        state = "unverified"
                        audit.notes.append("Обязательные источники переданы неполностью; сохранение требований не подтверждено.")
                if phase == "check":
                    audit.first = decision
                    audit.state = state
                    audit.phase = "repair" if state == "conflict" else "done"
                else:
                    audit.second, audit.state, audit.phase = decision, state, "done"
                    audit.applied = state == "aligned"
        except (ModelUnavailable, ValueError) as error:
            audit.notes.append("Не завершена стадия " + phase + "; первый кандидат и готовые проверки сохранены.")
            client = writer.client if phase == "repair" else writer.reviewer
            audit.usage.append(TaskGuardUsage(stage=phase+":failed", model=getattr(client, "model", "") or "unknown",
                input_tokens=getattr(error, "input_tokens", 0) or 0, output_tokens=getattr(error, "output_tokens", 0) or 0,
                elapsed_ms=round((time.monotonic()-started)*1000)))
            await checkpoint(draft_id, audit)
            raise ModelUnavailable("Проверка сохранения контракта не завершена; повтор продолжит сохранённую стадию.") from error
        await checkpoint(draft_id, audit)
    selected = audit.proposed if audit.applied else audit.initial
    assert selected is not None
    metrics = CallMetrics(audit.usage[0].model, sum(u.elapsed_ms for u in audit.usage),
                          sum(u.input_tokens for u in audit.usage), sum(u.output_tokens for u in audit.usage),
                          sum(u.schema_repairs for u in audit.usage))
    return selected, metrics, audit.id
