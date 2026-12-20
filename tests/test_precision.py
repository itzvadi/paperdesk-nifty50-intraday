"""Thresholds are judged on full-precision values; rounding is for display only. Thresholds themselves are unchanged."""
import pytest

from paperdesk import watchlist as w
from tests.test_watchlist import NIFTY, TIGHT, TODAY, history


def run(bars=None, quote=TIGHT, **kw):
    return w.assess("INFY", bars or history(**kw), NIFTY, quote, TODAY)


def failed(r, word):
    return any(word in x for x in r["why_not"])


# RVOL: history opens are 100k, so today's volume / 100k is the RVOL.
@pytest.mark.parametrize("volume,ok", [(149_600, False), (149_999, False), (150_000, True), (150_001, True)])
def test_rvol_threshold_is_exact(volume, ok):
    r = run(volume_today=volume)
    assert (not failed(r, "volume only")) is ok, (r["rvol"], r["why_not"])


def test_rvol_diag_shows_raw_measured_value_and_threshold():
    r = run(volume_today=149_600)
    check = next(c for c in r["rvol_diag"]["checks"] if c["name"] == "rvol")
    assert check["measured"] == pytest.approx(1.496) and check["threshold"] == 1.5 and check["passed"] is False
    assert r["rvol"] == 1.5  # the displayed value stays rounded


def fallback_bars(volume):
    bars = history()
    bars[-1] = {**bars[-1], "volume": volume, "fallback_1m": True, "minute_bars": 15}
    return bars


@pytest.mark.parametrize("volume,ok", [(74_900, False), (74_999, False), (75_000, True), (75_100, True)])
def test_fallback_rvol_threshold_is_exact(volume, ok):
    r = run(bars=fallback_bars(volume))
    assert (not failed(r, "volume only")) is ok, (r["rvol"], r["why_not"])
    assert r["rvol_diag"]["min_rvol"] == 0.75


# Traded value: volume x close / 1e7 against 15 cr. Close is 1000, so volume 150_000 is exactly 15 cr.
def with_open(volume, opening=(999, 1004, 998, 1000)):
    bars = history(volume_today=volume, opening=opening)
    return bars


@pytest.mark.parametrize("volume,ok", [(149_990, False), (149_999, False), (150_000, True), (150_010, True)])
def test_traded_value_floor_is_exact(volume, ok):
    bars = with_open(volume)
    r = run(bars=[{**b, "volume": 100_000 * 2} if b["ts"][11:16] == "09:15" and not b["ts"].startswith("2026-12-01")
                  else b for b in bars])
    assert (not failed(r, "traded value")) is ok, (r["value_cr"], r["why_not"])


# Spread: (ask-bid)/mid x 100 against 0.05%.
@pytest.mark.parametrize("bid,ask,ok", [(999.7, 1000.3025, False), (999.75, 1000.2501, False),
                                       (999.75, 1000.25, True), (999.76, 1000.24, True)])
def test_spread_ceiling_is_exact(bid, ask, ok):
    bars = history(opening=(999, 1004, 998, 1000))
    r = run(bars=bars, quote={"bid": bid, "ask": ask})
    spread = (ask - bid) / ((ask + bid) / 2) * 100
    assert (not failed(r, "spread")) is (spread <= w.RULES["max_spread_pct"])
    assert ok is (spread <= w.RULES["max_spread_pct"])


# ATR: with a daily range R and a close of 1000, ATR% is R/10. Below 1.2 fails even where it would display as 1.2.
@pytest.mark.parametrize("daily_range,ok", [(11.97, False), (11.999, False), (12.0, True), (12.05, True)])
def test_min_atr_is_exact(daily_range, ok):
    r = run(bars=history(daily_range=daily_range, opening=(999, 1004, 998, 1000)))
    assert (not failed(r, "ATR")) is ok, (r["atr_pct"], r["why_not"])


# Stop distance: the first candle's span (ATR is small here) over the break level 1004, within 0.3%-1.0%.
@pytest.mark.parametrize("span,ok", [(3.0, False), (3.02, True), (10.0, True), (10.05, False), (10.2, False)])
def test_stop_distance_band_is_exact(span, ok):
    r = run(bars=history(daily_range=1.0, opening=(1000, 1004, 1004 - span, 1003.9)))
    assert (not failed(r, "stop")) is ok, (r["stop_pct"], r["why_not"])


def test_thresholds_are_unchanged():
    assert (w.RULES["min_rvol"], w.RULES["min_atr_pct"], w.RULES["min_value_cr"], w.RULES["max_spread_pct"],
            w.RULES["min_stop_pct"], w.RULES["max_stop_pct"], w.RULES["lookback"], w.RULES["max_chase_r"]) == \
        (1.5, 1.2, 15, 0.05, 0.3, 1.0, 14, 0.25)


def test_no_empty_rejection_reasons():
    r = run(bars=history(daily_range=1.0, opening=(1000, 1004, 1001, 1003.9)))  # stop band fails
    assert r["why_not"] and all(x.strip() for x in r["why_not"])


# Stop-distance band at both ends, with level 1000 so that span/1000*100 is exact in floating point.
@pytest.mark.parametrize("low,ok", [(997.001, False), (997.0, True), (996.999, True),   # min 0.3%: span 2.999 / 3 / 3.001
                                    (990.001, True), (990.0, True), (989.999, False)])  # max 1.0%: span 9.999 / 10 / 10.001
def test_stop_band_below_equal_above_at_both_ends(low, ok):
    r = run(bars=history(daily_range=1.0, opening=(995, 1000, low, 999.9)))
    assert (not failed(r, "stop")) is ok, (r["rvol_diag"]["stop_pct_raw"], r["why_not"])
    pct = r["rvol_diag"]["stop_pct_raw"]
    assert (w.RULES["min_stop_pct"] <= pct <= w.RULES["max_stop_pct"]) is ok


def test_eligibility_follows_the_diag_checks_exactly():
    """Whatever assess() decides is the conjunction of its raw checks (plus the direction test)."""
    for volume in (140_000, 149_999, 150_000, 300_000):
        r = run(volume_today=volume)
        raw_ok = all(c["passed"] for c in r["rvol_diag"]["checks"])
        assert raw_ok == (not any(k in x for x in r["why_not"] for k in ("volume", "ATR", "traded", "spread", "stop")))


def row(symbol, rvol_raw, vs):
    return {"symbol": symbol, "rvol": round(rvol_raw, 2), "vs_nifty": vs, "passes": True}


def test_ranking_uses_the_rounded_rvol_then_nifty_strength_and_this_is_unchanged():
    """Documented, pre-existing behaviour: RVOLs that round equal tie, and NIFTY strength breaks the tie, so the
    raw-lower name can outrank the raw-higher one at the top-six boundary. Eligibility does not use this rounding."""
    rows = [row(f"S{i}", 3.0 - i * 0.1, 1.0) for i in range(5)]              # five clear leaders
    rows += [row("RAW_HIGHER", 2.004, 0.2), row("RAW_LOWER", 2.001, 0.9)]    # both round to 2.0
    picked = [r["symbol"] for r in w.select(rows)]
    assert w.RULES["size"] == 6 and len(picked) == 6
    assert "RAW_LOWER" in picked and "RAW_HIGHER" not in picked
