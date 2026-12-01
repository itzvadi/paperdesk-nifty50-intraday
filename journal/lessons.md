
## #1 relative-strength-base (2026-12-01) net 163
- Outcome: Bought 48 BSE at 4132.83 inside a 4115-4148 range; no breakout. Closed 4138.67 after 14 minutes at the user's request. Net +162.65 (+0.14R); charges 117.67 took 42% of the 280 gross.
- Lesson L1: Do not enter inside a range: wait for a 5 or 15 minute close outside it on rising volume. A small move barely covers charges, so enter only where the expected move is well above them.

## #1 relative-strength-base (2026-12-01) net 163
- Outcome: Bought 48 BSE at 4132.83 inside a 4115-4148 range; no breakout. Closed 4138.67 after 14 minutes at the user's request. Net +162.65 (+0.14R); charges 117.67 took 42% of the 280 gross.
- Lesson L2: Hypothesis from one trade: when closing before stop, target or invalidation, record why. Trade 1 was closed at 4138.67 at 11:35; price then held above 4139.5 and reached 4158.8 by 11:50 without touching the 4112 stop. At 12:07 holding would have netted about 820 against 163 booked. Target 4182 not reached.

## #2 range-breakdown (2026-12-01) net -1250
- Outcome: Short from 1368.03 never followed through: low 1367.7 in 30 minutes, then a 12:05 spike on 496k shares with NIFTY took the 1374.6 stop. Filled 1375.78, net -1249.64 (-1.12R). Stop and size were as planned; the overshoot past the stop cost about 170.
- Lesson L3: Short a stock breakdown only while NIFTY is also making new lows. Here NIFTY sat flat above its day low 25864 and one index bounce reversed the stock. If there is no new low within 15 minutes, treat the breakdown as failing.

## #4 system-test (2026-12-01) net -6490
- Outcome: System test, no market signal. One December NIFTY future short from 26012.2; NIFTY broke up after midday and the 26085 stop filled at 26096.61. Net -6490.31 (-1.10R), of which charges 1003.66. The automatic F&O stop path worked.
- Lesson L4: A system test should prove the path and then close at once. Holding a full futures lot as a test cost more than every strategy trade today combined; do not hold test positions for market exposure.

## #3 system-test (2026-12-01) net -1077
- Outcome: System test, no market signal. Bear put spread 25900/25700 for a net 84.89, closed at 70.48 when NIFTY broke up. Net -1076.71. Two-leg fill, marking and manual close all worked; its planned reward:risk after charges was below 1.
- Lesson L5: Check reward:risk after charges before any spread, not only for futures and options: take a spread only when it is at least 1.5.
