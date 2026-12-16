#!/usr/bin/env python3
"""
Stage-3B Holding-Period Study — offline runner + deep report.

Re-runs `src.strategy_lab.holding_period_study` on a trades CSV and prints:
  1. the comparison table: current EMA9-trail engine vs trail + hold caps
     (5/15/30/50/60 sessions) vs fixed 5/15/30/50-session close-to-close holds,
     all on ONE identical complete-window sample, net of round-trip cost,
     with the IS (entry < 2025-01-01) / OOS split and both portfolio sims;
  2. per-year breakdown for every rule (regime robustness of the holding period);
  3. distribution of the fixed-horizon returns (win %, p25/p50/p75/p90);
  4. pairwise head-to-head: how often each fixed horizon beats the trail return
     on the same trade.

Reads either:
  * the engine CSV (`output/backtest/gap_pullback_trades_*.csv`) which carries
    the fwd_ret_* and capped_ret_* horizon columns, or
  * a derived trade table (from scripts/analyze_gap_report.py --save-csv) —
    only the "current rules" row is available then.

Usage:
  python scripts/horizon_study.py --csv output/backtest/gap_pullback_trades_5y_2026-12-17.csv
  python scripts/horizon_study.py --csv output/backtest/trades_5y_derived.csv
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.strategy_lab import CAP_HORIZONS, HORIZONS, holding_period_study  # noqa: E402

COST = 0.25


def _normalize(df: pd.DataFrame) -> list[dict]:
    """Map either CSV flavour onto the keys the lab reads."""
    ren = {}
    if "ret_pct" in df.columns and "return_pct" not in df.columns:
        ren["ret_pct"] = "return_pct"
    if "risk_pct_calc" in df.columns and "risk_pct" not in df.columns:
        ren["risk_pct"] = "risk_pct_calc"
    if ren:
        df = df.rename(columns=ren)
    keep = [
        "symbol", "entry_date", "return_pct", "hold_days", "risk_pct",
        "fwd_ret_5d", "fwd_ret_15d", "fwd_ret_30d", "fwd_ret_50d",
        "capped_ret_5d", "capped_ret_15d", "capped_ret_30d", "capped_ret_50d", "capped_ret_60d",
    ]
    out = []
    for _, row in df.iterrows():
        out.append({k: row[k] for k in keep if k in df.columns})
    return out


def _q(series: pd.Series, q: float) -> str:
    v = series.dropna()
    if not len(v):
        return "–"
    return f"{float(v.quantile(q)):+.1f}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Stage-3B holding-period study on a trades CSV")
    ap.add_argument("--csv", type=Path, required=True, help="gap_pullback_trades_*.csv or derived trades CSV")
    ap.add_argument("--cost", type=float, default=COST, help="round-trip cost %% (default 0.25)")
    ap.add_argument("--split", default="2025-01-01", help="IS/OOS split date (IS = entry < split)")
    args = ap.parse_args()

    df = pd.read_csv(args.csv)
    trades = _normalize(df)
    if not trades:
        print("no trades in CSV", file=sys.stderr)
        return 1

    study = holding_period_study(trades, cost_pct=args.cost, split_date=args.split)

    print("=" * 160)
    print("STAGE 3B HOLDING-PERIOD STUDY — EMA9 TRAIL vs HOLD CAPS vs FIXED 5/15/30/50-SESSION HOLDS")
    print("=" * 160)
    print(f"source: {args.csv}  n={len(trades)}  cost={args.cost}%  IS/OOS split={args.split}")
    print(f"sample: {study['sample_n']}/{study['total_n']} trades with a complete 50-session window "
          f"(complete_sample={study['complete_sample']})")
    print()

    hdr = (
        f"{'rule':<34} {'n':>4} {'win%':>6} {'netPF':>7} {'avgNet%':>8} {'medNet%':>8} "
        f"{'hold':>5} {'net%/d':>7} | {'IS n':>4} {'IS w%':>6} {'IS PF':>6} {'IS net%':>8} | "
        f"{'OOS n':>5} {'OS w%':>6} {'OS PF':>6} {'OS net%':>8} | {'minPF':>6} {'min%':>7} | "
        f"{'₹1L net':>10} {'DD%':>6} {'RP ₹1L':>10}"
    )
    print(hdr)
    print("-" * len(hdr))

    def f(v, spec):
        return "–" if v is None else format(v, spec)

    rows = study["rows"]
    for r in rows:
        tag = {"realized": "■", "cap": "▸", "fixed": "○"}.get(r.get("kind"), " ")
        label = f"{tag} {r['label']}"
        print(
            f"{label:<34} {r['n']:>4} {f(r.get('win_rate_pct'), '.1f'):>6} "
            f"{f(r.get('net_profit_factor'), '.2f'):>7} {f(r.get('avg_net_pct'), '+.2f'):>8} "
            f"{f(r.get('median_net_pct'), '+.2f'):>8} {f(r.get('avg_hold_days'), '.1f'):>5} "
            f"{f(r.get('net_pct_per_day'), '+.3f'):>7} | "
            f"{r['is_n']:>4} {f(r.get('is_win_rate_pct'), '.1f'):>6} {f(r.get('is_net_profit_factor'), '.2f'):>6} "
            f"{f(r.get('is_avg_net_pct'), '+.2f'):>8} | "
            f"{r['oos_n']:>5} {f(r.get('oos_win_rate_pct'), '.1f'):>6} {f(r.get('oos_net_profit_factor'), '.2f'):>6} "
            f"{f(r.get('oos_avg_net_pct'), '+.2f'):>8} | "
            f"{f(r.get('worst_side_net_pf'), '.2f'):>6} {f(r.get('worst_side_avg_net_pct'), '+.2f'):>7} | "
            f"{r.get('net_final_equity_1l', 0):>10,.0f} {f(r.get('net_max_drawdown_pct'), '.1f'):>6} "
            f"{r.get('risk_parity_net_final_equity_1l', 0):>10,.0f}"
        )
    print()
    print("Legend: ■ current rules (EMA9 trail) · ▸ trail + N-session hold cap · ○ fixed N-session close-to-close hold")
    print(f"best overall (worst-side netPF): {study.get('best_overall')}")
    print(f"best hold cap:                   {study.get('best_cap')}")
    print(f"best fixed horizon:              {study.get('best_fixed_horizon')}")
    print()
    print("VERDICT:", study.get("verdict"))

    # ------------------------------------------------------------------ deep cuts
    # Normalise once: the same complete-window sample the study scored.
    pdf = pd.DataFrame(trades)
    for col in ["return_pct", "hold_days", "risk_pct"] + [f"fwd_ret_{h}d" for h in HORIZONS] \
            + [f"capped_ret_{h}d" for h in CAP_HORIZONS]:
        if col in pdf.columns:
            pdf[col] = pd.to_numeric(pdf[col], errors="coerce")
    if study["complete_sample"]:
        need = [f"fwd_ret_{h}d" for h in HORIZONS] + [f"capped_ret_{h}d" for h in CAP_HORIZONS]
        mask = pdf[need].notna().all(axis=1) & pdf["return_pct"].notna()
        pdf = pdf[mask].copy()
    pdf["entry_date"] = pdf["entry_date"].astype(str)
    pdf["year"] = pdf["entry_date"].str[:4]

    print()
    print("=" * 160)
    print("2. DISTRIBUTION OF FIXED-HORIZON RETURNS (same sample, gross %)")
    print("=" * 160)
    print(f"{'horizon':<10} {'n':>5} {'win%':>6} {'mean':>7} {'p25':>7} {'p50':>7} {'p75':>7} {'p90':>7} {'max':>8} {'min':>8}")
    for h in HORIZONS:
        col = f"fwd_ret_{h}d"
        if col not in pdf.columns:
            continue
        v = pdf[col].dropna()
        if not len(v):
            continue
        print(f"hold {h}d   {len(v):>5} {(v > 0).mean() * 100:>6.1f} {v.mean():>+7.2f} "
              f"{_q(v, .25):>7} {_q(v, .5):>7} {_q(v, .75):>7} {_q(v, .9):>7} "
              f"{v.max():>+8.1f} {v.min():>+8.1f}")
    if "return_pct" in pdf.columns:
        v = pdf["return_pct"].dropna()
        print(f"{'trail*':<10} {len(v):>5} {(v > 0).mean() * 100:>6.1f} {v.mean():>+7.2f} "
              f"{_q(v, .25):>7} {_q(v, .5):>7} {_q(v, .75):>7} {_q(v, .9):>7} "
              f"{v.max():>+8.1f} {v.min():>+8.1f}")
    print("  (* trail = realized engine return of the same trades)")

    print()
    print("=" * 160)
    print("3. PER-YEAR NET RETURN BY RULE (win% / avg net% / n) — regime robustness")
    print("=" * 160)
    rules = [("trail", "return_pct", None)]
    for h in CAP_HORIZONS:
        rules.append((f"cap {h}d", f"capped_ret_{h}d", h))
    for h in HORIZONS:
        rules.append((f"hold {h}d", f"fwd_ret_{h}d", h))
    years = sorted(pdf["year"].dropna().unique())
    if years:
        header = f"{'rule':<12} " + " ".join(f"{y:>22}" for y in years)
        print(header)
        for name, col, hz in rules:
            if col not in pdf.columns:
                continue
            cells = []
            for y in years:
                d = pdf[pdf["year"] == y]
                v = d[col].dropna()
                if not len(v):
                    cells.append(f"{'–':>22}")
                    continue
                net = v - args.cost
                wr = (net > 0).mean() * 100
                cells.append(f"n={len(v):<4} {wr:>4.0f}% {net.mean():>+6.1f}%   ")
            print(f"{name:<12} " + " ".join(cells))

    print()
    print("=" * 160)
    print("4. PAIRWISE HEAD-TO-HEAD vs TRAIL (same trade, net %)")
    print("=" * 160)
    if "return_pct" in pdf.columns:
        trail_net = pdf["return_pct"] - args.cost
        print(f"{'fixed hold':<12} {'beats trail':>11} {'avg diff':>10} {'trail>=hold':>11} {'trim(h)':>8} {'trim(t)':>8}")
        for h in HORIZONS:
            col = f"fwd_ret_{h}d"
            if col not in pdf.columns:
                continue
            hold_net = pdf[col] - args.cost
            both = hold_net.notna() & trail_net.notna()
            if not both.any():
                continue
            diff = hold_net[both] - trail_net[both]
            # trimmed mean (drop top/bottom 1%) to de-bias the giant-winner tail
            lo, hi = diff.quantile(0.01), diff.quantile(0.99)
            trimmed_h = hold_net[both][(diff >= lo) & (diff <= hi)].mean()
            trimmed_t = trail_net[both][(diff >= lo) & (diff <= hi)].mean()
            print(f"hold {h}d    {(diff > 0).mean() * 100:>10.1f}% {diff.mean():>+10.2f} "
                  f"{(diff <= 0).mean() * 100:>10.1f}% {trimmed_h:>+8.2f} {trimmed_t:>+8.2f}")
        print("  beats trail = share of trades where the fixed hold's net return > trail's net return")
        print("  trim = mean net % after dropping the top/bottom 1% of paired differences")

    print()
    print("=" * 160)
    print("5. FIXED-HORIZON RETURN BY WAIT / GAP / DOW (avg net % at 5/15/30/50d, n)")
    print("=" * 160)
    if "entry_date" in pdf.columns and "symbol" in pdf.columns:
        pdf["dow"] = pd.to_datetime(pdf["entry_date"], errors="coerce").dt.day_name().str[:3]
    # optional context columns if present (engine CSV)
    for ctx in ["wait_days", "gap_pct", "touch_ema", "risk_pct"]:
        if ctx not in pdf.columns:
            continue
        vals = sorted(pdf[ctx].dropna().unique())[:12]
        print(f"\n  by {ctx}:")
        print(f"  {'segment':<14} " + " ".join(f"{('hold '+str(h)+'d'):>16}" for h in HORIZONS))
        for seg in vals:
            d = pdf[pdf[ctx] == seg]
            if len(d) < 5:
                continue
            cells = []
            for h in HORIZONS:
                v = d[f"fwd_ret_{h}d"].dropna()
                cells.append(f"{'–':>16}" if not len(v) else f"{v.mean() - args.cost:>+9.1f}%(n{len(v):<4})")
            print(f"  {str(seg):<14} " + " ".join(cells))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
