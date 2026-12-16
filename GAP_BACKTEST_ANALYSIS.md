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

---

# Update — v2 re-simulation report (2026-12-2) & edge search

**Source:** `gap_pullback_report_5y_2026-12-2.pdf` — the CI re-run with the PR #11 gates live.
**n = 1,049 trades** (v1 was 3,375 → gates removed 69% of trades), integrity **15/15 PASS**
(`output/backtest/analysis_5y_v2.txt`). Combination search: `scripts/edge_search.py` →
`output/backtest/edge_search_v2.txt` (526 eligible entry combos, n≥80/side, scored IS vs OOS,
ranked by robustness / accuracy / return / balanced-rank).

## 7. Did the v2 gates hold? Yes

| | IS netPF | OOS netPF | win | avg net% |
|---|---|---|---|---|
| v1 baseline (old report) | 1.31 | 1.00 | 38.6% → | +0.46% |
| **v2 (this report)** | **1.81** | **1.95** | **38.6%** | **+2.37%** |

The predicted uplift materialized on real re-simulation (predicted IS 1.81 — actual 1.81).

## 8. The edge (best entry × SL × TP × trail × hold)

### 8a. Best combination (F1 — tops all four rankings: robustness, accuracy, return, balanced)

**DOW ∈ {Mon, Wed} (gap day) × wait ≤ 4 sessions × entry price ₹100–2,000:**

| | n | win% | netPF | avg net% |
|---|---|---|---|---|
| IS | 85 | **57.6** | **4.63** | **+6.44** |
| OOS | 225 | **60.4** | **5.30** | **+7.24** |
| worst side | — | **57.6** (vs 35.7) | **4.63** (vs 1.81) | **+6.44** (vs +2.08) |

- Dense cluster, not a lucky cell: every neighboring variant (wait≤5, price≥100, gap<7,
  notTueFri…) scores minPF 2.5–4.5; top-15 of *all four* ranking schemes.
- **Honesty — leg decomposition:** Wed is the only DOW good on *both* sides alone
  (IS 2.13 n48 / OOS 4.31 n318); Mon is IS-only-good (OOS 0.50). F1's IS leans on Mon+2024
  (drop 2024 → IS 0.90), OOS leans on Wed+2026. The structural signal is "**Tue/Thu/Fri gap
  days are weak on both sides**" — Mon+Wed = stop trading the three bad days.
- **Q2-dependence:** the whole strategy lives on 2024Q2+2026Q2 (baseline excl. both → PF 0.68).
  F1 excl. both → 0.85 full / IS 1.68 — helps, does not immunize. **2025 survives no filter**
  (F1 still PF 0.39 in 2025) → regime guard remains future work (needs live OHLCV).

### 8b. Finalist ladder (worst-side netPF / win% / net%)

| # | Combo | minPF | minWin | minNet% | n (IS/OOS) |
|---|---|---|---|---|---|
| F1 | **Mon+Wed × wait≤4 × ₹100–2k** | **4.63** | **57.6** | **+6.44** | 85/225 |
| F4 | Mon+Wed × wait≤5 × ₹100–2k | 4.42 | 49.5 | +6.30 | 109/264 |
| F2 | **Mon+Wed solo (one rule!)** | 3.03 | 42.7 | +4.36 | 178/426 |
| F7 | gap 5–5.5% solo | 2.51 | 35.5 | +3.84 | 138/179 |
| F8 | **SL risk 4–8% solo** | 1.90 | 35.4 | +2.15 | 161/298 |
| — | v2 baseline | 1.81 | 35.7 | +2.08 | 420/629 |

### 8c. Per-question verdicts

- **Entry:** fill stays = bounce close (unchanged). Additive edge = DOW gate (Mon+Wed),
  wait ≤ 4–5, price band ₹100–2,000; tight-gap (5–5.5%) is the strongest gap sub-band.
- **SL:** keep swing-low − 0.02%. Turn ON the risk band **4–8%** (entry→SL distance):
  both-side improvement (1.90/2.61), <4% = whipsaw zone, >8% = dead. The knob exists,
  `min_risk_pct: 4.0 / max_risk_pct: 8.0`.
