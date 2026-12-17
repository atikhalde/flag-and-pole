"""
Stage 3B — Gap-Up EMA9/EMA15 Pullback Historical Backtest Engine (Pure Daily TF).

Mirrors the Stage-3 V2.1 engine's strict zero-look-ahead design, but implements
the user's Gap-Up Pullback strategy rules:

  Rule 1  Daily timeframe only (1d candles).
  Rule 2  GAP DAY: Open > PrevClose * (1 + min_gap_pct/100)          [news/event gap proxy]
                  and <= max_gap_pct (blow-off gaps are exhaustion — v2 gate)
                  v3: gap day must fall on an allowed weekday
                  (allowed_gap_dows, default Mon/Wed — Tue/Thu/Fri gap days
                  are weak on both IS and OOS sides)
  Rule 3          Close > PrevClose * (1 + min_close_gain_pct/100)   [strong same-day close]
  Rule 4  WAIT: next up-to-max_wait_days sessions until Low touches the EMA
                  cluster. v2: require_both_ema_touch=True means the Low must
                  pierce BOTH EMA9 and EMA15 (deep reset); shallow EMA9-only
                  kisses were net-negative out-of-sample.
                  v3: max_wait_days=4 (sessions 6-7 are a dead zone).
  Rule 5  BOUNCE: strong green candle (Close > Open, body >= min_bounce_body_pct)
                  closing ABOVE EMA9 — may be the touch day itself
  Rule 6  ENTRY: filled at the bounce candle's close (condition is confirmed
                  before market close, so no next-day open slippage is assumed)
                  v3: entry price must sit in [min_entry_price, max_entry_price]
                  (default INR 100-2000; the mid-price band validated both
                  sides — penny stocks and thin large-caps are edge-free)
  Rule 7  SL: below the pullback swing low (min Low from the day after the gap
                  through the bounce day) with sl_buffer_pct buffer (0.02%)
                  v4/v5 risk band: min_risk_pct=3.0 rejects entries whose stop
                  sits <3% below entry (the whipsaw zone: 36% win, 49%
                  stopped); max_risk_pct=25 is a tail ceiling for structural
                  outliers (swing low >25% below entry = flash-crash wick —
                  the only trade above it lost -26.98%). Tight caps <=6/8/10%
                  FAIL on the v4 set (worst-side netPF 4.76 -> 2.41/1.94/3.08)
                  while the 25% ceiling lifts it 4.76 -> 5.94.
  Rule 8  TRAIL: stop stays static while every candle closes above EMA9
  Rule 9  BREAK: any candle closing below EMA9 moves the SL to just below that
                  candle's low (same buffer); the trade exits when that SL is hit
  Rule 10 HOLD CAP: time exit at the close of session max_hold_days after entry.
                  v6: max_hold_days=15 (was 60). The holding-period study on the
                  5y v5 set (n=272 complete windows) showed the 15-session cap
                  lifts netPF 6.31 -> 6.67, IS 5.47 -> 5.80, OOS 6.64 -> 7.01,
                  avg net +8.08% -> +8.60%, net%/day +0.581 -> +0.804 and cuts
                  avg hold 13.9 -> 10.7d; paired sign test 83 better / 33 worse
                  (p<0.001), tail-robust.

v2 gate validation (5y full-NSE backtest, 3,375 realized trades, see
GAP_BACKTEST_ANALYSIS.md): gap [5,8)% + wait<=6 + deep touch lifts net PF
from 1.31/1.00 (IS/OOS) to 1.81/2.60 with ~23% of the trade count.

v3 edge gates (validated on the v2 re-simulation, n=1,049 —
GAP_BACKTEST_ANALYSIS.md section 8): gap day in {Mon,Wed} + wait<=4 +
entry in INR [100,2000] lifts the WORST-SIDE net PF from 1.81 to 4.63,
win rate 35.7% -> 57.6%, avg net +2.08% -> +6.44% (IS n85 / OOS n225).

v4 SL floor (validated on the v3 report, n=337 — GAP_BACKTEST_ANALYSIS.md
section 9): min_risk_pct=3.0 drops the <3% whipsaw stops and lifts the
worst-side net PF 4.23 -> 4.92, win rate 54.4% -> 63.8%, avg net
+5.93% -> +7.33% (IS n69 / OOS n191, keeps 84% of trades).

v5 tail ceiling (validated on the v4 report, n=282 — GAP_BACKTEST_ANALYSIS.md
section 10): max_risk_pct=25 rejects structural-outlier stops (the single
trade above it lost -26.98%) and lifts the worst-side net PF 4.76 -> 5.94
with total profit unchanged (+2203% -> +2230%). Tight caps <=6/8/10% fail
(2.41/1.94/3.08) — deep-SL trades are net winners; only the >25% outlier
is broken structure. Gapped-through stops (exit opens below the stop, 19%)
are honest market fills and stay modelled as-is.

Zero-look-ahead guarantees:
  - EMA9/EMA15 are causal (ewm at bar t uses only bars <= t).
  - The entry decision uses only data known at the bounce candle's close.
  - SL / trail checks start on the session AFTER the entry fill (the entry
    bar's low printed before our close fill).
  - Same-candle tie-break is conservative: SL hit is checked BEFORE the
    Rule-9 trail move.

Reporting mirrors Stage 3: Gross + Net-of-0.25%-NSE-Cost KPIs, 10% fixed
allocation & 1% risk-parity equity curves, year-by-year + monthly breakdowns.
"""

