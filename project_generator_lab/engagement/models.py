"""Qualitative engagement contracts; measured learner interest requires a separate study."""
from typing import Literal
from uuid import uuid4

from pydantic import Field

from ..content.models import now
from ..core.contracts import STORED_SCHEMA, Contract
from ..evaluation.models import Evidence, EvidenceRequest, Snapshot

FeatureId = Literal["E1", "E2", "E3", "E4", "E5", "E6"]
ResultState = Literal["pending", "supported", "risk", "no_data", "not_applicable", "unverified", "error"]


class Criterion(Contract):
    id: FeatureId
    title: str
    question: str
    guidance: str


class Profile(Contract):
    version: str
    criteria: list[Criterion] = Field(min_length=6, max_length=6)


class Assessment(Contract):
    criterion: FeatureId
    state: ResultState = "pending"
    reason: str = Field(default="", max_length=3000)
    evidence: list[Evidence] = Field(default_factory=list, max_length=8)
    suggestion: str = Field(default="", max_length=2000)


class Batch(Contract):
    results: list[Assessment] = Field(default_factory=list, max_length=6)
    requests: list[EvidenceRequest] = Field(default_factory=list, max_length=4)


class Fragment(Contract):
    unit: str
    text: str


class EngagementReport(Contract):
    schema_version: int = STORED_SCHEMA
    id: str = Field(default_factory=lambda: str(uuid4()))
    run_id: str
    owner_id: str
    created_at: str = Field(default_factory=now)
    completed_at: str | None = None
    state: Literal["running", "complete", "partial", "interrupted"] = "running"
    phase: Literal["analysis", "critique", "done"] = "analysis"
    engine_version: str
    prompt_digest: str
    prompt_snapshot: str
    profile: Profile
    profile_digest: str
    snapshot: Snapshot
    model: str
    proposals: list[Assessment] = Field(default_factory=list, max_length=6)
    verdicts: list[Assessment] = Field(min_length=6, max_length=6)
    fragments: list[Fragment] = Field(default_factory=list, max_length=16)
    calls: int = 0
    failed_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed_ms: int = 0
    notes: list[str] = Field(default_factory=list)
    history_warnings: list[str] = Field(default_factory=list)