- **TP: none.** Every take-profit hurts — TP@5 → minPF 0.52, @10 → 0.89, @20 → 1.35,
  all below the 1.89 no-TP baseline (truncation lower-bound). Winners: p50 +8.9%,
  p75 +19.1%, p90 +29.9%, max +128.8% → **let them run**.
- **Trail:** keep static EMA9 trail. lag≥5 sessions → minPF 7.39 (win 65.7/76.6%);
  lag 2 is the only losing lag bucket (0.63/0.79).
- **Holding days:** money is made ≥12d (win 90–100%); hold ≤7d = the loss zone
  (win 0–7%) — an *outcome*, not a filter: never time-exit early, keep `max_hold_days: 60`.

### 8d. Implementation (F1 — user-selected)

The F1 package is implemented as config-driven gates:
`allowed_gap_dows: [Mon, Wed]` + `max_wait_days: 4` + `min/max_entry_price: 100/2000`
(`config/settings.yaml`, engine defaults in `src/gap_backtester.py`, docs/labels in the
runner + PDF header). Risk band stays OFF (`0.0`), TP stays absent, trail/hold unchanged.

### 8e. Caveats

(Original §8e caveats follow — all still apply to the v3 gates.)

1. Multiple comparisons: 526 combos screened — trust the dense clusters + simple rules
   (F2, F8), not the single top cell.
2. TP figures are lower-bound truncations; a real TP can only add wins, never remove them —
   but even the optimistic bound never reaches the no-TP baseline.
3. EMA period variants (e.g. EMA5/20) are **not testable** from the realized log — needs
   bar-level re-simulation (CI dispatch).
4. Leave-one-year-out: F1's IS collapses without 2024 (0.90) — same disease as baseline
   (1.13); no entry filter fixes a regime, it only concentrates the good ones.

---

# Update 2 — v3 report (2026-12-17): winners, small SL, big targets

**Source:** `gap_pullback_report_5y_2026-12-17.pdf` — CI re-run with the v3 gates live.
**n = 337, integrity 15/15** (`output/backtest/analysis_5y_v3.txt`), tool
`scripts/winner_edge.py` → `output/backtest/winner_edge_v3.txt` (min-side 30).

## 9. Did the v3 gates hold? Yes — and the winner anatomy

| | n | win% | netPF | avg net% |
|---|---|---|---|---|
| v2 baseline | 1,049 | 38.6 | 1.89 | +2.37 |
| **v3 (this report)** | **337** | **58.8** | **4.93** | **+6.67** |
| IS / OOS | 90 / 247 | 54.4 / 60.3 | 4.23 / 5.21 | +5.93 / +6.95 |

**All 198 winning trades:** avg **+14.5%**, median +11.25%, p75 **+20.7%**, p90 **+30.6%**,
max +102.9%. Winners ≥10% = 55% of wins and **86% of gross profit**. R-multiples:
winners avg **2.70R** vs losers −0.80R. hold ≥12d → 97.7% win; trail lag ≥3 → 77.9% win.
Top winners cluster on wait 1–3, Wed, gap 5–7%, holds 20–43d.

### 9a. Small SL (max 5–6%) — tested, and rejected as a cap

| SL rule | worst netPF | worst win% | verdict |
|---|---|---|---|
| SL ≤ 6% cap | 2.39 ↓ | 34.9 ↓ | **FAILS** — cuts the good risk 3–6% trades (OOS netPF 7.9–10.1) |
| SL ≤ 5% cap | 2.06 ↓ | 30.3 ↓ | FAILS |
| **floor: reject SL < 3%** | **4.92 ↑** | **63.8 ↑** | **ADOPTED (v4)** — the real whipsaw zone is SL<3% (win 36%, 49% stopped, avg 0.93R) |

`min_risk_pct: 3.0` (A10 = current gates + floor): IS n69 netPF 4.92 win 63.8% net +7.33% |
OOS n191 netPF 5.72 win 63.9% net +8.07% → worst side **4.92 / 63.8% / +7.33** vs baseline
4.23 / 54.4 / +5.93; keeps 84% of trades. (Evidence for the rejected ≤6% cap:
`max_risk_pct` stays `0.0` = off.)

