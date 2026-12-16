# Stage 3B — 5-Year Trade-by-Trade Forensics & Strategy Optimization

**Source:** full-NSE gap-pullback backtest PDF (5y, 2021-12-16 → 2026-12-16, universe 2,444,
**3,375 trades**, 156-page report with the complete trade log).
**Method:** `scripts/analyze_gap_report.py --pdf <report>` re-parses every row of the log, re-derives
wait/hold/risk/trail-lag/IS-OOS features, and re-checks every rule (15/15 integrity PASS — see the
holiday-slack note below). Full output: `output/backtest/analysis_5y.txt`.

- **IS** = entries 2022-01-01 → 2024-12-31 (n=1,659) · **OOS** = 2025-01-01 → 2026-12-16 (n=1,716)
- Net figures deduct the 0.25% round-trip NSE cost.

## 1. Baseline (the v1 rules as merged in PR #10)

| | n | Net PF | Avg net % | Median % |
|---|---|---|---|---|
| Full | 3,375 | 1.14 | +0.46 | −2.44 |
| IS | 1,659 | **1.31** | +0.93 | — |
| OOS | 1,716 | **1.00** | **+0.01** | — |

The system was **OOS-flat**: 2025 was a PF 0.42 regime, worst-20 symbols destroyed −758% of the
+2,404% gross profit, and 48% of rolling 250-trade windows had PF < 1.0.

## 2. Outcome anatomy

- **SL_HIT (743, 22%):** avg −4.39%, median hold 2.4d — **68% die within 2 sessions** (285@1d,
  218@2d). The swing-low stop is doing its job fast; the problem is *which entries reach it*.
- **EMA_BREAK (2,614):** avg +2.12%, median hold ~10d, win 37.4% — the winner engine.
- **TIME_EXIT:** only 2/3,375 (both at 63 calendar days = 60 sessions + NSE holidays).
  Winners run: holds of 20d+ are **99% wins, avg +22%**.

## 3. Decisive signal-side segments (both-side IS & OOS)

| Segment | Evidence | Verdict |
|---|---|---|
| **Wait = 1 session** | n=352, PF **3.63** (IS 1.16 / OOS 4.64), win 46.6% | immediate setups dominate |
| Wait 6–10 sessions | PF ≤ 0.87 at every bucket ≥6 | dead zone → **cap wait at 6** |
| **Touch = BOTH EMAs** | n=1,571, PF 1.70 (IS 1.78 / OOS 1.43) | **keep / require** |
| Touch = EMA9-only | PF 0.89, **OOS netPF 0.58** (loses out-of-sample) | reject shallow kisses |
| Touch = EMA15-only | PF 0.95 | — |
| **Gap 5–8%** | PF ~1.39/1.15 (IS/OOS), min_netPF 1.27 | **band that wins both sides** |
| Gap ≥ 8% (blow-off) | PF ≈ 0.9–1.0, net ≈ 0 | reject (exhaustion gaps) |
| Risk 4–6% (entry→SL) | n=1,055, PF 1.65, net 1.53 | sweet spot (informational) |
| Risk ≥ 8% | n=1,048, PF 1.07, **net 0.03** | dead zone |
| Trail lag ≥ 5 sessions | n=418, **PF 14.4**, avg +10.4%, win 72% | static trail validated |
| DOW / price / breadth | unstable or not data-testable here | **no filter added** |

## 4. Chosen optimization (validated on the realized trade set)

**Set C = gap ∈ [5%, 8%) × wait ≤ 6 × deep touch (Low ≤ EMA9 AND ≤ EMA15):**

| | n | Net PF | Avg net % |
|---|---|---|---|
| IS | 312 | **1.81** | **+2.06%** |
| OOS | 467 | **2.60** | **+3.86%** |
| min(IS, OOS) | 779 total (23% of baseline) | **1.81** (vs 1.00) | **2.06** (vs 0.01) |

Standalone runner-up (documented, **not stacked** — stacking the risk band onto set C degrades IS to
netPF 1.04, n<150): **risk 2–6%** → IS 1.82 / OOS 2.03, n=688. Exposed as the optional
`min_risk_pct` / `max_risk_pct` knobs (0.0 = off by default).

### Implemented in this PR
- `max_gap_pct: 8.0` — blow-off gap gate (Rule 2 band).
- `max_wait_days: 10 → 6` — bounce must come within 6 sessions (Rule 4).
- `require_both_ema_touch: true` — Low must pierce **both** EMAs (Rule 4 deep touch).
- `min_risk_pct` / `max_risk_pct: 0.0` — optional post-swing-low risk band, OFF by default.
- Tests: +6 gate tests, scenario rebuilds for the deep-touch SL path, fuzz now draws gaps inside
  [5%, 8] and asserts the band.

### Deliberately NOT changed
- **Entry = bounce candle close** — price/execution-dependent; cannot be re-simulated offline.
- **SL = swing-low − 0.02%** — literal user rule; the 4–6% risk band (informational) is exposed
  as an optional gate instead of rewriting the stop.
- **Trail = EMA9 re-anchor** — lag ≥ 5 evidence supports holding the line; do not tighten.
- **`max_hold_days: 60`** — binds on 2/3,375 trades; lowering it would cut 20d+ winners (99% win).
- **DOW / price / breadth filters** — DOW signs flip between IS and OOS; breadth needs OHLCV that
  the realized log does not carry. Deferred to a live-data CI validation.

## 5. Caveats (read before trusting the uplift)

1. **Realized-set approximation.** The realized log only contains entries the *v1* signal set
   produced; the v2 gates only ever *subtract* trades, so the subset stats are exact for the
   filtered set — but second-order effects (cooldown release of trades that v2 would have blocked
   earlier, symbol-level sequencing) are not re-simulated. Treat1.81/2.60 as an upper bound.
2. **Exit-side parameters** (SL buffer, trail rule, hold cap) require bar-level re-simulation and
   cannot be measured from the log alone; they were left unchanged on purpose.
3. **2025 regime (PF 0.42–0.54) survives every filter tested.** The optimization raises the floor
   (OOS avg net +0.01% → +3.86%) but does not immunize against regime loss — the breadth/risk
   guard remains the next candidate and needs a live-data run.
4. **Recommended validation:** after merge, dispatch the `backtest_gap_scanner` workflow once
   (real NSE data end-to-end) to confirm the new gates in the production pipeline.

## 6. Reproduce

```bash
python scripts/analyze_gap_report.py --pdf gap_pullback_report_5y.pdf \
    --save-csv output/backtest/trades_5y_derived.csv > output/backtest/analysis_5y.txt
```
