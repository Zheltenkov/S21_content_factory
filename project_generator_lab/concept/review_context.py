"""Separate current approved clarifications from an interpreter card made before those clarifications."""

from pathlib import Path

from .models import Run

PROMPT = Path(__file__).parent / "prompts" / "manual_review_context.md"


def for_review(run: Run, payload: dict[str, object]) -> dict[str, object]:
    if "manual_review_context" not in run.prompt_snapshots or not any(change.location == "brief.notes" for change in run.changes):
        return payload
    result = dict(payload)
    # Preserve the old interpretation for evidence tracing, without presenting it as current input analysis.
    result["previous_input_card"] = result.pop("input_card", None)
    result["previous_input_warnings"] = result.pop("input_warnings", [])
    state = result.get("computed_state")
    result["computed_state"] = {**(state if isinstance(state, dict) else {}), "manual_clarifications": {
        "current_sources": ["brief.notes", "resolved_questions", "evidence"],
        "previous_input_card_is_historical": True,
        "instruction": run.prompt_snapshots["manual_review_context"],
    }}
    return result