### 9b. Big targets — no TP, confirmed again

TP overlay: @10 → minPF 1.94, @20 → 3.17, @30 → 3.86 — **all below the 4.23 no-TP floor**
(lower-bound truncation). The EMA9 trail already delivers the big targets (winner
p75 +20.7% / p90 +30.6%, 55 winners ≥20%).

### 9c. Win-rate / regime notes

- Best statable win-rate lift = the SL floor above (floor 54.4% → 63.8%).
- `price ₹500–2k` (min netPF 5.26) is the **only** candidate still profitable excluding
  2024Q2+2026Q2 (netPF 1.85 vs baseline 0.78) — kept as evidence, not implemented
  (cuts volume to 29%).
- 2025 survives nothing (win 17.3%, netPF 0.37); regime guard remains future work.
- Implementation: `min_risk_pct 0.0 → 3.0` (config + engine default), runner meta/log/caption,
  PDF header label (+risk≥3%, width re-verified 0.939/0.948), README §row, tests
  (scenario rebuild for the 3% floor, gate-isolation overrides, config assertions).

---

# Update 3 — trade-by-trade audit of the v4 report (2026-12-17)

**Source:** raw engine CSV `gap_pullback_trades_5y_2026-12-17.csv` (n=282, v4 gates live).
**Tool:** `scripts/trade_audit.py` → `output/backtest/trade_audit_v4.txt` (full 178-winner
table + invariants). **Verdict: no engine bug — all invariants hold.** The three report
"issues" decompose as follows.

## 10a. Issue 1 — losers worse than −10% ("why was the SL not booked?")

Two mechanisms, 7 trades ≤ −10%:

- **(a) No SL ceiling.** The v4 floor rejects stops <3% but had no cap: risk ran
  3.00–**26.98%**. AUSOMENT booked exactly −26.98% — the stop worked, it was just a
  quarter below entry (flash-crash wick in the swing window).
- **(b) Gapped-through stops — 53/282 (19%) exits filled BELOW the stop** (engine exits at
  the open when `open ≤ SL`; a gap cannot fill at the stop line). Among losses: 15 trades,
  avg **−7.93% vs −3.92%** for clean fills, worst +15.2pp beyond the stop (OLECTRA
  risk 8.85 → −17.66; TIMETECHNO risk 3.59 → −13.04). 3 of the 7 big losers share gap date
  **2025-03-19** (18 positions open — systemic crash-day cluster).
- Gap-through is honest market microstructure — **not fixable without falsifying fills.**

### Cap replay on the v4 set (worst-side = min(IS≤2024, OOS≥2025) netPF)

| rule | n | worst-side netPF | sum ret | worst trade | ≤−10% |
|---|---|---|---|---|---|
| no cap (v4) | 282 | 4.76 | +2203% | **−26.98%** | 7 |
| cap ≤6% | 144 | **2.41 ✗** | +1157% | −13.04% | 1 |
| cap ≤8% | 209 | **1.94 ✗** | +1571% | −16.13% | 2 |
| cap ≤10% | 236 | **3.08 ✗** | +1751% | −17.66% | 3 |
| cap ≤12% | 246 | 4.25 ✗ | +1866% | −17.66% | 4 |
| cap ≤15% | 269 | 5.80 | +2128% | −17.66% | 5 |
| **cap ≤25% (v5)** | **281** | **5.94 ↑** | **+2230% ↑** | **−17.66% ↑** | 6 |

Tight caps fail exactly as on the v3 set (≤6%: 2.39 there / 2.41 here) — deep-SL trades are
**net winners** (risk>10%: 46 trades, +451% total, 72% win). The natural distribution gap
(largest risks: 20.3%, then 26.98%) isolates **one structural outlier**; a 25% ceiling
removes it and improves every headline (worst-side 4.76 → 5.94). **Shipped as
`max_risk_pct: 25.0` (v5).** Same-day exposure caps were tested too (keep K per gap-date)
and **rejected**: worst-side collapses to 1.5–2.1 (the biggest cluster days are the best
days — 2026-04-01: 98 trades, +1647%, 97% win).

