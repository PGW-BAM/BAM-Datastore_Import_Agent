import pytest

from bam_app import sizing


def req(steps, values_per_step, new="nein"):
    return {"new_objects": new,
            "workflow_steps": [{"no": f"{i:02d}", "data_items": [{}] * values_per_step} for i in range(1, steps + 1)]}


@pytest.mark.parametrize("steps,per_step,new,expected", [
    (6, 4, "nein", "klein"),       # 6 steps, 24 values
    (7, 1, "nein", "mittel"),      # 7 steps
    (5, 6, "nein", "mittel"),      # 30 values
    (15, 5, "nein", "mittel"),     # 15 steps, 75 values
    (16, 1, "nein", "groß"),       # 16 steps
    (9, 9, "nein", "groß"),        # 81 values
    (3, 2, "ja", "mittel"),        # new objects appear
    (3, 2, "mehrfach", "groß"),
    (5, 5, "nein", "klein"),       # 25 values
    (2, 13, "nein", "mittel"),     # 26 values
    (8, 10, "nein", "mittel"),     # 80 values
])
def test_class_is_the_highest_of_the_criteria(steps, per_step, new, expected):
    size = sizing.measure(req(steps, per_step, new))
    assert size["class"] == expected and size["steps"] == steps and size["values"] == steps * per_step
    assert size["new_objects"] == new and size["set_by"] == "app" and size["measured"] == expected


def test_person_may_move_one_class():
    size = sizing.measure(req(7, 1))
    up = sizing.adjust(size, +1)
    assert up["class"] == "groß" and up["set_by"] == "person" and up["measured"] == "mittel"
    with pytest.raises(ValueError, match="schon „groß“, die größte Größe"):
        sizing.adjust(up, +1)                                  # not beyond the scale: said, not silently kept
    assert sizing.adjust(size, -1)["class"] == "klein"
    with pytest.raises(ValueError, match="schon „klein“, die kleinste Größe"):
        sizing.adjust(sizing.adjust(size, -1), -1)
    back = sizing.adjust(up, -1)
    assert back["class"] == "mittel" and back["set_by"] == "app"


def test_never_more_than_one_class_away_from_the_count():
    small = sizing.measure(req(3, 2))
    one_up = sizing.adjust(small, +1)
    assert one_up["class"] == "mittel"
    with pytest.raises(ValueError):
        sizing.adjust(one_up, +1)                              # "groß" would be two classes above the counted "klein"


def test_unknown_input_is_refused_and_an_old_file_without_new_objects_counts_as_nein():
    assert sizing.measure({"workflow_steps": [{"no": "01"}]})["new_objects"] == "nein"
    assert sizing.measure({"workflow_steps": [{"no": "01", "data_items": None}], "new_objects": None})["values"] == 0
    with pytest.raises(ValueError, match="vielleicht"):
        sizing.measure({"workflow_steps": [], "new_objects": "vielleicht"})
    size = sizing.measure(req(7, 1))
    for bad in (0, 2, -3):
        with pytest.raises(ValueError):
            sizing.adjust(size, bad)
