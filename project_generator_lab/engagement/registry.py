"""The E profile has its own identity; it never extends the frozen 1–56 registry."""
from pathlib import Path

from ..evaluation.snapshot import hashed
from .models import Profile

FILE = Path(__file__).with_name("criteria.json")


def load() -> Profile:
    profile = Profile.model_validate_json(FILE.read_text(encoding="utf-8"))
    if [c.id for c in profile.criteria] != [f"E{i}" for i in range(1, 7)]:
        raise ValueError("Профиль должен содержать E1–E6 ровно по одному разу")
    return profile


def digest(profile: Profile) -> str:
    return hashed(profile.model_dump_json())
