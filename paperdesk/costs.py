"""Zerodha NSE equity-intraday (MIS) charges, from https://zerodha.com/charges as read on 2026-12-01."""

VERIFIED_ON = "2026-12-01"
RATES = {  # stt: sell side; stamp: buy side; txn: NSE exchange charge
    "EQ": {"stt": 0.00025, "txn": 0.0000307, "stamp": 0.00003},
}
SEBI = 10 / 1e7
IPFT = 0.01 / 1e7
GST = 0.18


def leg_cost(segment: str, side: str, qty: int, price: float) -> float:
    """Charges for one executed order."""
    if segment not in RATES or side not in ("BUY", "SELL"):
        raise ValueError(f"unknown segment/side {segment}/{side}")
    r = RATES[segment]
    turnover = qty * price
    brokerage = min(turnover * 0.0003, 20.0)
    txn, sebi = turnover * r["txn"], turnover * SEBI
    stt = turnover * r["stt"] if side == "SELL" else 0.0
    stamp = turnover * r["stamp"] if side == "BUY" else 0.0
    return brokerage + txn + sebi + stt + stamp + turnover * IPFT + GST * (brokerage + sebi + txn)