from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# Forward-return study horizons (trading sessions after the entry close).
# The Strategy Lab (src/strategy_lab.py) compares fixed-horizon exits against
# the EMA9-trail engine to answer "what is the best holding period?".
FORWARD_HORIZONS: Tuple[int, ...] = (5, 15, 30, 50)
# Hold-cap variants of the strategy itself (trail + stop kept, time exit at N).
HOLD_CAP_HORIZONS: Tuple[int, ...] = (5, 15, 30, 50, 60)


@dataclass
class GapPullbackTrade:
    symbol: str
    company_name: str

    # Setup structure (Rules 2-5)
    gap_date: str
    prev_close: float
    gap_open_pct: float            # Open gap % vs previous close (Rule 2)
    gap_close_pct: float           # Close gain % vs previous close (Rule 3)
    touch_date: str                # First session whose Low reached EMA9/EMA15 (Rule 4)
    touch_ema: str                 # "EMA9" | "EMA15" | "EMA9/EMA15"
    bounce_date: str               # Strong green candle closing above EMA9 (Rule 5)
    wait_days: int                 # Trading sessions from gap day to bounce day

    # Execution (Rule 6) & Initial Stop (Rule 7)
    entry_date: str
    entry_price: float
    swing_low: float               # Pullback swing low (min Low, gap day+1 .. bounce day)
    sl_price: float                # Initial SL = swing_low * (1 - sl_buffer_pct/100), floored to NSE tick
    risk_pct: float                # Initial risk % below entry

    # Trail lifecycle (Rules 8-9)
    ema_break_date: str            # First post-entry candle closing below EMA9 ("-" if never)
    sl_move_date: str              # Last date the SL was re-anchored ("-" if never)
    final_sl_price: float          # SL active at exit
    sl_date: str                   # Exact date the SL was hit ("-" if not hit)

    # Exit
    exit_date: str
    exit_price: float
    outcome: str                   # SL_HIT | EMA_BREAK_EXIT | TIME_EXIT | OPEN

    # Performance
    return_pct: float
    r_multiple: float
    max_gain_pct: float            # MFE % while trade open
    hold_days: int                 # Trading days entry -> exit

    # Horizon study — the SAME signal with a time exit after 5/15/30/50/60 sessions:
    #   fwd_ret_Nd    = close-to-close N sessions after the entry close (buy & hold mark,
    #                   no stop/trail applied — pure signal-horizon return)
    #   capped_ret_Nd = the strategy itself (swing-low SL + EMA9 trail) with
    #                   max_hold_days = N (time exit at the N-th session close)
    # None when the data ends before the horizon can be evaluated.
    fwd_ret_5d: Optional[float] = None
    fwd_ret_15d: Optional[float] = None
    fwd_ret_30d: Optional[float] = None
    fwd_ret_50d: Optional[float] = None
    capped_ret_5d: Optional[float] = None
    capped_ret_15d: Optional[float] = None
    capped_ret_30d: Optional[float] = None
    capped_ret_50d: Optional[float] = None
    capped_ret_60d: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_ema_pairs(
    closes: Any,
    fast_n: int,
    slow_n: int,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Causal EMA pair used by BOTH the backtest and the Stage-3B live scanner
    (src/gap_scanner.py) — value at bar t uses only bars <= t. Keeping the
    calculation in one place guarantees live signals evaluate on exactly the
    same EMA9/EMA15 values the backtest validated.
    """
    close_s = pd.Series(closes)
    ema_fast = close_s.ewm(span=int(fast_n), adjust=False).mean().to_numpy()
    ema_slow = close_s.ewm(span=int(slow_n), adjust=False).mean().to_numpy()
    return ema_fast, ema_slow


def _fmt_dt(ts: Any) -> str:
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


def _floor_tick(price: float) -> float:
    """Floor to the NSE 0.05 tick so a stop stays STRICTLY below its reference level."""
    if not np.isfinite(price) or price <= 0:
        return 0.0
    return math.floor(price * 20.0) / 20.0


def _forward_returns(closes: np.ndarray, entry_idx: int, entry_price: float) -> Dict[str, Optional[float]]:
    """
    Close-to-close return % at each FORWARD_HORIZONS session after the entry
    close (entry fill = Close[entry_idx]; horizon N = Close[entry_idx + N]).
    None when the data ends before the horizon completes. Exploratory only —
    these are buy-and-hold marks, NOT trade outcomes, so they never feed the
    engine's KPI summary or the equity curves.
    """
    n = len(closes)
    out: Dict[str, Optional[float]] = {}
    for h in FORWARD_HORIZONS:
        k = entry_idx + h
        if k < n and entry_price > 0:
            out[f"fwd_ret_{h}d"] = round((float(closes[k]) / entry_price - 1.0) * 100.0, 2)
        else:
            out[f"fwd_ret_{h}d"] = None
    return out


def _capped_returns(
    df: pd.DataFrame,
    entry_idx: int,
    entry_price: float,
    sl_init: float,
    ema9: np.ndarray,
    sl_buffer_pct: float,
) -> Dict[str, Optional[float]]:
    """
    The SAME trade (initial swing-low SL + monotonic EMA9 trail, identical to
    `_simulate_forward` for every bar before the cap) with a forced time exit
    at the close of session N after entry, for N in HOLD_CAP_HORIZONS.

    A horizon that is already closed by the stop/trail before session N
    realizes that exit return; a horizon the data cannot reach (entry too
    close to the end of history) is None so tests never see a truncated mark.
    """
    n = len(df)
    opens = df["Open"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)

    active_sl = float(sl_init)
    out: Dict[str, Optional[float]] = {}
    horizons = sorted(HOLD_CAP_HORIZONS)
    pending = set(horizons)
    stopped_at: Optional[int] = None
    stopped_price = 0.0

    last_needed = max(horizons)
    end_idx = min(n - 1, entry_idx + last_needed)
    for k in range(entry_idx + 1, end_idx + 1):
        o, l, c = opens[k], lows[k], closes[k]
        # stop checks first — identical to _simulate_forward (open gap-through, then SL)
        if o <= active_sl:
            stopped_at, stopped_price = k, float(o)
            break
        if l <= active_sl:
            stopped_at, stopped_price = k, float(active_sl)
            break
        if c < ema9[k]:
            new_sl = _floor_tick(l * (1.0 - sl_buffer_pct / 100.0))
            active_sl = max(active_sl, new_sl)
        # horizons that resolve at this bar's close (only when not stopped)
        for h in list(pending):
            if entry_idx + h == k:
                pending.discard(h)
                if entry_price > 0:
                    out[f"capped_ret_{h}d"] = round((c / entry_price - 1.0) * 100.0, 2)
                else:
                    out[f"capped_ret_{h}d"] = None

    if stopped_at is not None:
        # every horizon >= the stop bar realizes the stop fill
        for h in horizons:
            if (entry_idx + h) >= stopped_at:
                if entry_price > 0:
                    out[f"capped_ret_{h}d"] = round((stopped_price / entry_price - 1.0) * 100.0, 2)
                else:
                    out[f"capped_ret_{h}d"] = None

    for h in horizons:
        out.setdefault(f"capped_ret_{h}d", None)
    return out


def _simulate_forward(
    df: pd.DataFrame,
    entry_idx: int,
    entry_price: float,
    sl_init: float,
    ema9: np.ndarray,
    sl_buffer_pct: float,
    max_hold_days: int,
) -> Optional[Tuple[Dict[str, Any], int]]:
    """
    Walk the trade forward from entry_idx (fill happened at that bar's close).
    Returns (sim_result_dict, exit_bar_idx) — TIME_EXIT / OPEN always close it out.
    """
    n = len(df)
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    dates = df.index

    active_sl = sl_init
    ema_break_date = "-"
    sl_move_date = "-"
    # MFE counts only post-fill bars: the entry bar's High happened before the
    # close fill, so it was never attainable by this trade.
    max_high = entry_price

    last_k = min(n - 1, entry_idx + max_hold_days)
    exit_idx: Optional[int] = None
    exit_price = 0.0
    outcome = ""

    for k in range(entry_idx + 1, last_k + 1):
        o, h, l, c = opens[k], highs[k], lows[k], closes[k]

        if h > max_high:
            max_high = h

        # Rule 7/9 stop — checked FIRST (conservative same-candle tie-break)
        if o <= active_sl:
            exit_idx, exit_price, outcome = k, o, ""
            break
        if l <= active_sl:
            exit_idx, exit_price, outcome = k, float(active_sl), ""
            break

        # Rule 9: candle closes below EMA9 -> re-anchor SL just below that candle
        if c < ema9[k]:
            new_sl = _floor_tick(l * (1.0 - sl_buffer_pct / 100.0))
            active_sl = max(active_sl, new_sl)  # monotonic trail: the stop never widens
            if ema_break_date == "-":
                ema_break_date = _fmt_dt(dates[k])
            sl_move_date = _fmt_dt(dates[k])

    if exit_idx is None:
        exit_idx = last_k
        exit_price = float(closes[last_k])
        # Mirrors Stage 3: hitting the hold cap on the final data bar still counts OPEN
        outcome = "TIME_EXIT" if last_k < n - 1 else "OPEN"

    final_sl = active_sl
    risk_per_share = max(entry_price - sl_init, entry_price * 0.005)  # R floor mirrors Stage 3
    ret_pct = round((exit_price - entry_price) / entry_price * 100.0, 2)
    r_mult = round((exit_price - entry_price) / risk_per_share, 2)
    mfe_pct = round((max_high - entry_price) / entry_price * 100.0, 2)

    # Classify the stop exit
    if outcome == "":
        outcome = "SL_HIT" if ema_break_date == "-" else "EMA_BREAK_EXIT"

    return {
        "exit_idx": exit_idx,
        "exit_price": exit_price,
        "outcome": outcome,
        "final_sl": final_sl,
        "ema_break_date": ema_break_date,
        "sl_move_date": sl_move_date,
        "ret_pct": ret_pct,
        "r_mult": r_mult,
        "mfe_pct": mfe_pct,
    }, exit_idx


def backtest_single_symbol(
    symbol: str,
    company_name: str,
    df: pd.DataFrame,
    cfg: Dict[str, Any],
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    max_hold_days: Optional[int] = None,
) -> List[GapPullbackTrade]:
    """
    Run the zero-look-ahead Gap-Up EMA pullback walk-forward backtest on one stock.
    Returns every trade taken (one at a time per symbol, cooldown until exit).
    """
    g_cfg = cfg.get("gap_pullback", {})
    if not g_cfg:
        logger.warning("config is missing the gap_pullback section — skipping %s", symbol)
        return []

    min_bars = int(g_cfg.get("min_history_bars", 40))
    if df is None or len(df) < min_bars:
        return []

    ema_fast_n = int(g_cfg.get("ema_fast", 9))
    ema_slow_n = int(g_cfg.get("ema_slow", 15))
    min_gap = float(g_cfg.get("min_gap_pct", 5.0))
    max_gap = float(g_cfg.get("max_gap_pct", 8.0))
    min_close_gain = float(g_cfg.get("min_close_gain_pct", 5.0))
    max_wait = max(1, int(g_cfg.get("max_wait_days", 4)))
    require_both = bool(g_cfg.get("require_both_ema_touch", True))
    touch_tol = float(g_cfg.get("ema_touch_tolerance_pct", 0.0)) / 100.0
    min_body = float(g_cfg.get("min_bounce_body_pct", 0.0))
    sl_buffer = float(g_cfg.get("sl_buffer_pct", 0.02))
    min_risk = float(g_cfg.get("min_risk_pct", 3.0))  # v4: SL floor — drops the <3% whipsaw zone
    max_risk = float(g_cfg.get("max_risk_pct", 25.0))  # v5: tail ceiling for structural outliers
    min_entry = float(g_cfg.get("min_entry_price", 100.0))
    max_entry = float(g_cfg.get("max_entry_price", 2000.0))

    # v3: allowed gap-day weekdays. Empty list = every weekday allowed.
    _dow_nums = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
    _dow_cfg = g_cfg.get("allowed_gap_dows", ["Mon", "Wed"])
    allowed_dows = (
        {_dow_nums[str(d)[:3].capitalize()] for d in _dow_cfg if str(d)[:3].capitalize() in _dow_nums}
        if _dow_cfg
        else None
    )
    ema_warmup = max(1, int(g_cfg.get("ema_warmup_bars", 20)))
    hold_cap = int(max_hold_days) if max_hold_days else int(g_cfg.get("max_hold_days", 15))

    # Stage-3 parity: universe price band gate applied to the signal-day close
    u_cfg = cfg.get("universe", {})
    min_price = float(u_cfg.get("min_price", 0.0))
    max_price = float(u_cfg.get("max_price", float("inf")))
    # USER FILTER: gap-day close must be > ₹100 (mirrors detect_gap_day)
    min_signal_price = float(g_cfg.get("min_signal_price", 0.0))

    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    dates = df.index
    n = len(df)

    # Causal EMAs — value at bar t uses only bars <= t (shared with live scanner)
    ema9, ema15 = compute_ema_pairs(closes, ema_fast_n, ema_slow_n)

    start_ts = pd.Timestamp(start_date) if start_date else None
    end_ts = pd.Timestamp(end_date) if end_date else None

    trades: List[GapPullbackTrade] = []
    cooldown_until_idx = -1

    for g in range(max(ema_warmup, 1), n):
        if g <= cooldown_until_idx:
            continue

        bar_ts = pd.Timestamp(dates[g])
        if start_ts is not None and bar_ts < start_ts:
            continue
        if end_ts is not None and bar_ts > end_ts:
            break

        # v3: gap day must fall on an allowed weekday (Mon/Wed by default)
        if allowed_dows is not None and bar_ts.day_of_week not in allowed_dows:
            continue

        prev_c = closes[g - 1]
        if prev_c <= 0:
            continue

        # Rule 2: gap-up open inside the [min_gap, max_gap] band
        gap_pct = (opens[g] / prev_c - 1.0) * 100.0
        if gap_pct < min_gap or gap_pct > max_gap:
            continue

        # Rule 3: strong close >= +5% the same day
        close_pct = (closes[g] / prev_c - 1.0) * 100.0
        if close_pct < min_close_gain:
            continue

        # Stage-3 parity: reject penny / out-of-band prices on the signal day
        if closes[g] < min_price or closes[g] > max_price:
            continue
        # USER FILTER: signal close must be > ₹100 (mirror of detect_gap_day)
        if min_signal_price > 0.0 and closes[g] <= min_signal_price:
            continue

        # Rule 4: wait for the pullback to reach the EMA cluster within the window.
        # v2: require_both_ema_touch -> the Low must pierce BOTH lines (deep reset).
        window_end = min(n - 1, g + max_wait)
        touch_idx: Optional[int] = None
        for j in range(g + 1, window_end + 1):
            hit9 = lows[j] <= ema9[j] * (1.0 + touch_tol)
            hit15 = lows[j] <= ema15[j] * (1.0 + touch_tol)
            if (hit9 and hit15) if require_both else (hit9 or hit15):
                touch_idx = j
                break
        if touch_idx is None:
            continue

        # Rule 5: bounce — strong green candle closing above EMA9 (touch day allowed)
        bounce_idx: Optional[int] = None
        for j in range(touch_idx, window_end + 1):
            o_j = opens[j]
            if o_j <= 0:
                continue
            body_pct = (closes[j] - o_j) / o_j * 100.0
            if closes[j] > o_j and body_pct >= min_body and closes[j] > ema9[j]:
                bounce_idx = j
                break
        if bounce_idx is None:
            continue

        # Rule 6: entry at the bounce candle's close (confirmed before market close)
        entry_price = float(closes[bounce_idx])
        if entry_price <= 0:
            continue
        # v3: entry price band (0 disables the respective side)
        if min_entry > 0.0 and entry_price < min_entry:
            continue
        if max_entry > 0.0 and entry_price > max_entry:
            continue

        # Rule 7: pullback swing low = min Low from the day after the gap through the bounce
        swing_low = float(np.min(lows[g + 1 : bounce_idx + 1]))
        sl_init = _floor_tick(swing_low * (1.0 - sl_buffer / 100.0))
        if sl_init <= 0 or entry_price <= sl_init:
            continue  # defensive: never open a trade without positive initial risk

        # Optional v2 risk band (0 = off): entry -> initial SL distance
        risk_pct = (entry_price - sl_init) / entry_price * 100.0
        if min_risk > 0.0 and risk_pct < min_risk:
            continue
        if max_risk > 0.0 and risk_pct > max_risk:
            continue

        sim, exit_idx = _simulate_forward(
            df=df,
            entry_idx=bounce_idx,
            entry_price=entry_price,
            sl_init=sl_init,
            ema9=ema9,
            sl_buffer_pct=sl_buffer,
            max_hold_days=hold_cap,
        )
        if sim is None:
            continue

        # Which EMA(s) did the pullback touch?
        e9_hit = lows[touch_idx] <= ema9[touch_idx] * (1.0 + touch_tol)
        e15_hit = lows[touch_idx] <= ema15[touch_idx] * (1.0 + touch_tol)
        touch_ema = (
            "EMA9/EMA15" if (e9_hit and e15_hit) else ("EMA9" if e9_hit else "EMA15")
        )

        fwd = _forward_returns(closes, bounce_idx, entry_price)
        capped = _capped_returns(
            df=df,
            entry_idx=bounce_idx,
            entry_price=entry_price,
            sl_init=sl_init,
            ema9=ema9,
            sl_buffer_pct=sl_buffer,
        )

        trade = GapPullbackTrade(
            symbol=symbol,
            company_name=company_name,
            gap_date=_fmt_dt(dates[g]),
            prev_close=round(prev_c, 2),
            gap_open_pct=round(gap_pct, 2),
            gap_close_pct=round(close_pct, 2),
            touch_date=_fmt_dt(dates[touch_idx]),
            touch_ema=touch_ema,
            bounce_date=_fmt_dt(dates[bounce_idx]),
            wait_days=int(bounce_idx - g),
            entry_date=_fmt_dt(dates[bounce_idx]),
            entry_price=round(entry_price, 2),
            swing_low=round(swing_low, 2),
            sl_price=round(sl_init, 2),
            risk_pct=round(risk_pct, 2),
            ema_break_date=sim["ema_break_date"],
            sl_move_date=sim["sl_move_date"],
            final_sl_price=round(float(sim["final_sl"]), 2),
            sl_date=_fmt_dt(dates[sim["exit_idx"]]) if sim["outcome"] in ("SL_HIT", "EMA_BREAK_EXIT") else "-",
            exit_date=_fmt_dt(dates[sim["exit_idx"]]),
            exit_price=round(float(sim["exit_price"]), 2),
            outcome=str(sim["outcome"]),
            return_pct=float(sim["ret_pct"]),
            r_multiple=float(sim["r_mult"]),
            max_gain_pct=float(sim["mfe_pct"]),
            hold_days=int(sim["exit_idx"] - bounce_idx),
            fwd_ret_5d=fwd["fwd_ret_5d"],
            fwd_ret_15d=fwd["fwd_ret_15d"],
            fwd_ret_30d=fwd["fwd_ret_30d"],
            fwd_ret_50d=fwd["fwd_ret_50d"],
            capped_ret_5d=capped["capped_ret_5d"],
            capped_ret_15d=capped["capped_ret_15d"],
            capped_ret_30d=capped["capped_ret_30d"],
            capped_ret_50d=capped["capped_ret_50d"],
            capped_ret_60d=capped["capped_ret_60d"],
        )
        trades.append(trade)
        cooldown_until_idx = exit_idx  # one trade at a time per symbol

    return trades


def compute_gap_summary(
    trades: List[GapPullbackTrade],
    round_trip_cost_pct: float = 0.25,
) -> Dict[str, Any]:
    """
    Aggregate portfolio-level KPIs (Gross + Net of realistic NSE transaction costs),
    outcome mix, profit factor, yearly & monthly breakdowns, and equity curves.
    """
    total = len(trades)
    if total == 0:
        return {
            "total_trades": 0,
            "closed_trades": 0,
            "open_trades": 0,
            "sl_hits": 0,
            "ema_break_exits": 0,
            "time_exits": 0,
            "win_rate_pct": 0.0,
            "sl_rate_pct": 0.0,
            "ema_break_rate_pct": 0.0,
            "time_exit_rate_pct": 0.0,
            "avg_return_pct": 0.0,
            "median_return_pct": 0.0,
            "avg_r_multiple": 0.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "profit_factor": 0.0,
            "avg_mfe_pct": 0.0,
            "gapped_exits": 0,
            "gapped_pct": 0.0,
            "mfe10_touched": 0,
            "mfe10_kept": 0,
            "avg_hold_days": 0.0,
            "avg_wait_days": 0.0,
            "max_drawdown_pct": 0.0,
            "final_equity_1l": 100000.0,
            "net_compounded_pct": 0.0,
            "cost_pct_assumed": round_trip_cost_pct,
            "net_avg_return_pct": 0.0,
            "net_profit_factor": 0.0,
            "net_final_equity_1l": 100000.0,
            "net_after_cost_compounded_pct": 0.0,
            "net_max_drawdown_pct": 0.0,
            "risk_parity_equity_1l": 100000.0,
            "risk_parity_max_dd_pct": 0.0,
            "by_year": {},
            "by_month": {},
            "equity_curve": [],
        }

    ordered = sorted(trades, key=lambda x: (x.entry_date, x.symbol))

    rets = np.array([t.return_pct for t in ordered], dtype=float)
    net_rets = rets - float(round_trip_cost_pct)
    rs = np.array([t.r_multiple for t in ordered], dtype=float)
    mfes = np.array([t.max_gain_pct for t in ordered], dtype=float)
    holds = np.array([t.hold_days for t in ordered], dtype=float)
    waits = np.array([t.wait_days for t in ordered], dtype=float)

    # Report-transparency stats (audit 2026-12): exits that opened below the
    # active stop (gap-through) and the +10% mark-up bookkeeping.
    gapped = sum(1 for t in ordered if t.exit_price < t.final_sl_price - 1e-9)
    mfe10_touched = int(np.sum(mfes >= 10.0))
    mfe10_kept = int(np.sum((mfes >= 10.0) & (rets >= 10.0)))

    sl_hits = sum(1 for t in ordered if t.outcome == "SL_HIT")
    ema_breaks = sum(1 for t in ordered if t.outcome == "EMA_BREAK_EXIT")
    time_exits = sum(1 for t in ordered if t.outcome == "TIME_EXIT")
    open_cnt = sum(1 for t in ordered if t.outcome == "OPEN")
    closed_cnt = total - open_cnt

    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    win_rate = (len(wins) / total) * 100.0

    gross_profit = float(np.sum(wins)) if len(wins) else 0.0
    gross_loss = float(abs(np.sum(losses))) if len(losses) else 0.0
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.9 if gross_profit > 0 else 0.0)

    net_wins = net_rets[net_rets > 0]
    net_losses = net_rets[net_rets <= 0]
    net_gp = float(np.sum(net_wins)) if len(net_wins) else 0.0
    net_gl = float(abs(np.sum(net_losses))) if len(net_losses) else 0.0
    net_pf = round(net_gp / net_gl, 2) if net_gl > 0 else (99.9 if net_gp > 0 else 0.0)

    # 1. Fixed 10% allocation equity curves (Gross & Net of 0.25% NSE round-trip costs)
    equity = 100000.0
    peak = equity
    max_dd = 0.0
    net_eq = 100000.0
    net_pk = net_eq
    net_mdd = 0.0
    # 2. 1% Risk-Parity equity curve (capped at 25% max single position)
    rp_eq = 100000.0
    rp_pk = rp_eq
    rp_mdd = 0.0

    eq_curve: List[Tuple[str, float, float]] = []
    for t, nr in zip(ordered, net_rets):
        equity *= (1.0 + 0.10 * (t.return_pct / 100.0))
        peak = max(peak, equity)
        dd = (equity / peak - 1.0) * 100.0
        max_dd = min(max_dd, dd)
        eq_curve.append((t.exit_date, round(equity, 2), round(dd, 2)))

        net_eq *= (1.0 + 0.10 * (float(nr) / 100.0))
        net_pk = max(net_pk, net_eq)
        net_mdd = min(net_mdd, (net_eq / net_pk - 1.0) * 100.0)

        risk_frac = max(t.risk_pct / 100.0, 0.01)
        rp_alloc = min(0.25, 0.01 / risk_frac)
        rp_eq *= (1.0 + rp_alloc * (t.return_pct / 100.0))
        rp_pk = max(rp_pk, rp_eq)
        rp_mdd = min(rp_mdd, (rp_eq / rp_pk - 1.0) * 100.0)

    # Breakdown by Entry Year (YYYY)
    by_year: Dict[str, Dict[str, Any]] = {}
    for t in ordered:
        yr = t.entry_date[:4]
        by_year.setdefault(yr, {"rets": [], "wins": 0})
        by_year[yr]["rets"].append(t.return_pct)
        if t.return_pct > 0:
            by_year[yr]["wins"] += 1
    by_year_clean: Dict[str, Dict[str, Any]] = {}
    for yr in sorted(by_year.keys()):
        arr = np.array(by_year[yr]["rets"], dtype=float)
        gp = float(np.sum(arr[arr > 0]))
        gl = float(abs(np.sum(arr[arr <= 0])))
        by_year_clean[yr] = {
            "count": int(len(arr)),
            "win_rate_pct": round(float(np.mean(arr > 0) * 100.0), 1),
            "avg_return_pct": round(float(np.mean(arr)), 2),
            "profit_factor": round(gp / gl, 2) if gl > 0 else 99.9,
        }

    # Breakdown by Entry Month (YYYY-MM)
    by_month: Dict[str, Dict[str, Any]] = {}
    for t in ordered:
        ym = t.entry_date[:7]
        by_month.setdefault(ym, {"count": 0, "sum_ret": 0.0, "wins": 0})
        by_month[ym]["count"] += 1
        by_month[ym]["sum_ret"] += t.return_pct
        if t.return_pct > 0:
            by_month[ym]["wins"] += 1
    for ym, d in by_month.items():
        d["avg_return_pct"] = round(d["sum_ret"] / d["count"], 2)
        d["win_rate_pct"] = round(d["wins"] / d["count"] * 100.0, 1)

    return {
        "total_trades": total,
        "closed_trades": closed_cnt,
        "open_trades": open_cnt,
        "sl_hits": sl_hits,
        "ema_break_exits": ema_breaks,
        "time_exits": time_exits,
        "win_rate_pct": round(win_rate, 1),
        "sl_rate_pct": round(sl_hits / total * 100.0, 1),
        "ema_break_rate_pct": round(ema_breaks / total * 100.0, 1),
        "time_exit_rate_pct": round(time_exits / total * 100.0, 1),
        "avg_return_pct": round(float(np.mean(rets)), 2),
        "median_return_pct": round(float(np.median(rets)), 2),
        "avg_r_multiple": round(float(np.mean(rs)), 2),
        "avg_win_pct": round(float(np.mean(wins)), 2) if len(wins) else 0.0,
        "avg_loss_pct": round(float(np.mean(losses)), 2) if len(losses) else 0.0,
        "profit_factor": profit_factor,
        "avg_mfe_pct": round(float(np.mean(mfes)), 2),
        "gapped_exits": int(gapped),
        "gapped_pct": round(gapped / total * 100.0, 1) if total else 0.0,
        "mfe10_touched": mfe10_touched,
        "mfe10_kept": mfe10_kept,
        "avg_hold_days": round(float(np.mean(holds)), 1),
        "avg_wait_days": round(float(np.mean(waits)), 1),
        "max_drawdown_pct": round(max_dd, 2),
        "final_equity_1l": round(equity, 2),
        "net_compounded_pct": round((equity / 100000.0 - 1.0) * 100.0, 2),
        "cost_pct_assumed": round(float(round_trip_cost_pct), 2),
        "net_avg_return_pct": round(float(np.mean(net_rets)), 2),
        "net_profit_factor": net_pf,
        "net_final_equity_1l": round(net_eq, 2),
        "net_after_cost_compounded_pct": round((net_eq / 100000.0 - 1.0) * 100.0, 2),
        "net_max_drawdown_pct": round(net_mdd, 2),
        "risk_parity_equity_1l": round(rp_eq, 2),
        "risk_parity_max_dd_pct": round(rp_mdd, 2),
        "by_year": by_year_clean,
        "by_month": dict(sorted(by_month.items())),
        "equity_curve": eq_curve,
    }
