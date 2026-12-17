# MFE capture study — can the strategy book more of its peak profit?

- Question: *"What is this MFE% in report… Why not book max profit at MFE… do
  necessary changes to grab MFE% profits."*
- Date: 2026-12-17 · Window: 5y repo_v5, n=279 closed (v6, 15-session cap,
  cost 0.25% round trip) · Branch `arena/9e66f703-flag-and-pole`
- Engine baseline for every number below: **v6** (EMA9/15, SL-first,
  re-anchor on close<EMA9, cap=15). Gate OFF for all grid combos
  (the day-3 gate was measured separately: −31% expectancy).

## 1. What MFE is

`MFE +16.5%` in the report = **maximum favorable excursion**: the highest
price the trade ever reached *while the position was open*, expressed as %
above entry. Engine field `max_gain_pct` (`src/gap_backtester.py`: set from
post-fill bar highs before the stop check), reported as `MFE +…%` in
`src/pdf_report_gap.py`.

It is a **hindsight peak** — it is knowable only after the fact. Booking it
exactly would require selling every trade at its exact top. The practical
question is how much of it a *rule-based exit* can book, and whether any
exit change books more than v6 already does.

## 2. Reproduction (validates the PDF numbers)

| line | PDF (5y report) | this study |
|---|---|---|
| avg MFE | +16.5% | **+16.50%** |
| avg booked (net) | +8.3% (n280) | **+8.22%** (n279 closed) |
| kept (MFE≥10 → ≥+10) | 113/169 = 66.9% | **112/168 = 66.7%** |
| capture (Σbooked/ΣMFE) | not printed | **51.3%** |

So: the strategy books **about half** of the peak it sees.

## 3. Where the un-booked 49% actually sits (ΣMFE 4603pp, booked 2363pp)

| bucket | ΣMFE | share of all MFE | meaning |
|---|---|---|---|
| **losers (n=100)** | 439pp | 9.5% | peaked +4.4% avg, then died → give-back **871pp (19%)** |
| **winners (n=179)** | 4163pp | 90.5% | peak → exit give-back **1369pp (30%)** |

- Winners' give-back: median 6.2pp, top-10 avg 22.0pp (biggest:
  INDOTECH peak +103 → booked +88 (cap), KALYANIFRG +83 → +58 (cap),
  KALYANIFRG +68 → +31, AYE +52 → +27).
