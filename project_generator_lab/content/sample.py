"""Provisional presentation for a real first task, without inventing a second concept or approving content."""

from .models import ContentDraft, Profile, Style, Summary


def seed(draft: ContentDraft) -> int:
    """Use the approved handoff verbatim as the source; only display metadata has bounded lengths."""
    if not draft.handoff.tasks:
        raise ValueError("В замысле нет заданий для подготовки образца.")
    given = draft.handoff
    # The form's explicit profile wins. The reversible fallback is named as provisional, never as approved.
    profile: Profile = "quest" if given.style_profile == "quest" else "legend"
    draft.style = Style(profile=profile,
                        story="\n\n".join(x for x in (given.series_story, given.storytelling) if x)[:3000],
                        reason="Предварительная подача для первого задания. Её можно уточнить после чтения образца.",
                        chosen_by="form" if given.style_profile in {"quest", "legend"} else "assistant")
    title = given.title if len(given.title) >= 3 else f"Проект: {given.title}"
    annotation = given.description if len(given.description) >= 20 else f"Описание из согласованного замысла: {given.description}"
    draft.summary = Summary(title=title[:200], annotation=annotation[:3000])
    draft.sample_first = True
    return given.tasks[0].number