## 10b. Issue 2 — "+10% shown but never booked"

171/282 (61%) touched +10%: **101 kept ≥+10%, 37 booked +5…10%, 23 booked 0…+5%,
10 round-tripped to ≤0** (median giveback 11.7pp; worst: SUPRIYA +15.94 → −16.20).
Mechanics (all by design):

- **W1** the trail is STATIC while candles close above EMA9 — a fade above EMA9 never moves
  the stop, the mark-up rides back to the initial SL;
- **W2** the first close below EMA9 re-anchors to *just under that candle's low*
  (`max(active, new)`) — when that candle is already below entry the ratchet locks nothing;
- **W3** no TP by design — TP overlay **re-checked on the v4 set**: TP10 → worst-side 3.14,
  TP15 → 3.71, TP20 → 3.99, TP30 → 4.78 vs **4.76 no-TP** (and TP30 would cut INDOTECH
  +102.9% → +30%). The ≥10% winners are 101 trades carrying 2,314% of 2,662% gross (87%).

## 10c. Issue 3 — all winning trades checked

All 178 winners verified: `mfe ≥ ret`, never `SL_HIT`, **never exited below the initial SL**
(37 winners exit below a *ratcheted* trail stop via gap-through but stay above entry —
min +0.72%), floor/ceiling/DOW/wait/price gates hold, dates and holds sane. One accounting
fix shipped: **MFE no longer counts the entry bar's High** (it printed before the close fill
— never attainable).

## 10d. Fixes shipped (v5)

1. `max_risk_pct: 0.0 → 25.0` — tail ceiling (config + engine default + runner meta/log +
   Telegram caption + PDF label, width re-verified) with the replay table above as evidence.
2. Report transparency: PDF trade table gains an **MFE %** column; KPI cards now show
   **Gapped exits (count/%)** and **≥+10% kept x/y**; Telegram caption reports both —
   the report itself now answers "why wasn't the SL/ profit booked".
3. `scripts/trade_audit.py` — permanent per-report invariant audit (re-run on every CSV).

---

# Update 4 — Holding-period study (5 / 15 / 30 / 50 / 60 sessions) — 2026-12-16

**Question:** after the bounce-close entry, is the EMA9-trail engine (60-session
cap) the best holding period, or does a shorter/longer fixed horizon do better?

**What was added (this branch):**

1. **Engine (`src/gap_backtester.py`) — horizon columns on every trade.**  Each
   `GapPullbackTrade` now also records, for the SAME signal/entry:
   - `fwd_ret_{5,15,30,50}d` — close-to-close return N sessions after the entry
     close (the raw signal-horizon return; no stop, no trail),
   - `capped_ret_{5,15,30,50,60}d` — the strategy itself with a forced time exit
     at session N (swing-low SL + monotonic EMA9 trail stay enforced; a stop that
     fires before N realizes the stop fill, otherwise the N-th close).
   Columns are `None` when history ends before the horizon completes, so no
   truncated windows bias the averages. These are exploratory marks: they do not
   feed `compute_gap_summary` / the equity curves.
2. **Strategy Lab (`src/strategy_lab.py`) — `holding_period_study()`.**  Scores
   the current rules vs trail+hold caps (5/15/30/50/60d) vs fixed 5/15/30/50d
   holds on ONE identical complete-window sample with one KPI recipe: win % on
   net returns, net profit factor, avg/median net %, avg R, exposure days,
   net %/day, both serial portfolio sims (10% fixed alloc, 1% risk-parity, net of
   the round-trip cost) and the IS (`entry < 2025-01-01`) / OOS split, plus the
   worst-side (min IS, OOS) netPF / avg net %. Selection is by worst-side netPF
   (ties → shorter exposure).
3. **Report (`src/pdf_report_gap.py`).**  The Stage-3B PDF gains a dedicated
   **Holding-Period Study** page (page 2) with the verdict banner + 10-row table;
   the Telegram caption gains a one-line "Holding period" summary; the JSON run
   summary carries `horizon_study`.
4. **Offline CLI (`scripts/horizon_study.py`).**  Re-runs the same comparison on
   an engine CSV (`gap_pullback_trades_*.csv`) or a derived table.

