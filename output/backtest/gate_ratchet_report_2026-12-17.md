# Check: "Full quantity + day-3 gate + ratchet trail" recommendation

Generated 2026-12-17 IST · CI run `49988320093` · window 2021-12-17 → 2026-12-16 ·
2445 symbols · source: `output/backtest/horizon_analysis_2026-12-16.{json,md}` (gate_ratchet block)

**Rule implemented exactly as specified** (no partials):
- days 1–3: the strategy's swing stop governs (initial swing SL + engine's
  monotonic EMA9 re-anchor, stop-first candle checks);
- **day-3 close: price ≥ entry + 1R → keep the full position; else sell
  everything at that close** (GATE_EXIT);
- from d4, ratchet floors arm at the start of their day and only step up:
  **BE d4 → +1R d8 → +2R d14 → +3R d22**; stop = max(swing stop, floor),
  never down. A floor that arms above the market stops the position out at
  the open (real sell-stop semantics);
- no hold cap (rides to data end), plus a variant with the v6 15-session cap
  re-applied. R = entry − initial SL.

## The verdict table (Config A = live rules, n = 279 closed)

| metric | **their claim** | **my faithful sim (no cap)** | actual (v6 engine) |
|---|---|---|---|
| n | 232 (46/yr) | **279** | 279 |
| Win rate | 70.7% | **68.5%** ✓ | 63.8% |
| Avg R | 1.77 | **1.05** ✗ | 1.41 |
| PF | 9.87 | **5.98** ✗ | 6.01 |
| Net/trade | +8.03% | **+5.66%** ✗ | +8.22% |
| MaxDD | −6.8R | **−20.5R** ✗ (but better than actual −33.2R) | −33.2R |
| Top-10 avg | 18.0R | **9.5R** ✗ | 10.4R |
| Max winner | 35.1R | **23.0R** ✗ | 19.8R |

**What reproduces:** the direction — WR +4.7pp (63.8→68.5), MaxDD −38%
(−33.2→−20.5R), a bigger max winner (19.8→23R, no-cap rides past the v6
15-day cap), and (on C/D too) PF roughly flat-to-slightly-better.

**What does NOT reproduce:** the profitability. The rule costs **−31% of
profit** (+8.22 → +5.66 net/trade, Σ 2293 → 1579) and PF is unchanged
(6.01 → 5.98), nowhere near the claimed 9.87 / +8.03% / 1.77R / −6.8R.

## Where the money goes (A, gate segments)

| segment | n | actual net / R | rule net / R |
|---|---|---|---|
| **pass** (close ≥ +1R at d3) | 97 | +16.22% / +3.20 | +15.74% / +3.02 |
| **fail** (sold at d3 close) | 136 | **+6.84% / +0.91** | **+1.93% / +0.29** |
| pre-gate stop (d1–d3 SL) | 46 | −4.58% / −0.85 | −4.58% / −0.85 (identical) |

- The 97 passers keep riding (rule outcomes: 66 EMA/swing exits, 31 stop
  exits, p50 hold 14d, max 39d) — floors cost them only −0.5pp; that part
  of the design is fine.
- **The gate itself is the damage:** it sells 136 trades at their d3 close
  (+1.93% avg) that the current engine manages to **+6.84% avg** — forfeiting
  ~72% of their subsequent value (−667Σ ≈ the entire underperformance).
  Those trades are below +1R at d3 but are still net-positive under the
  v6 trail/SL management (WR 64%).
- MaxDD improves because the gate empties the book of not-yet-proven trades
  early and floors lock BE/+1R sooner — a real risk improvement, but priced
  at ~1/3 of the expectancy.

## Why their table looks so much better — forensic

Their n=232 ≈ **the count of actual-engine trades still alive past day 3**
(279 − 46 pre-gate stops − 1 open = 233; their engine differs by one trade).
Their WR/PF/R (70.7 / 9.87 / 1.77) sit right on top of the *survivor subset
of actual trades* computed from our data:

| actual-trade subset | n | WR | PF | avg R | net |
|---|---|---|---|---|---|
| hold ≥ 3 (reached gate day) | 246 | 72.4 | 8.79 | 1.72 | +9.91% |
| hold ≥ 4 (alive past gate day) | 233 | 76.4 | 11.14 | 1.86 | +10.75% |
| *their claim* | *232* | *70.7* | *9.87* | *1.77* | *+8.03%* |

i.e. their numbers are consistent with **KPIs computed over the trades that
survived past the gate (pre-gate losers excluded from the sample), on a
pre-v6 engine without the 15-day cap** (their 35.1R max winner and 18R
top-10 need rides beyond 15 sessions — impossible under v6's cap, whose
actual max is 19.8R). Excluding the 46 quick losers from the denominator
flatters WR, PF, avg R and MaxDD simultaneously — and is not what a
portfolio holding all signals would experience.

## Cross-config (same pattern everywhere)

| config | actual net / PF / DD | rule net / PF / DD |
|---|---|---|
| A live | +8.22 / 6.01 / −33.2R | +5.66 / 5.98 / −20.5R |
| B loose | +0.37 / 1.12 / −383R | +0.23 / 1.10 / −212R |
| C mid | +6.31 / 3.87 / −51.1R | +4.37 / 4.10 / −27.3R |
| D no-deep | +6.40 / 4.00 / −51.0R | +4.45 / 4.31 / −27.3R |
| E no-cap | +8.09 / 5.68 / −33.2R | +5.54 / 5.50 / −20.5R |

Rule: **WR up ~5pp and MaxDD cut ~40% everywhere, net −25–35%
everywhere**. (On C/D the rule's PF even edges above actual — the gate
compensates slightly when the deep-touch filter is off.)

## Verdict

1. **The recommendation does not beat the current engine on this data.**
   It trades ~31% of expectancy for +4.7pp win rate and −38% MaxDD; PF is
   a wash (5.98 vs 6.01). The claimed PF 9.87 / +8.03% / −6.8R does not
   reproduce under a faithful, all-trades simulation.
2. The claim's shape matches a **survivor-subset accounting** (drop the 46
   pre-gate losers from n) on a **pre-v6 engine** — two effects that
   inflate every metric without the rule actually producing them.
3. The genuinely useful ideas inside the rule: (a) the BE-from-d4 floor is
   cheap (costs passers only −0.5pp), (b) MaxDD drops ~40%. If a drawdown
   budget is the goal, a **smaller gate** (e.g. keep the position only
   below a looser threshold, or gate only the position sizing, not the
   full exit) could be explored — but as written, full exit at d3 when
   < +1R is too expensive: it sells the engine's future +6.8% at +1.9%.

Analysis only — no strategy/config changes made from this report.
