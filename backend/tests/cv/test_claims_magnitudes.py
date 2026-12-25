"""A letter glued to a number is part of the number, never a name."""
import pytest

from jhp.cv.claims import entity_claims
from jhp.cv.fact_gate import Grounding, blocked, check_text


@pytest.mark.parametrize("text", ["Scanned 2M+ records a day", "Trained a 300K-parameter network", "Moved 1.5B rows in 3 hours", "Read 2TB and 300KB files"])
def test_magnitudes_are_not_employers(text):
    assert entity_claims(text) == set() and not blocked(check_text(text, Grounding(text)))


def test_a_slashed_pair_is_one_term():
    assert not blocked(check_text("Ran A/B tests on 3 pages", Grounding("Ran A/B tests on 3 pages")))
    assert blocked(check_text("Ran A/B tests on 3 pages", Grounding("Ran tests on 3 pages")))  # still not free to add
    assert blocked(check_text("Built models in R", Grounding("Built models")))


def test_names_and_changed_magnitudes_are_still_caught():
    assert entity_claims("Moved 2M rows to Contoso") == {"contoso"}
    assert "invented_metric" in {c.code for c in check_text("Scanned 5M+ records", Grounding("Scanned 2M+ records"))}
