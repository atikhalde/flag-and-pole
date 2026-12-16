"""
Stage-3B Strategy Lab — holding-period study ("what is the best holding period?").

Every trade row produced by `src/gap_backtester.py` now carries, in addition to
the realized EMA9-trail result, the forward returns of the SAME entry at four
fixed horizons (close-to-close N sessions after the entry close):

  * ``fwd_ret_{5,15,30,50}d``   fixed N-session buy-and-hold mark (no stop, no trail)
  * ``capped_ret_{5,15,30,50,60}d``  the SAME strategy (initial swing-low SL +
                                monotonic EMA9 trail) with a forced time exit at
                                the close of session N ("hold cap N")

`holding_period_study(trades, cost_pct)` compares, on one identical KPI recipe:

  * the realized EMA9-trail engine row (`return_pct` / `hold_days`),
  * trail + hold cap 5 / 15 / 30 / 50 / 60 sessions,
  * plain fixed 5 / 15 / 30 / 50-session holds.

Each row reports win rate on NET returns, net profit factor, avg/median net %,
avg R, exposure days, net % per day, the two serial portfolio simulations used
by the report (10% fixed allocation and 1% risk-parity, both net of cost) and
the IS (entry < 2025-01-01) / OOS split, plus the worst-side (min of IS, OOS)
netPF / avg net % so a "best holding period" is only ever called when it is
robust on both sides of the split.

Pure functions only — no network, no state files. The report runner attaches
the result to `summary["horizon_study"]` (the PDF renders it as a page) and
`scripts/horizon_study.py` re-runs the same comparison offline on a CSV.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np

# Keep in sync with src.gap_backtester.FORWARD_HORIZONS / HOLD_CAP_HORIZONS.
HORIZONS: Sequence[int] = (5, 15, 30, 50)
CAP_HORIZONS: Sequence[int] = (5, 15, 30, 50, 60)

# IS/OOS split used by every Stage-3B analysis: IS = entries before 2025.
DEFAULT_SPLIT_DATE = "2025-01-01"


def _get(t: Any, name: str, default: Any = None) -> Any:
    """Attribute or mapping access so the lab works on trades and plain dicts."""
    if isinstance(t, dict):
        return t.get(name, default)
    return getattr(t, name, default)


def _num(v: Any) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return x if math.isfinite(x) else float("nan")


def _min_opt(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None:
        return None
    return round(min(a, b), 2)


def _kpi_block(gross: np.ndarray, cost_pct: float) -> Dict[str, Any]:
    """Win/PF/avg/median KPIs on NET returns (gross minus the round-trip cost)."""
    g = gross[np.isfinite(gross)]
    n = int(len(g))
    if n == 0:
        return {
            "n": 0,
            "win_rate_pct": None,
            "net_profit_factor": None,
            "avg_net_pct": None,
            "median_net_pct": None,
        }
    net = g - float(cost_pct)
    pos = float(net[net > 0].sum())
    neg = float(abs(net[net <= 0].sum()))
    net_pf = round(pos / neg, 2) if neg > 0 else (99.9 if pos > 0 else 0.0)
    return {
        "n": n,
        "win_rate_pct": round(float((net > 0).mean() * 100.0), 1),
        "net_profit_factor": net_pf,
        "avg_net_pct": round(float(net.mean()), 2),
        "median_net_pct": round(float(np.median(net)), 2),
    }


def _portfolio_block(ordered_net: np.ndarray, ordered_risk_pct: np.ndarray) -> Dict[str, Any]:
    """Serial portfolio sims matching compute_gap_summary (net of cost).

    10% fixed allocation per trade; 1% risk-parity allocation capped at 25%
    of equity per position (risk = initial stop distance %).
    """
    eq = 100_000.0
    pk = eq
    mdd = 0.0
    rp = 100_000.0
    rp_pk = rp
    rp_mdd = 0.0
    for nr, risk in zip(ordered_net, ordered_risk_pct):
        r = float(nr) / 100.0
        eq *= 1.0 + 0.10 * r
        pk = max(pk, eq)
        mdd = min(mdd, (eq / pk - 1.0) * 100.0)
        risk_frac = max(float(risk) / 100.0, 0.01)
        alloc = min(0.25, 0.01 / risk_frac)
        rp *= 1.0 + alloc * r
        rp_pk = max(rp_pk, rp)
        rp_mdd = min(rp_mdd, (rp / rp_pk - 1.0) * 100.0)
    return {
        "net_final_equity_1l": round(eq, 2),
        "net_max_drawdown_pct": round(mdd, 2),
        "risk_parity_net_final_equity_1l": round(rp, 2),
        "risk_parity_net_max_drawdown_pct": round(rp_mdd, 2),
    }


def _evaluate_rows(
    trades: List[Any],
    rets: np.ndarray,
    holds: np.ndarray,
    cost_pct: float,
    split_date: str,
) -> Dict[str, Any]:
    """One table row: NET KPIs overall, IS/OOS and both serial portfolios."""
    rets = np.asarray(rets, dtype=float)
    holds = np.asarray(holds, dtype=float)
    n_all = len(trades)
    risks = np.array([_num(_get(t, "risk_pct")) for t in trades], dtype=float)
    entries = [str(_get(t, "entry_date") or "") for t in trades]
    symbols = [str(_get(t, "symbol") or "") for t in trades]

    valid_idx = [i for i in range(n_all) if math.isfinite(float(rets[i]))]
    n = len(valid_idx)
    if n == 0:
        return {"n": 0}

    gross = rets[valid_idx]
    risk_v = risks[valid_idx]
    hold_v = holds[valid_idx]
    entry_v = [entries[i] for i in valid_idx]
    net = gross - float(cost_pct)

    with np.errstate(divide="ignore", invalid="ignore"):
        r_mult = np.where(risk_v > 0, gross / risk_v, np.nan)
    r_mult = r_mult[np.isfinite(r_mult)]

    block = _kpi_block(gross, cost_pct)
    avg_hold = round(float(np.mean(hold_v[np.isfinite(hold_v)])), 1) if np.isfinite(hold_v).any() else 0.0
    avg_net = float(block["avg_net_pct"])

    is_mask = np.array([e < split_date for e in entry_v], dtype=bool)
    is_block = _kpi_block(gross[is_mask], cost_pct)
    oos_block = _kpi_block(gross[~is_mask], cost_pct)

    # portfolio sims in the same (entry_date, symbol) order the summary uses
    order = sorted(range(n), key=lambda j: (entry_v[j], symbols[valid_idx[j]]))
    net_ordered = net[order]
    risk_ordered = risk_v[order]
    risk_ordered = np.where(np.isfinite(risk_ordered) & (risk_ordered > 0), risk_ordered, 3.0)
    port = _portfolio_block(net_ordered, risk_ordered)

    has_both_sides = bool(is_mask.any() and (~is_mask).any())
    block.update(
        {
            "avg_r": round(float(r_mult.mean()), 2) if len(r_mult) else None,
            "avg_hold_days": avg_hold,
            "net_pct_per_day": round(avg_net / avg_hold, 3) if avg_hold > 0 else None,
            "is_n": is_block["n"],
            "is_win_rate_pct": is_block["win_rate_pct"],
            "is_net_profit_factor": is_block["net_profit_factor"],
            "is_avg_net_pct": is_block["avg_net_pct"],
            "oos_n": oos_block["n"],
            "oos_win_rate_pct": oos_block["win_rate_pct"],
            "oos_net_profit_factor": oos_block["net_profit_factor"],
            "oos_avg_net_pct": oos_block["avg_net_pct"],
            "worst_side_net_pf": _min_opt(
                is_block["net_profit_factor"], oos_block["net_profit_factor"]
            )
            if has_both_sides
            else None,
            "worst_side_avg_net_pct": _min_opt(
                is_block["avg_net_pct"], oos_block["avg_net_pct"]
            )
            if has_both_sides
            else None,
        }
    )
    block.update(port)
    return block


def _row_for(
    trades: List[Any],
    col: str,
    holds: np.ndarray,
    cost_pct: float,
    split_date: str,
) -> np.ndarray:
    return np.array([_num(_get(t, col)) for t in trades], dtype=float)


def holding_period_study(
    trades: Iterable[Any],
    cost_pct: float = 0.25,
    split_date: str = DEFAULT_SPLIT_DATE,
) -> Dict[str, Any]:
    """
    Compare the realized EMA9-trail engine against fixed holding periods
    (5/15/30/50 sessions) and hold-capped trail variants on the SAME trades.

    Returned dict:
      horizons / cap_horizons / split_date / cost_pct
      rows              list of row dicts (realized, caps, fixed holds)
      realized          the current-rule row (or None)
      best_fixed_horizon  best "fixed N-session hold" row (or None)
      best_cap            best "trail + N-session hold cap" row (or None)
      best_overall        row with the best worst-side netPF (or None)
      verdict           human-readable one-liner
    """
    all_trades = list(trades)
    if not all_trades:
        return {
            "horizons": list(HORIZONS),
            "cap_horizons": list(CAP_HORIZONS),
            "split_date": split_date,
            "cost_pct": float(cost_pct),
            "rows": [],
            "total_n": 0,
            "sample_n": 0,
            "complete_sample": True,
            "realized": None,
            "best_fixed_horizon": None,
            "best_cap": None,
            "best_overall": None,
            "verdict": "no trades",
        }

    # Every row must be scored on the SAME trades, otherwise a truncated
    # horizon (recent entries with no 50-session follow-through yet) would
    # compare a smaller, biased sample against the trail engine. Restrict the
    # study to trades whose forward window is complete for every horizon.
    def _has_all_horizons(t: Any) -> bool:
        if not math.isfinite(_num(_get(t, "return_pct"))):
            return False
        for h in HORIZONS:
            if not math.isfinite(_num(_get(t, f"fwd_ret_{h}d"))):
                return False
        for h in CAP_HORIZONS:
            if not math.isfinite(_num(_get(t, f"capped_ret_{h}d"))):
                return False
        return True

    complete = [t for t in all_trades if _has_all_horizons(t)]
    complete_sample = len(complete) >= max(10, int(0.25 * len(all_trades)))
    trade_list = complete if complete_sample else all_trades

    n = len(trade_list)
    hold_actual = _row_for(trade_list, "hold_days", np.array([], float), cost_pct, split_date)
    ret_actual = _row_for(trade_list, "return_pct", np.array([], float), cost_pct, split_date)
    hold_filled = np.where(np.isfinite(hold_actual), hold_actual, np.nan)

    rows: List[Dict[str, Any]] = []

    realized = _evaluate_rows(trade_list, ret_actual, hold_filled, cost_pct, split_date)
    realized.update(
        {"key": "current", "label": "Current rules — EMA9 trail", "kind": "realized", "horizon": None}
    )
    if realized.get("n", 0) > 0:
        rows.append(realized)

    caps: List[Dict[str, Any]] = []
    for h in CAP_HORIZONS:
        cap_rets = _row_for(trade_list, f"capped_ret_{h}d", np.array([], float), cost_pct, split_date)
        cap_holds = np.minimum(hold_filled, float(h))
        row = _evaluate_rows(trade_list, cap_rets, cap_holds, cost_pct, split_date)
        row.update(
            {"key": f"cap_{h}d", "label": f"Trail + {h}d hold cap", "kind": "cap", "horizon": h}
        )
        if row.get("n", 0) > 0:
            rows.append(row)
            caps.append(row)

    fixed: List[Dict[str, Any]] = []
    for h in HORIZONS:
        fwd_rets = _row_for(trade_list, f"fwd_ret_{h}d", np.array([], float), cost_pct, split_date)
        row = _evaluate_rows(trade_list, fwd_rets, np.full(n, float(h)), cost_pct, split_date)
        row.update(
            {"key": f"hold_{h}d", "label": f"Fixed {h}d hold (no stop)", "kind": "fixed", "horizon": h}
        )
        if row.get("n", 0) > 0:
            rows.append(row)
            fixed.append(row)

    def _rank_key(r: Dict[str, Any]):
        ws_pf = r.get("worst_side_net_pf")
        ws_avg = r.get("worst_side_avg_net_pct")
        return (
            1 if (ws_pf is not None and ws_pf > 1.0) else 0,
            ws_pf if ws_pf is not None else (r.get("net_profit_factor") or -1.0),
            ws_avg if ws_avg is not None else (r.get("avg_net_pct") if r.get("avg_net_pct") is not None else -1e9),
            r.get("avg_net_pct") or 0.0,
            # ties resolve to the shorter horizon (less exposure is cheaper)
            -(r.get("horizon") or 0),
        )

    best_fixed = max(fixed, key=_rank_key) if fixed else None
    best_cap = max(caps, key=_rank_key) if caps else None
    candidates = [r for r in rows if r.get("kind") in ("realized", "cap", "fixed")]
    best_overall = max(candidates, key=_rank_key) if candidates else None

    def _f(v: Any, spec: str) -> str:
        return "n/a" if v is None else format(v, spec)

    def _fmt_row(r: Optional[Dict[str, Any]]) -> str:
        if not r:
            return "n/a"
        return (
            f"{r['label']}: n={r['n']} win {_f(r.get('win_rate_pct'), '.1f')}% "
            f"netPF {_f(r.get('net_profit_factor'), '.2f')} avg net {_f(r.get('avg_net_pct'), '+.2f')}% "
            f"(worst-side netPF {r.get('worst_side_net_pf')}, avg {_f(r.get('worst_side_avg_net_pct'), '+.2f')}%)"
        )

    sample_note = (
        f"sample n={n}/{len(all_trades)} trades with a complete 50-session window"
        if complete_sample
        else f"sample n={n} (complete-window subset too small — per-row availability used)"
    )
    verdict = (
        f"{sample_note}. "
        f"Best overall by worst-side netPF -> {_fmt_row(best_overall)}. "
        f"Best actionable hold cap -> {_fmt_row(best_cap)}. "
        f"Best fixed hold -> {_fmt_row(best_fixed)}. "
        f"Current rules -> {_fmt_row(realized if realized.get('n') else None)}."
    )

    return {
        "horizons": list(HORIZONS),
        "cap_horizons": list(CAP_HORIZONS),
        "split_date": split_date,
        "cost_pct": float(cost_pct),
        "rows": rows,
        "total_n": len(all_trades),
        "sample_n": n,
        "complete_sample": bool(complete_sample),
        "realized": realized if realized.get("n") else None,
        "best_fixed_horizon": {"key": best_fixed["key"], "horizon": best_fixed["horizon"]}
        if best_fixed
        else None,
        "best_cap": {"key": best_cap["key"], "horizon": best_cap["horizon"]} if best_cap else None,
        "best_overall": {"key": best_overall["key"], "horizon": best_overall.get("horizon")}
        if best_overall
        else None,
        "verdict": verdict,
    }