- Hypothetical ceiling check: if **every loser exited exactly at
  breakeven**, capture would be **60.7%** (+9.4pp) — the single largest
  bookable chunk, and it is only reachable by a BE floor that does not
  shake out winners (see §4 — it can't).

## 4. The 36-combo stop-stack grid

`walk_gate_ratchet` (gate off) walked every repo_v5 trade under 36 stacks:
**chandelier {0,1,1.5,2}R × floors {none,BE d4,BE+1R,tiers} × cap {none,15}**
plus round-2: **BE from d1/d2** and **%-of-peak give-back caps
(pct_keep 0.5/0.6)**. Full table in
`output/backtest/horizon_analysis_2026-12-16.json → configs.repo_v5.mfe_grid`.

Headline rows (n=279 each, ordered by capture%):

| stack | WR% | avgR | PF net | net% | MaxDD R | capture% | kept10% |
|---|---|---|---|---|---|---|---|
| **actual v6 (baseline)** | 63.8 | 1.41 | 6.01 | **+8.22** | −33.2 | 51.3 | 66.7 |
| BE d4 +1R d8, cap15 | 57.7 | 1.31 | 7.07 | +7.62 | −23.8 | **52.9** | 64.4 |
| BE d4, cap15 | 55.6 | 1.38 | 7.11 | +7.99 | −28.6 | 52.8 | **68.8** |
| tiers, cap15 | 57.7 | 1.30 | 7.00 | +7.54 | −24.1 | 52.4 | 62.4 |
| chandelier 2R, cap15 | 65.2 | 1.21 | 5.72 | +7.37 | −24.1 | 49.1 | 63.3 |
| chandelier 1R, cap15 | 67.4 | 0.78 | 5.48 | +5.00 | −9.2 | 43.0 | 47.8 |
| BE from d2, cap15 | 36.2 | 0.85 | 7.13 | +5.22 | −9.9 | 48.8 | 67.3 |
| BE from d1, cap15 | **12.9** | 0.20 | 2.69 | +0.99 | −8.2 | 21.4 | 45.7 |
| pct_keep 0.5, cap15 | 72.8 | 0.46 | 4.83 | +2.68 | −4.5 | 37.7 | 36.9 |
| pct_keep 0.6, cap15 | 72.8 | 0.41 | 4.30 | +2.31 | −4.5 | 37.2 | 35.7 |

Findings per family:

1. **Chandelier trail (the classic MFE-catcher) fails uniformly.** Every
   chand>0 combo books *less* than actual (best 50.3% vs 51.3%), because a
   peak−k×R trail fires on ordinary pullbacks and exits runners early
   (maxR collapses 19.8 → 5.3–9.9). Tighter trail ⇒ strictly worse capture.
2. **Earlier BE arms destroy the win rate** (the exact trade-off the
   decomposition predicted): d4 → WR 63.8→55.6; d2 → 36.2; d1 → 12.9.
   The 871pp of loser-peak MFE is not reachable without killing winners.
3. **%-of-peak give-back caps are the price-TP family in disguise** and
   fail the same way: WR looks high (72.8%) but runners die (kept10
   66.7→36%), net collapses +8.22 → +2.7.
4. **The only positive deltas available are small**: BE-from-d4 floors
   raise capture +1.6pp (52.9 vs 51.3), PF 6.01→7.07 and cut MaxDD −28%,
   at the cost of −7% net and −6pp WR. That is a *risk-reduction* trade,
   not an MFE grab.

## 5. Verdict

**No exit-side change grabs more MFE. The v6 stop stack is already at the
trailing-stop ceiling** — measured over 36 stacks covering chandelier
trails, calendar floors (incl. earlier arms), %-of-peak give-back caps and
hold-cap variants:

- best achievable capture = **52.9% vs actual 51.3%** (+1.6pp) and it
  costs −7% expectancy and −6pp WR — net of it, nothing wins;
- every stack that cuts winners' give-back cuts the winners themselves
  (capture% is a *ratio*: loss-cutting inflates it, runner-cutting deflates
  it — the two effects cancel for all 36);
- the two theoretical chunks (losers' fake peaks 19%, winners' give-back
  30%) both require exits that the data shows are net-negative.

**Recommendation: keep v6 unchanged.** The MFE gap is the price of not
knowing the future: booking it needs partial take-profits at scale-out
levels — a family already measured and rejected (price-TP overlay netPF
3.14–4.78 vs 4.76) — or better entries (a separate study, not an exit
change). Optional, not shipped: the BE-d4 floor if you ever want the
PF 7.07 / MaxDD −24 risk profile instead of the +8.22% / −33 one.

## 6. Method notes

- `walk_gate_ratchet` in `src/horizon_analysis.py`: engine-identical
  swing stop (stop-first checks, EMA9 re-anchor, tick floor) + optional
  chandelier / floors / pct_keep / gate / cap; MFE tracked engine-style
  (post-fill highs incl. the exit session).
- Grid runs repo_v5 only, gate off; `capture% = Σret_gross / Σmfe` over
  closed trades; `kept10%` mirrors the report's "≥+10% kept" line.
- Tests: `tests/test_horizon_analysis.py` (179 passing), incl. a parity
  test of the bare stop-stack against `_simulate_forward`.
- Runs: `49993918720` (32 combos) + `49996677372` (round 2, 4 combos),
  both Success; outputs `cf3a0d9`, `f6f2b3c`.
