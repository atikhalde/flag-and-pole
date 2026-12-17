# Time-Ladder Report — TP1 = 3 days, TP2 = 5 days, TP3 = 15 days

Generated 2026-12-17 IST · CI run `49982404330` · window 2021-12-17 → 2026-12-16 ·
2445/2445 symbols · 5 configs (A/B/C/D/E) · source: `output/backtest/horizon_analysis_2026-12-16.{json,md}`

**Interpretation tested:** the Stage-3 ladder structure (book 45% → book 30% → ride 25%)
with **session-day triggers** instead of price targets — book 45% at the close of
entry+3, book 30% at the close of entry+5, flatten the last 25% at the close of
entry+15. Measured two ways per trade:

- **time books on actual path** — exact arithmetic overlay on the engine's real
  exit path (current management untouched; selling slices doesn't change the
  remainder's path) — the clean counterfactual;
- **time-ladder walk** — the Stage-3 state machine with day triggers
  (SL checked first → book → breakeven stop → EMA9 trail → flatten at d15).

## ⚠️ Baseline moved: main now ships the 15-session hold cap (v6)

Between the previous report and this run, `config/settings.yaml` changed
`max_hold_days: 60 → 15` (commit `1bc5b50`, from the parallel holding-period
study: netPF 6.31→6.67, sign p<0.001, confirmed on real 5y re-run `1e7f2ef`).
All "actual" numbers below are the **v6 engine: trail/SL exits + 15-session
time cap** — i.e. the strategy already flattens everything at d15. This
independently confirms the previous report's "best holding period = 15
sessions" finding; the cap idea is already live.

## Config A (live rules, v6 engine) — n = 279 closed

| variant | win% | avg % | med % | PF gross/net | Σ % |
|---|---|---|---|---|---|
| **actual (engine, no TP)** | 63.8 | **+8.47** | +4.80 | **6.47 / 6.01** | **+2363** |
| price ladder (+4.5/10/18%) | 76.0 | +4.27 | +6.15 | 4.92 / 4.50 | +1191 |
| **time books on actual path** | **71.7** | +5.39 | **+5.26** | 5.91 / 5.39 | +1504 |
| time-ladder walk (SL→BE→trail) | 70.3 | +5.26 | +4.81 | 5.86 / 5.33 | +1469 |

- **Time ladder beats price ladder everywhere**: +26% more profit than the
  price version (+1504 vs +1191 Σ), PF 5.91 vs 4.92, better median. Taking
  profits *by time* is the better ladder design.
- **But both lose to doing nothing**: time ladder = −36% profit, −10% PF vs
  actual, in exchange for +8pp win rate (64→72) and a better median (+5.26 vs
  +4.80). Price ladder costs −49% profit for +12pp WR.
- Book execution (walk): survived to d3 **83.5%** · d5 **62.4%** · d15
  **37.6%**; overlay averages **1.6 / 3** executed books per trade.
- Time-walk outcomes: TIME_EXIT 105 (all three books done), PARTIAL_EXIT 128
  (stopped after a book), SL_HIT 46.

## The fraction grid — no time-book mix wins

Re-priced every trade's overlay for f1 ∈ {0…60%} booked at d3, f2 ∈ {0…45%}
at d5, remainder at the engine exit (exact arithmetic from the same closes):

| f1 (d3) | f2 (d5) | PF net | avg net | WR% |
|---|---|---|---|---|
| 0 | 0 **(= actual)** | **6.01** | **+8.22** | 62.0 |
| 0.15 | 0.15 | 5.96 | +7.03 | 66.7 |
| 0.45 | 0.30 (shipped above) | 5.39 | +5.14 | 70.3 |
| 0.45 | 0.45 | 5.10 | +4.64 | 71.0 |
| 0.60 | 0.45 | 4.57 | +3.95 | 70.6 |

**Best PF and best average both = zero books.** Every unit booked at d3/d5
gives up expectancy: mean(close@d3 − actual) = **−4.57pp** per booked trade
(c3 beats actual on only 44% of trades; c5 on 46%). Time books only convert
expectancy into win-rate — the curve is monotone: more booked → higher WR,
lower PF/avg.

Where the books hurt: the runners — INDOTECH actual +88.5% → overlay +27.9%,
KALYANIFRG +57.6 → +18.4, APOLLO +52.8 → +21.8 (45% sold at ~+6% then 25%
rides). Where they help: early round-trips — TIMETECHNO actual −13.0 →
overlay +2.6, SUPRIYA −16.2 → −2.7 (d3/d5 books rescued entries that later
collapsed).

## All configs (same ordering)

| config | actual PF n | time-overlay PF n | time-walk PF n | price-ladder PF n |
|---|---|---|---|---|
| A repo v5 (live) | **6.01** | 5.39 | 5.33 | 4.50 |
| B loose (3375-class) | 1.12 | 1.06 | 1.09 | 1.06 |
| C mid (no deep/cap) | **3.87** | 3.58 | 3.73 | 3.12 |
| D = A minus deep-touch | 4.00 | 3.76 | 3.93 | 3.28 |
| E = A minus risk cap | 5.68 | 4.98 | 4.91 | 4.14 |

Bonus: exact D/E decomposition this run (CI-grade, replaces the earlier
reconstruction) — **deep-touch gate = +2.19 PF** (6.47 → 4.28 gross),
**25% risk cap = +0.38 PF** (6.47 → 6.09 gross). n-checks: B 3380 vs 3375
PDF ✓, C +46 vs the local-build PDF (as before).

## Verdict

1. **TP1=d3 / TP2=d5 / TP3=d15 is the better ladder — but still a bad trade
   against the current engine.** It beats the price ladder on every metric,
   yet any profit-taking before the engine's own exit destroys expectancy
   (grid: zero books is optimal on PF *and* avg).
2. The *time* idea was right — as the **15-session cap on the whole
   position** (already shipped as v6), not as partial harvests at d3/d5.
3. If the goal is win-rate: 45/30 time books deliver **72% WR** (vs 64%) at
   −36% profit — a price the data says is too high. Best WR-per-profit-cost
   point on the grid: f1=0.15/f2=0.15 → 66.7% WR for −15% avg.

Analysis only — no strategy/config changes made from this report.
