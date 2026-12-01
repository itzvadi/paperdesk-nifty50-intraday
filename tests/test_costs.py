import pytest

from paperdesk.costs import leg_cost


@pytest.mark.parametrize("segment,side,qty,price,expected", [
    ("OPT", "BUY", 65, 100, 26.53),
    ("OPT", "SELL", 65, 100, 36.08),
    ("FUT", "SELL", 65, 26000, 907.09),
])
def test_charges_match_hand_calculation_from_zerodha_rates(segment, side, qty, price, expected):
    assert leg_cost(segment, side, qty, price) == pytest.approx(expected, abs=0.01)


def test_unknown_segment_is_refused():
    with pytest.raises(ValueError):
        leg_cost("CNC", "BUY", 1, 1)
