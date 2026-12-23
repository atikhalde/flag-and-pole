# NSE Daily Coiled Pre-Breakout Scanner V2.1 Core + Coil (≤20-Day High-Tight Flag — Option A)

A production-ready, **Daily Timeframe (`1d`)** NSE equity scanner & zero-look-ahead backtest engine powered by `yfinance`, GitHub Actions, and Telegram Bot alerts (multi-bot broadcast with annotated dark-theme Daily Chart PNGs + Daily Volume Profile).

Upgraded to **V2.1 Core + Coil** using a strict In-Sample (`2022–2024`) → Blind Out-of-Sample (`2025–2026`) forensic audit across **2,381 unbiased 5-year full-NSE trades** (`min_score = 40`, all 2,404 NSE EQ stocks) and verified end-to-end across a **1,124-stock 5-year walk-forward backtest (`2021–2026`)**:
- **All V2.1 Core + Coil (`Score >= 66`, Grade A & A+, `n = 538` trades):**
  - **Win Rate:** **`68.6%`** (`72.1%` TP1 Hit Rate) | **Profit Factor:** **`1.90` Gross / `1.74` Net** (0.25% NSE cost)
  - **Blind OOS (`2025–2026`, `n = 123`):** **`2.06` Gross PF / `1.87` Net PF** (`70.7%` WR!)
  - **Consistency:** **All 6 calendar years (`2021–2026`, every single year `>= 1.56 PF`, including `2.10 PF` in the 2025 mid/small-cap bear market)**
  - **Drawdown & Equity:** `-7.9%` MaxDD (`₹1.00L → ₹2.50L` at 10% alloc; **`₹5.93L`** at 1% risk-parity)
- **V2.1 Grade A+ Elite (`Score >= 78`, `n = 455` trades):**
  - **Win Rate:** **`70.1%`** (`74.3%` TP1 Hit) | **Profit Factor:** **`2.11` Gross / `1.93` Net / `2.38` Blind OOS PF** | **MaxDD: `-5.7%` (`-6.6%` Net)**

---

## Core V2.1 Institutional Edge Rules (Strictly Zero-Look-Ahead)

1. **Strict ≤20-Day Pole + Tight Flag Window:** Entire pattern (1–3d explosive pole clearing 20d highs on ≥3× RVOL + ≥3d tight upper-pole shelf with ≥70% volume dry-up) must occur within **20 trading sessions**.
2. **11 Out-of-Sample Validated V2.1 Core + Coil Gates:**
   - **Dual Market Regime Guard:**
     1. **NIFTY 50 Guard:** Pauses alerts if `NIFTY 50 (^NSEI)` 20-day return `< -3.0%`
     2. **Live NSE Market Breadth50 Guard:** Computes `% of NSE stocks > 50-day SMA` directly from Stage-1 OHLCV (**0 extra API calls**); pauses breakouts when broad market breadth `< 40.0%` (historical `<40%` breadth = `0.89 PF` loss trap)
   - **Stage-2 Trend Stack:** `Close > 150-SMA` **AND** `Close > 200-SMA`
   - **Rising 50-Day SMA:** `SMA50[t] > SMA50[t - 10]` (eliminates falling-trend traps with `0.84` OOS PF)
   - **3-Month Relative Strength Leader:** `63-day return vs NIFTY 50 >= +15.0%` (eliminates `<0%` RS laggards at `0.67` OOS PF)
   - **Tight 52-Week High Proximity:** Close within **`-15.0%` of 52-Week High** (upgraded from `-25%`)
   - **Institutional Pole Band:** Pole High Gain between **`+18.0%` and `+42.0%`**
   - **Anti-Micro-Box Floor:** Flag wick box **`>= 5.5%`** (and `<= 15.0%`; blocks `<5.5%` stop-hunt magnets at `0.56` OOS PF)
   - **True High-Tight Upper-Pole Hold:** Every base close holds the **upper 35% of the pole (`>= 65%`)**
   - **Upper-Flag Coil Position:** Signal close in upper **80% of the flag box (`pos >= 0.20`)**
   - **Soft Climax Volume Penalty:** `-8.5 pt` Pillar-1 penalty for `>60×` news/operator spikes (keeps clean institutional leaders like `BOROLTD` eligible while downgrading weak climaxes)
