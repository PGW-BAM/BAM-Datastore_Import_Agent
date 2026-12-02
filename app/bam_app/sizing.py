"""How big a project is: counted from requirements.json, without AI (spec section 5.1)."""

from __future__ import annotations

ORDER = ("klein", "mittel", "groß")
BOUNDS = {"steps": (6, 15), "values": (25, 80)}   # up to first: klein, up to second: mittel, above: groß
NEW_OBJECTS = {"nein": 0, "ja": 1, "mehrfach": 2}


def _rank(n: int, bounds: tuple[int, int]) -> int:
    return 0 if n <= bounds[0] else 1 if n <= bounds[1] else 2


def measure(requirements: dict) -> dict:
    steps = requirements.get("workflow_steps") or []
    values = sum(len(s.get("data_items") or []) for s in steps)
    new = requirements.get("new_objects")
    if new is None:
        new = "nein"        # files from before this field existed
    if new not in NEW_OBJECTS:
        raise ValueError(f"new_objects: unbekannter Wert {new!r} (erlaubt: nein, ja, mehrfach)")
    rank = max(_rank(len(steps), BOUNDS["steps"]), _rank(values, BOUNDS["values"]), NEW_OBJECTS[new])
    return {"class": ORDER[rank], "measured": ORDER[rank], "steps": len(steps), "values": values,
            "new_objects": new, "set_by": "app"}


def adjust(size: dict, direction: int) -> dict:
    """The person moves the class by one. Never more than one class away from what was measured."""
    if direction not in (-1, 1):
        raise ValueError("Die Größe lässt sich nur um genau eine Klasse ändern.")
    measured = ORDER.index(size["measured"])
    target = ORDER.index(size["class"]) + direction
    if target < 0:
        raise ValueError(f"Das Projekt ist schon „{ORDER[0]}“, die kleinste Größe.")
    if target >= len(ORDER):
        raise ValueError(f"Das Projekt ist schon „{ORDER[-1]}“, die größte Größe.")
    if abs(target - measured) > 1:
        raise ValueError("Die Größe lässt sich nur um eine Klasse gegenüber der gezählten ändern.")
    return {**size, "class": ORDER[target], "set_by": "person" if target != measured else "app"}
