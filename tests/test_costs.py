import pytest

from paperdesk.costs import leg_cost


@pytest.mark.parametrize("side,qty,price,expected", [
    ("BUY", 200, 1000, 37.08),
    ("SELL", 200, 1000, 81.08),
])
def test_charges_match_hand_calculation_from_zerodha_rates(side, qty, price, expected):
    assert leg_cost("EQ", side, qty, price) == pytest.approx(expected, abs=0.01)


def test_unknown_segment_is_refused():
    with pytest.raises(ValueError):
        leg_cost("CNC", "BUY", 1, 1)
