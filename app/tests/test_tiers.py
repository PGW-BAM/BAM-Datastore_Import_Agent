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


def test_rounding_and_the_raised_tier():
    assert tiers.limits("leicht", "mittel") == (22, 0.75, 450)
    assert tiers.limits(tiers.tier("abgleich", "groß"), "groß") == (180, 18.0, 5400)


def test_unknown_size_is_refused_everywhere():
    for call in (lambda: tiers.tier("prd", "riesig"), lambda: tiers.limits("mittel", "riesig"),
                 lambda: tiers.needs_review("struktur", "riesig"), lambda: tiers.is_split("struktur", "riesig")):
        with pytest.raises(KeyError):
            call()


def test_exactly_the_ten_tasks_have_a_tier():
    assert sorted(tiers.BASE) == ["abgleich", "anforderungen", "antragstexte", "datenmodell", "interview_runde",
                                  "inventar_auswertung", "nachfrage", "objektliste", "prd", "struktur"]
    assert set(tiers.BASE.values()) == set(tiers.TIERS)