3. **V2.1 Recalibrated 5-Pillar Score (100 Points):**
   - `Pole Quality (25)` · `High-Tight Flag & Upper Coil (25)` · `RS & 52wH Leadership (20)` · `Supply Dry-Up & Active Bid (15)` · `Breadth & Stage-2 Power (15)`
   - **Grades:** `🔥 A+` (`>= 78`, `2.11 PF / 2.38 OOS PF`) · `⚡ A` (`66–77.9`, e.g., `BOROLTD` at `70.5`) · `B` (`58–65.9`)
4. **Option A Trade Plan (Displayed on Every Alert & Chart):**
   - **Entry:** Strictly **below the breakout level** inside the coiled flag shelf
   - **Daily-Close Stop-Loss (3:20 PM IST):** `-1.5%` below flag low (`4.0%–6.5%` risk) — dodges intraday stop-hunts; exit only if Daily Close breaks below
   - **Emergency Broker GTT:** Hard **`-9.0%`** intraday safety net placed immediately on Entry *(alerts also print a hands-off Intraday GTT reference at `-2.5%` below flag low)*
   - **High-Win-Rate 3-Tranche Profit Booking:**
     - **TP1 (`+4.5%`):** Book **45%** & move SL to **Breakeven**
     - **TP2 (`+10.0%`):** Book **30%** & trail SL up to **TP1**
     - **TP3 (`+18.0%`):** Ride final **25%** runner
5. **Daily Setup Deduplication:** `state/daily_alerts.json` prevents the same symbol, setup and alert type from repeating on the same IST day across scans and stages.

---

## Architecture: GitHub Actions Workflows (Stages 1, 2, 3 & 3B)

