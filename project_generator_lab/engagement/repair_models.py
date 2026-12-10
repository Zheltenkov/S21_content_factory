"""Typed proposal and application records, stored separately from generated content."""
import json
from typing import Literal
from uuid import UUID

from pydantic import Field

from ..content.models import Patch, now
from ..core.contracts import STORED_SCHEMA, Contract
from .models import Assessment, FeatureId


class Witness(Contract):
    requirement_id: str
    source_quote: str
    part: str
    field: str
    before_quote: str = ""
    after_quote: str


class Decision(Contract):
    state: Literal["preserved", "conflict", "unverified"]
    reason: str = Field(min_length=1, max_length=3000)
    requirements_checked: list[str] = Field(default_factory=list, max_length=200)
    evidence: list[Witness] = Field(default_factory=list, max_length=40)


class Preservation(Decision):
    candidate_digest: str
    version: str = "1.0"
    prompt_digest: str = ""
    model: str = ""
    context_digest: str = ""


class ClarificationSource(Contract):
    title: str = Field(min_length=3, max_length=200)
    reference: str = Field(min_length=3, max_length=2000)
    text: str = Field(default="", max_length=12000)


class Clarification(Contract):
    answer: str = Field(min_length=1, max_length=4000)
    sources: list[ClarificationSource] = Field(min_length=1, max_length=5)


class ClarificationRecord(Clarification):
    reply_to: str
    at: str = Field(default_factory=now)



class Repair(Contract):
    schema_version: int = STORED_SCHEMA
    id: str
    run_id: str
    owner_id: str
    created_at: str = Field(default_factory=now)
    report_id: str
    criterion: FeatureId
    snapshot_digest: str
    content_digest: str
    assessment: Assessment
    target_parts: list[str] = Field(default_factory=list, max_length=10)
    preservation: Preservation | None = None
    state: Literal["proposing", "proposed", "needs_input", "applying", "applied", "checking", "complete", "partial", "interrupted", "error"] = "proposing"
    patches: list[Patch] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    after_digest: str = ""
    after_snapshot_digest: str = ""
    checked_report_id: str = ""
    checked_assessment: Assessment | None = None
    core_report_id: str = ""
    core_state: str = ""
    approved_files: list[str] | None = None
    contract_confirmed_at: str | None = None
    responds_to: str = ""
    clarifications: list[ClarificationRecord] = Field(default_factory=list, max_length=10)


class Propose(Contract):
    request_id: UUID
    report_id: UUID
    criterion: FeatureId
    snapshot_digest: str = Field(min_length=1, max_length=128)
    target_parts: list[str] = Field(default_factory=list, max_length=10)
    responds_to: UUID | None = None
    clarification: Clarification | None = None


class Apply(Contract):
    confirm_unverified_contract: bool = False


def clarification_context(repair: Repair) -> str:
    """Frozen human statements: locators are not fetched or treated as read documents."""
    return json.dumps([c.model_dump() for c in repair.clarifications], ensure_ascii=False) if repair.clarifications else ""

