"""What Claude is allowed to say. Anything else is rejected before the risk engine sees it.

Claude never chooses quantity: the engine sizes every trade.
"""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(min_length=1)]
Price = Annotated[float, Field(gt=0)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Open(_Strict):
    action: Literal["open"]
    setup: Text                 # short reusable tag, e.g. "orb15"; results are grouped by it
    rationale: Text
    invalidation: Text
    lessons_applied: list[str] = []
    horizon: Literal["intraday", "positional"] = "intraday"


class OpenEquity(_Open):
    structure: Literal["EQ"]       # cash equity, intraday (MIS) only
    symbol: Text
    side: Literal["BUY", "SELL"]
    stop: Price
    target: Price
    horizon: Literal["intraday"] = "intraday"


class Close(_Strict):
    action: Literal["close"]
    position_id: int
    reason: Text


class Level(_Strict):
    """A price Claude is waiting for on NIFTY; shown on the chart. It never triggers anything by itself."""
    price: Price
    label: Text


class Batch(_Strict):
    cycle_id: Text
    market_view: Text
    levels: list[Level] = []
    equity: str = ""   # this cycle's equity verdict and why
    decisions: list[OpenEquity | Close]