## How to read the result (and what to change)

- **Fixed `hold N` rows** answer "if I just held N sessions from the entry close,
  what does the signal pay?" — the pure holding-period signal curve.
- **`Trail + N hold cap` rows** are the actionable instruction: exact same stop
  and EMA9 trail as today, but a time exit at session N. If a shorter cap wins
  the worst-side netPF, lower `gap_pullback.max_hold_days` to that N (it costs
  nothing to implement — `max_hold_days` is already respected by the EOD/live
  scanners through `_simulate_forward`).
- **`Current rules`** is the reference (at the time of Update 4: 60-session cap;
  after v6 the realized engine itself is the 15-session cap — see Update 5).
- A row only "wins" if its **worst-side netPF** (min of IS and OOS) beats the
  current rules; otherwise keep the current rule. The study is printed with every
  report so the answer refreshes with each new backtest (same IS/OOS discipline
  as §8–10).

## Reproduce

```bash
# after a Stage-3B CI/local run, the engine CSV carries the horizon columns:
python scripts/horizon_study.py --csv output/backtest/gap_pullback_trades_5y_<date>.csv
# or directly from the PDF-derived table (current-rules row only):
python scripts/horizon_study.py --csv output/backtest/trades_5y_derived.csv
```

> Note: the attached 5y PDF (`gap_pullback_report_5y_2026-12-16.pdf`, v1 rules,
> 3,375 trades) predates the horizon columns, so the fixed-horizon comparison
> requires the next CI dispatch (`backtest_gap_scanner`) or a local run with the
> new engine.

---

# Update 5 — v6: 15-session hold cap adopted (real-data horizon study)

**Question answered:** after the bounce-close entry, is the 60-session hold cap
of the EMA9-trail engine still the best holding rule on the **v5-gated** trade
set (not the v1 log the old "don't lower 60" note came from)?

**Data.** The push-triggered `horizon_study.yml` workflow ran the full-NSE 5y
v5 backtest on the GitHub runner (market data is not reachable from the dev
sandbox). Result committed to the branch as
`output/backtest/horizon_study_5y.txt`:

- source `gap_pullback_trades_5y_*.csv`: **n=280** trades, **272** with a
  complete 50-session window (`complete_sample=True`), cost 0.25%, IS/OOS
  split 2025-01-01 (IS n=73, OOS n=199).

## Headline table (one identical sample, net of 0.25%)

| rule | n | win% | netPF | avgNet% | medNet% | hold | net%/d | IS PF | OOS PF | minPF | min% |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Current — EMA9 trail (60d cap) | 272 | 63.2 | 6.31 | +8.08 | +4.97 | 13.9 | +0.581 | 5.47 | 6.64 | 5.47 | +7.11 |
| **Trail + 15d hold cap** | 272 | 63.6 | **6.67** | **+8.60** | +5.07 | **10.7** | **+0.804** | **5.80** | **7.01** | **5.80** | **+7.63** |
| Trail + 30d hold cap | 272 | 63.2 | 6.35 | +8.15 | +4.97 | 13.8 | +0.591 | 5.47 | 6.70 | 5.47 | +7.11 |
| Trail + 5d hold cap | 272 | 71.0 | 5.55 | +5.14 | +5.46 | 4.50 | +1.142 | 5.60 | 5.53 | 5.53 | +5.02 |
| Fixed 15d hold (no stop) | 272 | 74.6 | 6.90 | +9.72 | +7.90 | 15.0 | +0.648 | 4.34 | 8.40 | 4.34 | +7.56 |
| Fixed 50d hold (no stop) | 272 | 72.4 | 5.85 | +13.14 | +11.54 | 50.0 | +0.263 | 2.62 | 8.86 | 2.62 | +7.91 |

- **15d cap wins both sides**: netPF +0.36, IS 5.47→5.80, OOS 6.64→7.01,
  avg net +8.08%→+8.60%, capital efficiency net%/day +0.581→+0.804, and
  average exposure 13.9→10.7 sessions.
- 30d/50d/60d caps are near-identical (the 30d cap only changes 4 trades);
  a 5d cap is clearly worse on net (−2.94%/trade vs trail).
