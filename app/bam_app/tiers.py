"""How much AI a task gets: tier of the task (fixed) x size of the project (measured). Spec section 5.1."""

from __future__ import annotations

TIERS = ("leicht", "mittel", "schwer")
BASE = {
    "interview_runde": "leicht", "inventar_auswertung": "leicht", "antragstexte": "leicht", "nachfrage": "leicht",
    "prd": "mittel", "anforderungen": "mittel", "abgleich": "mittel", "objektliste": "mittel",
    "struktur": "schwer", "datenmodell": "schwer",
}
LIMITS = {"leicht": (15, 0.5, 300), "mittel": (30, 2.0, 900), "schwer": (60, 6.0, 1800)}  # turns, USD, seconds
BY_TASK = "nach_aufgabe"                                  # the model follows the tier of the task (the default)
MODEL_CHOICES = (BY_TASK, *TIERS)                         # or one tier's model for every task (settings: model_choice)
FACTOR = {"klein": 1.0, "mittel": 1.5, "groß": 3.0}
REVIEW = {"klein": frozenset(), "mittel": frozenset({"struktur"}),
          "groß": frozenset({"struktur", "abgleich", "datenmodell"})}
SPLIT = frozenset({"struktur", "datenmodell", "objektliste"})


def tier(task_id: str, size: str) -> str:
    if size not in FACTOR:
        raise KeyError(size)
    base = BASE[task_id]
    return "schwer" if size == "groß" and base == "mittel" else base


def model_tier(task_tier: str, choice: str | None) -> str:
    """The tier whose model works on a task: the task's own, or the one the person fixed for all tasks. The limits
    (turns, cost, time) stay those of the task: they describe the work, not the model."""
    return choice if choice in TIERS else task_tier


def limits(tier_name: str, size: str) -> tuple[int, float, int]:
    turns, cost, seconds = LIMITS[tier_name]
    f = FACTOR[size]
    return int(turns * f), round(cost * f, 2), int(seconds * f)


def needs_review(task_id: str, size: str) -> bool:
    return task_id in REVIEW[size]


def is_split(task_id: str, size: str) -> bool:
    if size not in FACTOR:
        raise KeyError(size)
    return size == "groß" and task_id in SPLIT