| Stage | Workflow | Schedule (IST) | What It Does |
|---|---|---|---|
| **Stage 1 (EOD)** | `.github/workflows/eod_scanner.yml` | **15:47 IST** Mon–Fri (+ manual run) | Checks NIFTY 50 regime + computes live **NSE Breadth50** across all **~2,403 NSE EQ stocks** (`15mo` Daily OHLCV, 0 extra API calls), saves V2.1 Grade A/A+ setups to `state/coiled_candidates.json`, commits state, and sends **Telegram annotated chart alerts** for brand-new setups. The same run also maintains `state/stage2_pullback_watch.json` — it records pre-breakout alerts that **failed** in Stage-2 and acts as the **EOD catch-up** for the pullback-entry alert. |
| **Stage 2 (Live)** | `.github/workflows/live_scanner.yml` | **Every 10 mins**, 09:17–15:33 IST Mon–Fri | Runs live trigger checks on the EOD and current intraday watchlists (+ `config/custom_watchlist.txt`), and discovers new setups across the universe at most every 30 minutes on today's forming Daily candle (`1d` with automatic NaN-today repair) for **Gap-and-Go**, **Breakout Trigger**, **Spring Retest**, and **Tight Coil Watch**. It also evaluates the **Stage-2 failure → EMA9/EMA15 pullback watch** (see below) on every tick, **even when the breakout guards are paused**, and fires the **PULLBACK ENTRY** alert the moment a failed setup reclaims EMA9 + VWAP on a green forming candle. |
| **Stage 3 (Backtest)** | `.github/workflows/backtest_scanner.yml` | Manual (`workflow_dispatch`) | Runs zero-look-ahead V2.1 walk-forward historical backtest (`6mo`–`5y`, automatic +1y warmup + `^NSEI` + point-in-time `Breadth50` series) across NSE equities, logs every **Pole, Entry, Breakout, SL, TP1, TP2 & TP3 Date**, generates a multi-page **Executive PDF Report** (Gross + Net of 0.25% NSE costs), uploads artifacts, and sends the PDF to Telegram. |
| **Stage 3B (Gap Backtest)** | `.github/workflows/backtest_gap_scanner.yml` | Manual (`workflow_dispatch`) | Runs the zero-look-ahead **Gap-Up EMA9/EMA15 Pullback** walk-forward backtest (`6mo`–`5y`, +120d warmup): daily candles that **gap in [5%, 8%] on Mon/Wed and close ≥+5%** (news/event proxy; blow-off gaps ≥8% and Tue/Thu/Fri gap days rejected) → wait ≤4 sessions for a **Low piercing BOTH EMA9 and EMA15** (deep pullback) → **strong green bounce candle closing above EMA9** at an entry price of **₹100–2,000** → **SL below the pullback swing low (−0.02%) inside a 3–25% risk band** (stops tighter than 3% are rejected as whipsaw — `min_risk_pct`; stops more than 25% below entry are structural outliers — `max_risk_pct`; tight caps ≤6/8/10% fail validation) → static trail while candles close above EMA9 → any **close below EMA9 re-anchors the SL below that candle (−0.02%)** → **time exit at the 15-session hold cap** (v6). The v3 gates (DOW Mon/Wed, wait ≤4, entry ₹100–2k) validated on the v2 report (n=1,049): worst-side net PF 1.81 → **4.63**; the v4 SL floor validated on the v3 report (n=337): worst-side net PF 4.23 → **4.92**; the v5 tail ceiling validated on the v4 report (n=282): worst-side net PF 4.76 → **5.94**; the v6 15-session hold cap validated on the v1→v5 horizon study (n=272 complete windows): worst-side net PF 5.47 → **5.80**, avg net +8.08% → **+8.60%**, net%/day +0.581 → **+0.804**, avg hold 13.9 → **10.7d** (paired sign test 83 better / 33 worse, p<0.001; see `GAP_BACKTEST_ANALYSIS.md` §8–11). Logs every **Gap, Touch, Bounce/Entry, SL, EMA9-Break & Exit Date**, generates the multi-page **Executive PDF Report** (Gross + Net of 0.25% NSE costs), uploads artifacts, and sends the PDF to Telegram. Two **USER FILTERS** apply on top of the gates: **signal close > ₹100** (`gap_pullback.min_signal_price`, enforced at the gap-day gate in both the backtest and the scanners) and **market cap > ₹1000 Cr** (`gap_pullback.min_market_cap_cr` — Yahoo quotes cached in `state/market_caps.json` for 7 days, applied to the backtest's traded symbols; runs abort if <50% of them are verifiable, unquotable symbols otherwise fail open). |
| **Stage 3B (Gap EOD scan)** | `.github/workflows/gap_eod_scanner.yml` | **15:53 IST** Mon–Fri (+ manual run) | Runs the live **Gap-Up EMA Pullback** scan on **settled candles only** (today's bar is ignored until 15:45 IST, even with `--force` / manual dispatch, so an intraday run can never expire, reject or enter a stock on a half-formed candle): validates the fetch first (≥50% of symbols and universe breadth, else it aborts **before** any alert), discovers new **[5%, 8%] Mon/Wed gap days** (close ≥+5%, ₹100–2,000, engine-identical gates) into `state/gap_candidates.json`, evaluates the queue head for the **bounce entry** (touch ≤4 sessions after the gap, bounce candle closing above EMA9, SL below the pullback swing −0.02% inside the 3–25% band) into `state/gap_positions.json`, manages open positions (monotonic EMA9-break re-anchor, SL-first gap-through exits, 15-session time exit) and sends **Telegram** alerts for new watches (stocks that closed above ₹2,000 are tracked without a watch alert), bounce entries and gap exits **in the Stage-1/2 caption format (header link + facts + 🎯 TRADE PLAN block) with an annotated trade-plan chart PNG** — text caption as the fallback on chart failure or when the per-run budget `gap_scanner.max_chart_alerts` is spent — deduped per day/symbol/gap via `state/gap_daily_alerts.json`. The **price > ₹100 / market cap > ₹1000 Cr** USER FILTERS run at discovery and at entry (quotes from `state/market_caps.json`; unquoted symbols fail open). Then commits the gap state files (including the market-cap cache). |
| **Stage 3B (Gap Live monitor)** | `.github/workflows/gap_live_scanner.yml` | **Every 10 min**, 09:23–15:39 IST Mon–Fri (+ manual run) | Monitors open positions + candidate queue heads on today's forming candle: strict **stop-breach alerts** (gap-through stop hit at the open or intraday low, or an EMA9-break exit re-anchored to a higher stop) and **trail-move alerts** (the engine's monotonic ratchet: a close below EMA9 re-anchors the stop below that candle), plus **forming-bar bounce entries** for candidates — every alert deduped against the EOD scan so nothing is sent twice, and every alert carries the same **Stage-1/2-style trade-plan chart + caption** as the EOD leg (forming entries also re-check the **market-cap / signal-price USER FILTERS**). No discovery (a gap needs the settled close) and no position removal (the EOD scan owns state); if more than half the monitored symbols fail the fetch it aborts without alerting. |

---

## Stage-2 Failure → EMA9/EMA15 Pullback Watch (add-on)

Not every *pre-breakout* alert breaks out. Some names fail in Stage-2 — instead of clearing the
shelf the next session they roll over and close back under **EMA9/EMA15**. Those failed setups
routinely offer a cleaner entry a few sessions later: a reset under the EMAs, then a green candle
that reclaims them. This add-on automates exactly that, and it is the only part of the scanner that
alerts on a **failure** rather than on a coiled flag.

**Lifecycle**

1. **Failure** — a symbol with a `PRE_BREAKOUT` row in `state/daily_alerts.json` closes below the
   pullback EMA(s) within `fail_window_days` (default **3**) sessions of that alert
   (default `pullback_emas: [EMA9, EMA15]`, `require_below_all: false` → *below EMA9 **or** EMA15*).
2. **Watch** — the symbol is tracked for exactly `track_days` (**10**) sessions from the failure
   close, in `state/stage2_pullback_watch.json`.
3. **Trigger** — the first *pullback → reclaim* pair inside that window:
   - **reset candle:** `Close < EMA9` (or EMA15, see config)
   - **next candle:** **green** (`Close > Open`) **and** `Close > EMA9` **and** `Close > VWAP`
4. **Alert** — `🔁 PULLBACK ENTRY` with entry, SL, risk, the failure/reset/reclaim dates and an
   annotated trade-plan chart, in the Stage-1/2 caption format.

**Trade plan printed on the alert:** Entry = the reclaim close · SL = pullback swing low
(min Low from the failure) − `sl_buffer_pct` (0.02%), floored to the 0.05 tick · **trail**:
the stop re-anchors under any later `Close < EMA9` (monotonic) · exit on the stop or at
`max_hold_sessions` (15) — no fixed TP, the EMA9 trail owns the exit.

**VWAP on a daily candle** is `(High + Low + Close) / 3`, i.e. the value a daily chart plots, which
makes `Close > VWAP` equivalent to *the close sits in the upper half of that candle's own range*.
Set `stage2_pullback.vwap_mode: rolling` to use a volume-weighted average over
`rolling_vwap_bars` instead.

**Live, not EOD** — the Stage-2 live workflow (`live_scanner.yml`) evaluates **today's forming
candle** at every ~10-minute tick and fires as soon as the reclaim qualifies, so the alert arrives
mid-session. The Stage-1 EOD run re-evaluates the **settled close** as a **catch-up** (a dropped
scheduler tick still gets its alert, and it is the leg that owns the state file). Both legs write
through the shared `state/daily_alerts.json` ledger on trigger `PULLBACK_ENTRY` with the **failure
date** as the setup key, so a live alert is never repeated by the EOD leg and one failure can alert
at most once. The add-on is deliberately **independent of the regime/breadth guards** — those gate
breakout alerts, not this separate re-entry.

Everything lives under `stage2_pullback` in `config/settings.yaml` (`enabled` kills it in one flag).
`scripts/dryrun.py` exercises both legs offline: it feeds a synthetic *alert → failure → reset →
reclaim* chain through the real Stage-1 and Stage-2 code paths.

---

## Reliability Model

Three things used to make the automation *look* healthy while producing nothing. Each is now handled
explicitly.

### 1. Scheduling reliability

GitHub's `schedule` trigger is **best-effort**: runs are queued behind other work, frequently delayed
by minutes-to-hours, and dropped outright when a slot is missed (there is no catch-up). An audit of
this repo found Stage-2's `*/15` cron delivering only **~16%** of its ticks, none inside market hours.

Mitigations in place:

- Ticks are offset **off the `:00/:15/:30/:45` boundaries**, which are GitHub's busiest slots
  (`7,17,27,37,47,57 4-9 * * 1-5`).
- Stage-2 checks the NSE market state on every run, so a late tick is skipped rather than mis-firing.
- Each run writes the cron slot and actual dispatch time to the **job summary**, so drift is visible.
- For dependable intraday cadence, add an **external scheduler** (cron-job.org, Cloudflare Worker,
  AWS EventBridge) that calls `workflow_dispatch` at the exact times. Keep `schedule` as a fallback:

```bash
gh workflow run live_scanner.yml --ref main
```

### Intraday discovery

During market hours Stage-2 also runs a full-universe discovery scan at most every
`intraday_discovery.interval_minutes` (default 30). It evaluates the **forming** daily
bar and sends qualifying pre-breakout setups marked LIVE; these can change or disappear
before the close and are not equivalent to confirmed EOD setups. The snapshot is stored
in `state/intraday_candidates.json` separately from the authoritative EOD watchlist and
is used for live trigger monitoring on subsequent ticks, only on the same session day.
Only symbols with a current-day bar are eligible. Fetch and regime/breadth guards still
apply. The full-universe scan adds load and can be delayed or throttled by Yahoo.

The scheduler is best-effort, so neither the 30-minute discovery interval nor live
alert delivery is guaranteed. Manual dispatch follows market hours too; late scans
stop sending once the market closes. No live scanner can guarantee detecting every
short-lived move between runs.

### 2. Guards suppress alerts, not detection

*Previously:* tripping the breadth guard returned early and wrote `candidates: []`. That threw away
the day's watchlist **and** handed Stage-2 a `breadth_ok: false` which kept live scanning muted long
after the market recovered.

*Now:* Stage-1 always computes and persists the watchlist. The guard suppresses **alert dispatch only**,
and the state record carries `alerts_paused` / `pause_reason`. A tripped guard is recorded in the
Actions job summary and the log, so "paused" can never be mistaken for "no setups found" — without
posting anything to Telegram.

Stage-2 additionally ignores a **stale** breadth flag (> 4 days old, tolerating a long weekend) and
falls back to the fresh NIFTY 50 regime guard instead of staying muted forever.

### 3. Data-integrity circuit breaker

*Previously:* a Yahoo/NSE outage or throttled run logged `Fetched 0 / 2403 symbols` and then overwrote a
good `coiled_candidates.json` with an empty watchlist, committing it.

*Now:* the run **aborts, leaves state untouched, and fails the workflow red** when fewer than
`fetcher.min_fetch_success_pct` (default `50%`) or `fetcher.min_fetched_symbols` (default `100`) could be
fetched. Small `--limit` test runs are exempt. `python -m src.check_state` converts the soft abort into a
non-zero exit so the Actions UI shows a failure rather than a false green.

### 4. Telegram carries stock alerts only

A guard pause is an **operational state**, not a trading signal, so it is never sent to Telegram.
It appears in the GitHub Actions job summary and the log, where it belongs.

This replaced an earlier design that posted a `⏸ Scanner paused` message. Because the scheduler
dispatched Stage-1 every 15 minutes and a sub-40% breadth reading can persist for days, that message
repeated dozens of times a day. Deduplicating it was the wrong fix — the message should not have been
sent at all.

There are **three** enforcement points, so no future code path can leak a status message:

1. `publish_pause()` writes only to the job summary + log; it no longer takes a notifier.
2. `TelegramNotifier._is_stock_alert()` hard-blocks any message or caption containing an operational
   marker (`scanner paused`, `scanner aborted`, `no alerts were evaluated`, `scan paused`) — even if a
   caller tries.
3. There is no configuration switch to re-enable it.

What still reaches Telegram:

| message | sent? |
|---|---|
| Annotated chart + trade plan per stock setup | ✅ |
| Live breakout / gap-and-go / spring trigger | ✅ |
| Individual EOD setup alerts | ✅ |
| Backtest PDF (manual Stage-3 run) | ✅ |
| Guard pause / no-setups / data outage | ❌ job summary + logs only |

**Stage-1 also no longer re-scans the universe every 15 minutes.** `src/skip_scan.py` gates the EOD
scan to once per trading session:

- a completed post-close scan for today already exists → skip
- still inside the session (before 15:30 IST) → wait for the post-close scan
- otherwise → proceed

Scheduled runs are always allowed, so the settled close is never missed; the setting
`STAGE1_ONCE_PER_SESSION=false` (repository variable) disables the gate if you want a scan per
dispatch.

### 5. Verifying without network access

`scripts/dryrun.py` patches only the network boundary and runs the real detection, scoring, chart,
ledger and PDF code against synthetic data:

```bash
python scripts/dryrun.py            # 23 checks
python scripts/dryrun.py --quick    # skip the Stage-3 PDF build
```

It is the fastest way to confirm a change did not break the pipeline when Yahoo/NSE are
unreachable, and it is what caught the "tripped breadth guard still wipes the watchlist" bug.

### 6. Repeat-alert policy

Stock alerts are sent once per **IST calendar day, symbol, setup (pole start date),
and alert type**, across EOD, intraday discovery, and live scans. Thus the same
pre-breakout setup is not repeated by both intraday and EOD; a different live
trigger or a new setup can still alert the same day, and the setup can alert again
on a later day. If a setup date is missing, matching is conservative: the same
symbol and alert type are suppressed for that day regardless of setup date.

The shared `state/daily_alerts.json` is committed between scans; Actions workflows
are serialized to avoid concurrent deliveries. Existing category ledgers seed the
new ledger on rollout. EOD sends each stock once as a chart (or text) instead of
both a digest and a chart. A failed delivery can be retried; GitHub runner or push
failure after Telegram accepts a message can still cause a repeat because delivery
and ledger persistence are not atomic. Telegram timeout retries can also duplicate
an accepted message. Other ways of running scanners concurrently must be serialized
externally. Legacy cooldown configuration is no longer used for stock alert eligibility.

Dependencies are pinned with `~=` compatible-release bounds so an upstream major version cannot silently
break all three workflows.

---

## Quick Setup (GitHub Secrets & Permissions)

1. Go to **Settings → Secrets and variables → Actions → New repository secret**:
   - **Bot #1 (Primary):** `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   - **Bot #2 (Optional Broadcast):** `TELEGRAM_BOT_TOKEN_2`, `TELEGRAM_CHAT_ID_2`
   - **Bot #3 (Optional Broadcast):** `TELEGRAM_BOT_TOKEN_3`, `TELEGRAM_CHAT_ID_3`
   - All three stages (Stage 1 EOD, Stage 2 Live, Stage 3 Backtest PDF) deliver to every configured bot, and Stage 3B (Gap-Up EMA Pullback Backtest PDF) uses the same bot set. Bot #3 can be added independently of Bot #2, and if `TELEGRAM_BOT_TOKEN_3` is omitted the primary bot token is used for chat #3.
2. Go to **Settings → Actions → General → Workflow permissions** → enable **Read and write permissions**.
3. Run **Stage 1 - NSE Daily EOD Flag Scanner** once from the **Actions** tab to seed `state/coiled_candidates.json`.

---

## Running Locally & Testing

```bash
pip install -r requirements.txt

# 1. Run unit tests (V2.1 gates, Breadth50, Option A Daily-Close SL, multi-bot, dedup,
#    data-integrity, PDF reports, the Stage-3B gap-up pullback engine & gap scanner signals)
python -m unittest discover -s tests -v

# 2. Validate V2.1 Core + Coil on BOROLTD (pre-breakout 13 Nov + live breakout 16 Nov)
python -m src.backtest_validate --symbol BOROLTD --pre-date 2026-11-13 --bo-date 2026-11-16

# 3. Run Stage-1 EOD scan locally (dry-run)
python -m src.run_eod_scan --force --limit 200 --dry-run

# 4. Run Stage-3 Historical Backtest & generate PDF Report (default min-score 66 = V2.1 Grade A & A+)
python -m src.run_backtest --period 2y --limit 500 --min-score 66

# 4b. Run Stage-3B Gap-Up EMA Pullback Backtest & generate PDF Report
#     (rules live in config/settings.yaml -> gap_pullback; no score gate)
#     The report includes a Holding-Period Study page (EMA9 trail vs hold caps
#     vs fixed 5/15/30/50-session holds, IS/OOS scored):
python -m src.run_gap_backtest --period 2y --limit 500

# 4b-ii. Re-run the holding-period study offline on any trades CSV:
python scripts/horizon_study.py --csv output/backtest/gap_pullback_trades_5y_<date>.csv

# 4c. Run Stage-3B Gap EOD scan locally (dry-run: no Telegram, no state writes)
python -m src.run_gap_scan --force --dry-run

# 4d. Run Stage-3B Gap live monitor locally (dry-run)
python -m src.run_gap_live_scan --force --dry-run

# 5. Offline end-to-end dry run (no network needed) — drives Stage 1+2+3 with
#    synthetic OHLCV and asserts 23 invariants. Useful in sandboxes/CI where
#    Yahoo & NSE are unreachable.
python scripts/dryrun.py
```