- Fixed 15d has the single best netPF (6.90) but **fails the worst-side test**
  (IS PF 4.34) — a stop-free hold gives back the stop's downside protection;
  the actionable instruction is the **trail + 15d cap**, not the bare hold.

## Paired robustness — cap 15d vs trail, SAME trade (section 6 of the study)

| n | mean diff | median | better | worse | sign p | boot 95% CI | drop top1 | drop top3 | drop top5 |
|---|---|---|---|---|---|---|---|---|---|
| 272 | +0.51% | 0.00 | 83 | 33 | **<0.001** | [−0.10, +1.05] | +0.57 | +0.41 | +0.37 |

- The sign test is unambiguous: on the trades where the 15d cap changes the
  outcome, **83 improve vs 33 worsen**. The mean gain is modest (+0.51%/trade)
  because large winners are trimmed at day 15, but the distribution shape
  (median diff 0, more small wins, fewer give-backs) is what lifts the PF.
- Tail-robust: dropping the top 1/3/5 winners keeps the cap ahead
  (+0.57/+0.41/+0.37), so the advantage is not one lucky trade.
- Honest caveat: the bootstrapped 95% CI of the mean paired diff is
  [−0.10, +1.05] — it grazes zero — so the *mean* gain is small and noisy;
  the more reliable evidence is the sign test (p<0.001), the IS/OOS gate
  (5.80 vs 5.47 / 7.01 vs 6.64) and the tail-clipping sensitivity above.
- Per-year (section 3): cap 15d better in 3 of 5 years (2022 −0.2% vs −0.3%,
  2024 +11.2 vs +10.4, 2026 +13.8 vs +13.0), slightly worse in 2023
  (+2.2 vs +2.7, n=6) and 2025 (−3.0 vs −2.8) — no year breaks the rule.
- The 2025 regime remains the weak year for every rule (win 14%, avg −2.8%)
  — the cap does not repair a bad regime, it improves trade management.

## What shipped (v6)

- `config/settings.yaml`: `gap_pullback.max_hold_days: 60 → 15` (with the
  validation note; the old "do NOT lower 60" comment came from the v1 log
  before the v2–v5 gates and is replaced).
- `src/gap_backtester.py`: Rule 10 docstring; `max_hold_days` default 15 when
  the config key is absent.
- `src/gap_scanner.py`: hold-cap default 15 (`_gates["hold_cap"]`), so the
  EOD and intraday scanners exit at the same 15-session cap as the backtest;
  the entry caption now reads "cap 15 sessions".
- `src/run_gap_backtest.py`: `meta["max_hold_days"]`, caption "Rules (v6)" +
  "cap 15d"; PDF header rule label appends "· cap 15d".
- Tests: default-cap test (exact TIME_EXIT at 15 sessions), cap-override test
  (CLI/`max_hold_days=60` still honoured), config contract tests on the 15.

## Reproduce

```bash
# from the engine CSV (needs the horizon columns → any run after this branch):
python scripts/horizon_study.py --csv output/backtest/gap_pullback_trades_5y_<date>.csv
```

The study is re-computed on every Stage-3B report (`summary["horizon_study"]`,
PDF page 2) so if a future dataset pushes another cap ahead on the worst-side
netPF, the verdict flips without a code change.

## Validation after shipping v6 (same CI workflow, re-run)

The push-triggered `horizon_study.yml` re-ran the 5y v5-set backtest with
`max_hold_days: 15`. The realized `Current rules — EMA9 trail` row is now
**identical to the pre-registered prediction**: n=272, win 63.6%, netPF 6.67,
avg net +8.60%, avg hold 10.7d, net%/d +0.804, IS 5.80 / OOS 7.01,
worst-side avg +7.63% (₹1L net 998,839, DD −17.4%). The `Trail + 30/50/60d`
rows collapse onto the realized row (the 15d cap binds first), while the
`Trail + 5d` row is still materially worse (netPF 5.55) — i.e. the study is
self-consistent and the chosen cap is the realized rule.
Committed as `output/backtest/horizon_study_5y.txt`; the pre-v6 study is kept
as `output/backtest/horizon_study_5y_v5.txt`.
