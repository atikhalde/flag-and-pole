"""Fixed-horizon returns + TP-ladder simulation for Stage-3B gap trades.

Pure functions only (no I/O, no network) so unit tests can drive them with
synthetic frames. Two measurement layers sit ON TOP of the actual engine
result without modifying it:

1. horizon_returns  — close at entry+T sessions vs entry price for
   T in {3, 5, 15, 30, 50} (None = censored: data ended before T).
2. walk_ladder      — hypothetical Stage-3 TP ladder overlay
   (TP1 +4.5% book 45% -> SL to breakeven, TP2 +10% book 30% -> SL to
   TP1, TP3 +18% ride the final 25%) combined with the gap strategy's
   monotonic EMA9 trail. Same conservative conventions as the engine's
   `_simulate_forward`: SL checked first every candle (open <= SL fills at
   the open — gap-through), TP limit fills at the level, trail never
   widens, 60-session cap -> TIME_EXIT / OPEN on the final data bar.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.gap_backtester import _floor_tick

HORIZONS: Tuple[int, ...] = (3, 5, 15, 30, 50)


def horizon_returns(
    df: pd.DataFrame,
    entry_idx: int,
    entry_price: float,
    horizons: Tuple[int, ...] = HORIZONS,
) -> Dict[int, Optional[float]]:
    """Close-to-entry return % at entry+T sessions; None when censored."""
    if entry_price <= 0:
        return {T: None for T in horizons}
    closes = df["Close"].to_numpy(dtype=float)
    n = len(closes)
    out: Dict[int, Optional[float]] = {}
    for T in horizons:
        j = entry_idx + T
        out[T] = round((closes[j] / entry_price - 1.0) * 100.0, 2) if j < n else None
    return out


def walk_ladder(
    df: pd.DataFrame,
    ema9: np.ndarray,
    entry_idx: int,
    entry_price: float,
    sl_init: float,
    tp1_pct: float = 4.5,
    tp2_pct: float = 10.0,
    tp3_pct: float = 18.0,
    sl_buffer_pct: float = 0.02,
    max_hold_days: int = 60,
    book1: float = 0.45,
    book2: float = 0.30,
) -> Dict[str, Any]:
    """Walk the trade forward with the TP ladder + EMA9 trail overlay.

    Returns TP-touch flags and the ladder's own exit/return/R so the ladder
    can be compared against the engine's actual no-TP outcome on the same
    trade. Fills are conservative: a limit TP fills AT its level even if the
    candle gapped above it; when one candle spans SL and a TP, the stop wins.
    """
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    dates = df.index
    n = len(df)

    tp1 = entry_price * (1.0 + tp1_pct / 100.0)
    tp2 = entry_price * (1.0 + tp2_pct / 100.0)
    tp3 = entry_price * (1.0 + tp3_pct / 100.0)

    active_sl = float(sl_init)
    frac = 1.0                 # fraction of the position still riding
    booked_ret = 0.0           # weight * return% already locked in
    tp1_hit = tp2_hit = tp3_hit = False

    last_k = min(n - 1, entry_idx + max_hold_days)
    exit_idx: Optional[int] = None
    exit_price = 0.0
    outcome = ""

    for k in range(entry_idx + 1, last_k + 1):
        o, h, l, c = opens[k], highs[k], lows[k], closes[k]

        # Engine convention: stop checked FIRST (conservative tie-break)
        if o <= active_sl:
            exit_idx, exit_price, outcome = k, o, ""
            break
        if l <= active_sl:
            exit_idx, exit_price, outcome = k, float(active_sl), ""
            break

        # TP ladder (limit fills at the level; only on the still-riding part)
        if frac > 0.0 and not tp1_hit and h >= tp1:
            w = min(book1, frac)
            booked_ret += w * (tp1 / entry_price - 1.0) * 100.0
            frac -= w
            tp1_hit = True
            active_sl = max(active_sl, entry_price)      # book -> breakeven
        if frac > 0.0 and tp1_hit and not tp2_hit and h >= tp2:
            w = min(book2, frac)
            booked_ret += w * (tp2 / entry_price - 1.0) * 100.0
            frac -= w
            tp2_hit = True
            active_sl = max(active_sl, tp1)              # trail -> TP1
        if tp2_hit and not tp3_hit and h >= tp3:
            tp3_hit = True                               # target reached (ride)

        # Gap strategy's monotonic EMA9 trail on the remainder
        if c < ema9[k]:
            new_sl = _floor_tick(l * (1.0 - sl_buffer_pct / 100.0))
            active_sl = max(active_sl, new_sl)

    if exit_idx is None:
        exit_idx = last_k
        exit_price = float(closes[last_k])
        outcome = "TIME_EXIT" if last_k < n - 1 else "OPEN"

    remaining_ret = (exit_price / entry_price - 1.0) * 100.0 if exit_price > 0 else 0.0
    total_ret = booked_ret + frac * remaining_ret
    risk_per_share = max(entry_price - float(sl_init), entry_price * 0.005)
    ladder_r = (total_ret / 100.0 * entry_price) / risk_per_share

    return {
        "tp1_hit": tp1_hit,
        "tp2_hit": tp2_hit,
        "tp3_hit": tp3_hit,
        "ladder_ret_pct": round(total_ret, 2),
        "ladder_r": round(ladder_r, 2),
        "ladder_exit_date": pd.Timestamp(dates[exit_idx]).strftime("%Y-%m-%d"),
        "ladder_exit_price": round(exit_price, 2),
        "ladder_outcome": outcome or ("SL_HIT" if not tp1_hit and not tp2_hit else "PARTIAL_EXIT"),
        "ladder_hold_days": int(exit_idx - entry_idx),
        "ladder_frac_ridden": round(frac, 2),
        "ladder_touched_tp": int(tp1_hit) + int(tp2_hit) + int(tp3_hit),
    }


def walk_time_ladder(
    df: pd.DataFrame,
    ema9: np.ndarray,
    entry_idx: int,
    entry_price: float,
    sl_init: float,
    book_days: Tuple[int, ...] = (3, 5, 15),
    book_fracs: Tuple[float, ...] = (0.45, 0.30, 0.25),
    sl_buffer_pct: float = 0.02,
) -> Dict[str, Any]:
    """TP ladder with TIME triggers instead of price targets.

    Stage-3 structure, day-based: book 45% at the close of entry+3, book
    30% at the close of entry+5, flatten the final 25% at the close of
    entry+15. Same conservative conventions as `walk_ladder` and the
    engine's `_simulate_forward`: the stop is checked FIRST every session
    (open <= SL fills at the open — gap-through; a stop hit on a book day
    wins and no book happens), after the first book the stop ratchets to
    breakeven, and the monotonic EMA9 trail (floor-tick) runs on the
    remainder the whole time.
    """
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    dates = df.index
    n = len(df)

    active_sl = float(sl_init)
    frac = 1.0
    booked_ret = 0.0
    b1_hit = b2_hit = b3_hit = False
    last_day = max(book_days)
    last_k = min(n - 1, entry_idx + last_day)

    exit_idx: Optional[int] = None
    exit_price = 0.0
    outcome = ""

    for k in range(entry_idx + 1, last_k + 1):
        o, h, l, c = opens[k], highs[k], lows[k], closes[k]

        # Engine convention: stop checked FIRST (conservative tie-break)
        if o <= active_sl:
            exit_idx, exit_price, outcome = k, o, ""
            break
        if l <= active_sl:
            exit_idx, exit_price, outcome = k, float(active_sl), ""
            break

        # Time books at the close of each stage day (position still open)
        day = k - entry_idx
        if day == book_days[0] and frac > 0.0 and not b1_hit:
            w = min(book_fracs[0], frac)
            booked_ret += w * (c / entry_price - 1.0) * 100.0
            frac -= w
            b1_hit = True
            active_sl = max(active_sl, entry_price)      # book -> breakeven
        elif day == book_days[1] and frac > 0.0 and not b2_hit:
            w = min(book_fracs[1], frac)
            booked_ret += w * (c / entry_price - 1.0) * 100.0
            frac -= w
            b2_hit = True
        elif day == book_days[2] and frac > 0.0 and not b3_hit:
            w = min(book_fracs[2], frac)
            booked_ret += w * (c / entry_price - 1.0) * 100.0
            frac -= w
            b3_hit = True
            exit_idx, exit_price, outcome = k, float(c), "TIME_EXIT"
            break

        # Gap strategy's monotonic EMA9 trail on the remainder
        if c < ema9[k]:
            new_sl = _floor_tick(l * (1.0 - sl_buffer_pct / 100.0))
            active_sl = max(active_sl, new_sl)

    if exit_idx is None:
        exit_idx = last_k
        exit_price = float(closes[last_k])
        outcome = "TIME_EXIT" if last_k < n - 1 else "OPEN"

    remaining_ret = (exit_price / entry_price - 1.0) * 100.0 if exit_price > 0 else 0.0
    total_ret = booked_ret + frac * remaining_ret
    risk_per_share = max(entry_price - float(sl_init), entry_price * 0.005)
    tl_r = (total_ret / 100.0 * entry_price) / risk_per_share

    return {
        "tl_tp1_hit": b1_hit,          # booked at day 3
        "tl_tp2_hit": b2_hit,          # booked at day 5
        "tl_tp3_hit": b3_hit,          # flattened at day 15
        "tl_ret_pct": round(total_ret, 2),
        "tl_r": round(tl_r, 2),
        "tl_exit_date": pd.Timestamp(dates[exit_idx]).strftime("%Y-%m-%d"),
        "tl_exit_price": round(exit_price, 2),
        "tl_outcome": outcome or ("SL_HIT" if not b1_hit and not b2_hit else "PARTIAL_EXIT"),
        "tl_hold_days": int(exit_idx - entry_idx),
        "tl_frac_ridden": round(frac, 2),
    }


def time_overlay_return(
    trade: Dict[str, Any],
    df: pd.DataFrame,
    book_days: Tuple[int, ...] = (3, 5, 15),
    book_fracs: Tuple[float, ...] = (0.45, 0.30, 0.25),
) -> Optional[Dict[str, Any]]:
    """Exact overlay of the time books on the ACTUAL engine exit path.

    The engine's management (SL + EMA9 trail) is untouched — selling a
    slice at a book day does not change the path of the remainder — so the
    overlay is arithmetic, not a re-simulation:

      * engine exits during session s: no book happens at close of s
        (the position is already gone), books only for days d < s;
      * engine still holding past day 15: the remainder flattens at the
        day-15 close (the later engine exit is irrelevant);
      * OPEN / unresolvable rows -> None.

    Returns gross return components (cost applied once at aggregation),
    mirroring how `return_pct` and `ladder_ret_pct` are gross.
    """
    if trade.get("outcome") == "OPEN":
        return None
    try:
        entry_idx = int(df.index.get_loc(pd.Timestamp(trade["entry_date"])))
        exit_idx = int(df.index.get_loc(pd.Timestamp(trade["exit_date"])))
    except (KeyError, TypeError, ValueError):
        return None
    closes = df["Close"].to_numpy(dtype=float)
    n = len(closes)
    entry_price = float(trade["entry_price"])
    if entry_price <= 0 or exit_idx <= entry_idx:
        return None

    exit_session = exit_idx - entry_idx
    acc = 0.0
    books = 0
    final_day = 0
    for d, f in zip(book_days, book_fracs):
        if exit_session > d:
            j = entry_idx + d
            if j >= n:
                return None                       # censored before book day
            acc += f * (closes[j] / entry_price - 1.0) * 100.0
            books += 1
            final_day = d
    remainder = 1.0 - sum(book_fracs[:books])
    if remainder > 1e-9:
        if exit_session > book_days[-1]:
            j = entry_idx + book_days[-1]
            if j >= n:
                return None
            px = float(closes[j])
            final_day = book_days[-1]
        else:
            px = float(trade["exit_price"])
        acc += remainder * (px / entry_price - 1.0) * 100.0
    return {
        "ov_ret_pct": round(acc, 2),
        "ov_books": books,
        "ov_final_day": final_day,
    }


def walk_gate_ratchet(
    df: pd.DataFrame,
    ema9: np.ndarray,
    entry_idx: int,
    entry_price: float,
    sl_init: float,
    sl_buffer_pct: float = 0.02,
    gate_r: Optional[float] = 1.0,
    floors: Tuple[Tuple[int, float], ...] = ((4, 0.0), (8, 1.0), (14, 2.0), (22, 3.0)),
    max_hold_days: int = 0,
    chand_k: float = 0.0,
    pct_keep: Optional[float] = None,
) -> Dict[str, Any]:
    """Configurable stop-stack walk: swing stop + optional chandelier +
    optional ratchet floors + optional day-3 gate + optional hold cap.

    Components (every stop component is monotonic — the stack only ever
    takes the max, so nothing ever steps down):

      * swing stop (always): initial swing SL with the engine's monotonic
        EMA9 re-anchor, stop-first candle checks (open <= SL fills at the
        open — conservative tie-break), identical to `_simulate_forward`.
      * chandelier (chand_k > 0): at the start of each session the stop is
        raised to (running max high through the PREVIOUS session) -
        chand_k * R. R = entry - initial SL (engine risk floor mirrored).
        This is the MFE-capture component: it ratchets the stop with the
        trade's own peak instead of waiting for an EMA9 pullback.
      * pct_keep (not None): %-of-peak give-back cap — at the start of each
        session the stop is raised to entry + pct_keep * (prior peak gain),
        so at most (1 - pct_keep) of the gain seen so far can be given back
        (monotonic via max with the rest of the stack; same arming timing
        as the chandelier).
      * floors (non-empty): calendar ratchets arming at the start of their
        day — e.g. ((4,0),(8,1),(14,2),(22,3)) = BE d4, +1R d8, +2R d14,
        +3R d22 (tier 0 = BE = entry + 0*R).
      * gate (gate_r not None): on the day-3 close, price >= entry +
        gate_r * R keeps the position, else sell everything at that close.
      * cap (max_hold_days > 0): forced exit at the close of session N;
        0 = ride until a stop tier or the data end (OPEN).

    MFE (max_gain_pct) is tracked engine-style: the running max high
    includes the current session's high before the stop check, counting
    only post-fill bars.
    """
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    dates = df.index
    n = len(df)

    risk = max(entry_price - float(sl_init), entry_price * 0.005)
    active_sl = float(sl_init)
    max_high = entry_price            # MFE base: entry fill, post-fill bars only
    ema_break = False
    gate = "not_reached" if gate_r is not None else "skipped"
    max_floor_tier = 0.0

    last_k = min(n - 1, entry_idx + max_hold_days) if max_hold_days > 0 else n - 1
    exit_idx: Optional[int] = None
    exit_price = 0.0
    outcome = ""

    for k in range(entry_idx + 1, last_k + 1):
        o, h, l, c = opens[k], highs[k], lows[k], closes[k]
        day = k - entry_idx

        # Chandelier arms at the start of the session from the PRIOR bars'
        # peak (today's high cannot protect today's own stop check).
        if chand_k > 0.0:
            active_sl = max(active_sl, max_high - chand_k * risk)

        # %-of-peak give-back cap, armed from the PRIOR bars' peak (same
        # timing as the chandelier; today's own high cannot raise today's
        # stop before the stop check).
        if pct_keep is not None and max_high > entry_price:
            active_sl = max(
                active_sl,
                entry_price + pct_keep * (max_high - entry_price),
            )

        # Ratchet floors arm AT THE START of their day (BE from d4 governs
        # d4's own stop check); only ever step up.
        tier = 0.0
        for start_day, t in floors:
            if day >= start_day:
                tier = t
        if floors and day >= floors[0][0]:
            floor_price = entry_price + tier * risk
            if floor_price > active_sl:
                active_sl = floor_price
            max_floor_tier = max(max_floor_tier, tier)

        # MFE includes the current session's high (engine order), post-fill
        if h > max_high:
            max_high = h

        # Stop checked FIRST (conservative same-candle tie-break)
        if o <= active_sl:
            exit_idx, exit_price = k, o
            break
        if l <= active_sl:
            exit_idx, exit_price = k, float(active_sl)
            break

        # Engine swing re-anchor: close below EMA9 -> SL just under that candle
        if c < ema9[k]:
            active_sl = max(active_sl, _floor_tick(l * (1.0 - sl_buffer_pct / 100.0)))
            ema_break = True

        # Day-3 gate at the close (only if still holding after the stop check)
        if gate_r is not None and day == 3:
            if c >= entry_price + gate_r * risk:
                gate = "pass"
            else:
                exit_idx, exit_price, outcome, gate = k, float(c), "GATE_EXIT", "fail"
                break

    if exit_idx is None:
        exit_idx = last_k
        exit_price = float(closes[last_k])
        outcome = "TIME_EXIT" if last_k < n - 1 else "OPEN"
        if gate_r is not None and gate == "not_reached" and (last_k - entry_idx) >= 3:
            gate = "pass"  # data ended after a passing gate day

    if outcome == "":
        outcome = "SL_HIT" if not ema_break else "EMA_BREAK_EXIT"

    ret_pct = round((exit_price - entry_price) / entry_price * 100.0, 2)
    r_mult = round((exit_price - entry_price) / risk, 2)
    mfe_pct = round((max_high - entry_price) / entry_price * 100.0, 2)
    return {
        "gr_ret_pct": ret_pct,
        "gr_r": r_mult,
        "gr_mfe_pct": mfe_pct,
        "gr_exit_date": pd.Timestamp(dates[exit_idx]).strftime("%Y-%m-%d"),
        "gr_exit_price": round(exit_price, 2),
        "gr_outcome": outcome,
        "gr_gate": gate,
        "gr_hold_days": int(exit_idx - entry_idx),
        "gr_max_floor_tier": max_floor_tier,
        "gr_ema_break": ema_break,
    }


def enrich_trade(
    trade: Dict[str, Any],
    df: pd.DataFrame,
    ema9: np.ndarray,
    tp_pct: Tuple[float, float, float],
    sl_buffer_pct: float,
    max_hold_days: int,
    horizons: Tuple[int, ...] = HORIZONS,
) -> Dict[str, Any]:
    """Attach horizon returns + price/time ladder outcomes to one trade row.

    Returns the enriched row; adds `enrich_ok: False` when the entry bar is
    missing from the frame (should not happen with a shared fetch).
    """
    row = dict(trade)
    try:
        entry_idx = int(df.index.get_loc(pd.Timestamp(trade["entry_date"])))
    except (KeyError, TypeError, ValueError):
        row["enrich_ok"] = False
        return row

    row["enrich_ok"] = True
    row["gap_dow"] = pd.Timestamp(trade["gap_date"]).day_name()[:3]
    h = horizon_returns(df, entry_idx, float(trade["entry_price"]), horizons)
    for T, v in h.items():
        row[f"ret_{T}d"] = v

    lad = walk_ladder(
        df=df,
        ema9=ema9,
        entry_idx=entry_idx,
        entry_price=float(trade["entry_price"]),
        sl_init=float(trade["sl_price"]),
        tp1_pct=tp_pct[0],
        tp2_pct=tp_pct[1],
        tp3_pct=tp_pct[2],
        sl_buffer_pct=sl_buffer_pct,
        max_hold_days=max_hold_days,
    )
    row.update(lad)

    tl = walk_time_ladder(
        df=df,
        ema9=ema9,
        entry_idx=entry_idx,
        entry_price=float(trade["entry_price"]),
        sl_init=float(trade["sl_price"]),
        sl_buffer_pct=sl_buffer_pct,
    )
    row.update(tl)

    ov = time_overlay_return(trade, df)
    row["ov_ret_pct"] = None if ov is None else ov["ov_ret_pct"]
    row["ov_books"] = None if ov is None else ov["ov_books"]
    row["ov_final_day"] = None if ov is None else ov["ov_final_day"]

    # Day-3 gate + ratchet trail: as specified (no cap) and with the v6 cap
    gr = walk_gate_ratchet(
        df=df, ema9=ema9, entry_idx=entry_idx,
        entry_price=float(trade["entry_price"]), sl_init=float(trade["sl_price"]),
        sl_buffer_pct=sl_buffer_pct, max_hold_days=0,
    )
    row.update(gr)
    gc = walk_gate_ratchet(
        df=df, ema9=ema9, entry_idx=entry_idx,
        entry_price=float(trade["entry_price"]), sl_init=float(trade["sl_price"]),
        sl_buffer_pct=sl_buffer_pct, max_hold_days=max_hold_days,
    )
    for key, val in gc.items():
        row[key.replace("gr_", "gc_", 1)] = val
    return row


def aggregate_horizons(
    rows: List[Dict[str, Any]],
    horizons: Tuple[int, ...] = HORIZONS,
) -> Dict[str, Dict[str, Any]]:
    """Per-horizon stats over enriched rows (censored rows dropped per T)."""
    out: Dict[str, Dict[str, Any]] = {}
    for T in horizons:
        key = f"ret_{T}d"
        vals = [r[key] for r in rows if r.get(key) is not None]
        n_cens = sum(1 for r in rows if r.get(key) is None)
        if not vals:
            out[str(T)] = {"n": 0, "censored": n_cens}
            continue
        arr = np.asarray(vals, dtype=float)
        closed = [r for r in rows if r.get(key) is not None and r.get("outcome") != "OPEN"]
        beating = sum(
            1 for r in closed if float(r[key]) > float(r.get("return_pct", 0.0))
        )
        # Gross/net profit factor + avg R of the fixed-T exit (same cost model
        # as the engine: flat round-trip per trade).
        gains = float(arr[arr > 0].sum())
        losses = float(-arr[arr < 0].sum())
        pf_gross = round(gains / losses, 2) if losses > 0 else None
        net = arr - 0.25
        n_gains = float(net[net > 0].sum())
        n_losses = float(-net[net < 0].sum())
        pf_net = round(n_gains / n_losses, 2) if n_losses > 0 else None
        r_vals = [
            float(r[key]) / float(r["risk_pct"])
            for r in closed
            if float(r.get("risk_pct") or 0) > 0
        ]
        out[str(T)] = {
            "n": len(vals),
            "censored": n_cens,
            "avg_pct": round(float(arr.mean()), 2),
            "median_pct": round(float(np.median(arr)), 2),
            "p25": round(float(np.percentile(arr, 25)), 2),
            "p75": round(float(np.percentile(arr, 75)), 2),
            "win_rate_pct": round(float((arr > 0).mean() * 100.0), 1),
            "pct_ge_4p5": round(float((arr >= 4.5).mean() * 100.0), 1),
            "pct_ge_10": round(float((arr >= 10.0).mean() * 100.0), 1),
            "pct_ge_18": round(float((arr >= 18.0).mean() * 100.0), 1),
            "pf_gross": pf_gross,
            "pf_net": pf_net,
            "avg_r": round(float(np.mean(r_vals)), 2) if r_vals else None,
            "beat_actual_pct": round(beating / len(closed) * 100.0, 1) if closed else None,
        }
    return out


def aggregate_time_kpis(rows: List[Dict[str, Any]], cost_pct: float = 0.25) -> Dict[str, Any]:
    """KPIs for the TIME ladder (TP1=d3, TP2=d5, TP3=d15) vs actual & price ladder.

    Two time variants:
      * time_overlay — exact books on the engine's actual path (current
        management + 45/30/25 sliced at the day closes) — the clean
        "what if we staged profit-taking by time" counterfactual;
      * time_walk    — the Stage-3 ladder state machine with day triggers
        (SL-only book -> breakeven -> trail, flatten at d15).
    All returns gross; pf_net subtracts the flat round-trip cost once.
    """
    closed = [r for r in rows if r.get("outcome") != "OPEN"]

    def _pf(rets: List[float], cost: float) -> Optional[float]:
        net = [x - cost for x in rets]
        gains = sum(x for x in net if x > 0)
        losses = -sum(x for x in net if x < 0)
        if losses <= 0:
            return None
        return round(gains / losses, 2)

    def _stats(rets: List[float]) -> Dict[str, Any]:
        if not rets:
            return {}
        arr = np.asarray(rets, dtype=float)
        return {
            "n": len(rets),
            "win_rate_pct": round(float((arr > 0).mean() * 100.0), 1),
            "avg_pct": round(float(arr.mean()), 2),
            "median_pct": round(float(np.median(arr)), 2),
            "pf_gross": _pf(rets, 0.0),
            "pf_net": _pf(rets, cost_pct),
            "sum_pct": round(float(arr.sum()), 1),
        }

    actual = [float(r.get("return_pct", 0.0)) for r in closed]
    price_ladder = [float(r.get("ladder_ret_pct", 0.0)) for r in closed]
    overlay = [
        float(r["ov_ret_pct"]) for r in closed if r.get("ov_ret_pct") is not None
    ]
    walk = [float(r.get("tl_ret_pct", 0.0)) for r in closed]

    n_ov = len(overlay) or 1
    return {
        "actual_no_tp": _stats(actual),
        "price_ladder": _stats(price_ladder),
        "time_overlay": _stats(overlay),
        "time_walk": _stats(walk),
        "book_rates_pct": {
            # walk: share of trades that survived long enough to execute the book
            "walk_d3": round(sum(1 for r in closed if r.get("tl_tp1_hit")) / len(closed) * 100.0, 1) if closed else 0.0,
            "walk_d5": round(sum(1 for r in closed if r.get("tl_tp2_hit")) / len(closed) * 100.0, 1) if closed else 0.0,
            "walk_d15": round(sum(1 for r in closed if r.get("tl_tp3_hit")) / len(closed) * 100.0, 1) if closed else 0.0,
            # overlay: average number of executed books per trade (max 3)
            "overlay_avg_books": round(
                sum(int(r.get("ov_books") or 0) for r in closed) / n_ov, 2
            ),
        },
        "time_walk_outcomes": {
            o: sum(1 for r in closed if r.get("tl_outcome") == o)
            for o in sorted({r.get("tl_outcome", "?") for r in closed})
        },
    }


def aggregate_gate_kpis(rows: List[Dict[str, Any]], cost_pct: float = 0.25) -> Dict[str, Any]:
    """KPIs for the day-3 gate + ratchet trail vs the actual (v6) exit.

    Two rule variants per trade: `gr_*` (as specified — no hold cap) and
    `gc_*` (same rule with the v6 15-session cap re-applied). MaxDD is the
    max peak-to-trough of the cumulative-R curve in entry-date order;
    top10 is the average R of the ten best trades. Percent stats are net
    of the flat round-trip cost; R stats are gross (cost is per-trade %).
    """
    closed = [r for r in rows if r.get("outcome") != "OPEN"]

    def _pf(rets: List[float]) -> Optional[float]:
        gains = sum(x for x in rets if x > 0)
        losses = -sum(x for x in rets if x < 0)
        return round(gains / losses, 2) if losses > 0 else None

    def _maxdd(rs: List[Dict[str, Any]], key: str) -> float:
        cum = peak = dd = 0.0
        for r in sorted(rs, key=lambda x: str(x.get("entry_date", ""))):
            cum += float(r.get(key, 0.0))
            peak = max(peak, cum)
            dd = min(dd, cum - peak)
        return round(dd, 1)

    def _stats(rs: List[Dict[str, Any]], pct_key: str, r_key: str) -> Dict[str, Any]:
        if not rs:
            return {}
        rets = [float(r.get(pct_key, 0.0)) for r in rs]
        net = [x - cost_pct for x in rets]
        rr = sorted((float(r.get(r_key, 0.0)) for r in rs), reverse=True)
        return {
            "n": len(rs),
            "win_rate_pct": round(100.0 * sum(x > 0 for x in rets) / len(rets), 1),
            "avg_r": round(sum(rr) / len(rr), 2),
            "pf_net": _pf(net),
            "avg_net_pct": round(sum(net) / len(net), 2),
            "sum_net_pct": round(sum(net), 1),
            "maxdd_r": _maxdd(rs, r_key),
            "top10_avg_r": round(sum(rr[:10]) / min(10, len(rr)), 1),
            "max_r": round(rr[0], 1),
        }

    def _rule_subset(prefix: str) -> List[Dict[str, Any]]:
        return [
            r for r in closed
            if r.get(f"{prefix}_ret_pct") is not None and r.get(f"{prefix}_outcome") != "OPEN"
        ]

    gate_split = {
        g: sum(1 for r in closed if r.get("gr_gate") == g)
        for g in ("pass", "fail", "not_reached")
    }
    gate_fail_ret = [
        float(r["gr_ret_pct"]) for r in closed if r.get("gr_gate") == "fail"
    ]
    return {
        "actual_v6": _stats(closed, "return_pct", "r_multiple"),
        "rule_no_cap": _stats(_rule_subset("gr"), "gr_ret_pct", "gr_r"),
        "rule_v6_cap": _stats(_rule_subset("gc"), "gc_ret_pct", "gc_r"),
        "gate_split": gate_split,
        "gate_fail_exit": {
            "n": len(gate_fail_ret),
            "avg_pct": round(sum(gate_fail_ret) / len(gate_fail_ret), 2) if gate_fail_ret else 0.0,
            "win_rate_pct": round(100.0 * sum(x > 0 for x in gate_fail_ret) / len(gate_fail_ret), 1)
            if gate_fail_ret else 0.0,
        },
        "rule_outcomes": {
            o: sum(1 for r in _rule_subset("gr") if r.get("gr_outcome") == o)
            for o in sorted({r.get("gr_outcome") for r in _rule_subset("gr")})
        },
    }


def aggregate_mfe_grid(
    rows: List[Dict[str, Any]],
    cost_pct: float = 0.25,
    combos: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Rank stop-stack combos by how much of each trade's MFE they book.

    Each row carries `gq` — a list aligned with `combos` where entry i is
    [ret_pct, r_mult, mfe_pct] for that combo (None when the variant was
    still OPEN at the data end). `capture_pct` = sum(ret)/sum(mfe) over the
    combo's closed trades: 100% would mean every favorable tick seen was
    booked. `kept10` = share of trades whose MFE >= 10% that also finished
    >= +10% (mirrors the engine report's ">=+10% kept" line).
    """
    combos = combos or []
    closed = [r for r in rows if r.get("outcome") != "OPEN"]

    def _pf(net: List[float]) -> Optional[float]:
        gains = sum(x for x in net if x > 0)
        losses = -sum(x for x in net if x < 0)
        return round(gains / losses, 2) if losses > 0 else None

    def _maxdd(rs: List[Tuple[float, float]]) -> float:
        cum = peak = dd = 0.0
        for ret, r in sorted(rs, key=lambda x: x[1]):  # stable by R? use input order instead
            cum += r
            peak = max(peak, cum)
            dd = min(dd, cum - peak)
        return round(dd, 1)

    def _stats(pairs: List[Tuple[float, float, float]]) -> Dict[str, Any]:
        """pairs = (ret_gross, r_mult, mfe_gross) per closed trade."""
        if not pairs:
            return {}
        rets = [p[0] for p in pairs]
        rr = sorted((p[1] for p in pairs), reverse=True)
        net = [x - cost_pct for x in rets]
        mfes = [p[2] for p in pairs]
        mfe10 = [(p[0], p[2]) for p in pairs if p[2] >= 10.0]
        cum = peak = dd = 0.0
        for p in pairs:
            cum += p[1]
            peak = max(peak, cum)
            dd = min(dd, cum - peak)
        return {
            "n": len(pairs),
            "win_rate_pct": round(100.0 * sum(x > 0 for x in rets) / len(rets), 1),
            "avg_r": round(sum(rr) / len(rr), 2),
            "pf_net": _pf(net),
            "avg_net_pct": round(sum(net) / len(net), 2),
            "sum_net_pct": round(sum(net), 1),
            "maxdd_r": round(dd, 1),
            "top10_avg_r": round(sum(rr[:10]) / min(10, len(rr)), 1),
            "max_r": round(rr[0], 1),
            "capture_pct": round(100.0 * sum(rets) / sum(mfes), 1) if sum(mfes) > 0 else None,
            "kept10_pct": round(100.0 * sum(1 for r, m in mfe10 if r >= 10.0) / len(mfe10), 1)
            if mfe10 else None,
        }

    # Baseline: the actual engine's own exits and MFE
    actual_pairs = [
        (float(r.get("return_pct", 0.0)), float(r.get("r_multiple", 0.0)),
         float(r.get("max_gain_pct", 0.0)))
        for r in closed
    ]
    out: Dict[str, Any] = {"actual": _stats(actual_pairs), "combos": []}
    for i, cb in enumerate(combos):
        pairs = []
        for r in closed:
            gq = r.get("gq")
            if not gq or i >= len(gq) or gq[i] is None:
                continue
            ret, rm, mfe = gq[i]
            pairs.append((float(ret), float(rm), float(mfe)))
        stats = _stats(pairs)
        stats.update(
            {
                "label": cb.get("label", f"combo{i}"),
                "chand": cb.get("chand"),
                "floors": cb.get("floors_name"),
                "cap": cb.get("cap"),
                "pct_keep": cb.get("pct_keep"),
            }
        )
        out["combos"].append(stats)
    return out


