import pytest

from bam_app import tiers


@pytest.mark.parametrize("task,size,expected", [
    ("interview_runde", "groß", "leicht"), ("prd", "klein", "mittel"), ("prd", "mittel", "mittel"),
    ("abgleich", "groß", "schwer"), ("objektliste", "groß", "schwer"), ("struktur", "klein", "schwer")])
def test_tier(task, size, expected):
    assert tiers.tier(task, size) == expected


def test_limits_scale_with_size():
    assert tiers.limits("mittel", "klein") == (30, 2.0, 900)
    assert tiers.limits("mittel", "mittel") == (45, 3.0, 1350)
    assert tiers.limits("schwer", "groß") == (180, 18.0, 5400)


@pytest.mark.parametrize("task,size,review,split", [
    ("struktur", "klein", False, False), ("struktur", "mittel", True, False), ("struktur", "groß", True, True),
    ("abgleich", "mittel", False, False), ("abgleich", "groß", True, False),
    ("datenmodell", "groß", True, True), ("objektliste", "groß", False, True), ("prd", "groß", False, False)])
def test_review_and_split(task, size, review, split):
    assert tiers.needs_review(task, size) is review and tiers.is_split(task, size) is split


def test_unknown_task_is_an_error():
    with pytest.raises(KeyError):
        tiers.tier("gibt_es_nicht", "klein")
