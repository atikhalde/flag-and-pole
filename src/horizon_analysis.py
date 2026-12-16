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


def enrich_trade(
    trade: Dict[str, Any],
    df: pd.DataFrame,
    ema9: np.ndarray,
    tp_pct: Tuple[float, float, float],
    sl_buffer_pct: float,
    max_hold_days: int,
    horizons: Tuple[int, ...] = HORIZONS,
) -> Dict[str, Any]:
    """Attach horizon returns + ladder outcome to one engine trade row.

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