def aggregate_ladder_kpis(rows: List[Dict[str, Any]], cost_pct: float = 0.25) -> Dict[str, Any]:
    """KPIs for the TP-ladder overlay vs the engine's actual no-TP result."""
    actual = [float(r.get("return_pct", 0.0)) for r in rows if r.get("outcome") != "OPEN"]
    ladder = [float(r.get("ladder_ret_pct", 0.0)) for r in rows if r.get("outcome") != "OPEN"]

    def _pf(rets: List[float], cost: float) -> Optional[float]:
        net = [x - cost for x in rets]
        gains = sum(x for x in net if x > 0)
        losses = -sum(x for x in net if x < 0)
        if losses <= 0:
            return None
        return round(gains / losses, 2)

    def _stats(rets: List[float]) -> Dict[str, Any]:
        if not rets:
            return {}
        arr = np.asarray(rets, dtype=float)
        return {
            "n": len(rets),
            "win_rate_pct": round(float((arr > 0).mean() * 100.0), 1),
            "avg_pct": round(float(arr.mean()), 2),
            "median_pct": round(float(np.median(arr)), 2),
            "pf_gross": _pf(rets, 0.0),
            "pf_net": _pf(rets, cost_pct),
            "sum_pct": round(float(arr.sum()), 1),
        }

    return {
        "actual_no_tp": _stats(actual),
        "with_tp_ladder": _stats(ladder),
        "tp_touch_pct": {
            "tp1": round(sum(1 for r in rows if r.get("tp1_hit")) / len(rows) * 100.0, 1) if rows else 0.0,
            "tp2": round(sum(1 for r in rows if r.get("tp2_hit")) / len(rows) * 100.0, 1) if rows else 0.0,
            "tp3": round(sum(1 for r in rows if r.get("tp3_hit")) / len(rows) * 100.0, 1) if rows else 0.0,
        },
        "ladder_outcomes": {
            o: sum(1 for r in rows if r.get("ladder_outcome") == o)
            for o in sorted({r.get("ladder_outcome", "?") for r in rows})
        },
    }
