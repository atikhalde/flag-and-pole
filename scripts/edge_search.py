#!/usr/bin/env python3
"""Stage 3B edge search: best entry / SL / TP / trail / hold combinations.

Reads the derived trade table from scripts/analyze_gap_report.py (--save-csv)
and grid-searches *entry-time* filter combinations, scoring every combo on the
IS (2022-24) and OOS (2025-26) sides separately. A combo only counts if it has
>= --min-side trades on BOTH sides; the headline metric is the worst-side
(robustness) net profit factor, win rate and net average return.

TP overlay: the strategy has no take-profit, so TP is evaluated by capping
every trade's return at the TP level (ret' = min(ret, TP)). This is a valid
LOWER BOUND on a real TP: trades whose final return already exceeds TP are
capped exactly (price must have touched TP before the real exit), trades that
touched TP earlier but exited below it are counted at their (lower) real exit.

Exit-side dimensions (trail lag, hold days) are reported as anatomy — they
cannot be filtered at entry time and are not re-simulable from the log.

Usage:
  python scripts/edge_search.py --csv output/backtest/trades_5y_v2_derived.csv \
      [--min-side 80] [--tp 5,7.5,10,12.5,15,20]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

COST = 0.25  # round-trip NSE cost, must match the analyzer / engine


# ---------------------------------------------------------------- helpers
def _win(d: pd.DataFrame, col: str = "ret_pct") -> float:
    return float((d[col] > 0).mean() * 100) if len(d) else float("nan")


def _net(d: pd.DataFrame, col: str = "net_ret") -> float:
    return float(d[col].mean()) if len(d) else float("nan")


def _netpf(d: pd.DataFrame, col: str = "net_ret") -> float:
    if not len(d):
        return float("nan")
    pos = float(d.loc[d[col] > 0, col].sum())
    neg = float(-d.loc[d[col] < 0, col].sum())
    if neg <= 0:
        return 99.9 if pos > 0 else 0.0
    return pos / neg


def _split(d: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    return d[d["is_oos"].str.startswith("IS")], d[d["is_oos"].str.startswith("OOS")]


def score(d: pd.DataFrame) -> dict:
    """IS/OOS stats for a filtered trade set."""
    di, do = _split(d)
    return {
        "n": len(d), "IS_n": len(di), "OOS_n": len(do),
        "IS_win": _win(di), "OOS_win": _win(do),
        "IS_netPF": _netpf(di), "OOS_netPF": _netpf(do),
        "IS_net%": _net(di), "OOS_net%": _net(do),
        "min_netPF": min(_netpf(di), _netpf(do)),
        "min_win": min(_win(di), _win(do)),
        "min_net%": min(_net(di), _net(do)),
    }


def cap_tp(d: pd.DataFrame, tp: float) -> pd.DataFrame:
    """Lower-bound TP simulation: cap gross return at +tp%, re-derive net."""
    d = d.copy()
    d["ret_pct"] = np.minimum(d["ret_pct"], tp)
    d["net_ret"] = d["ret_pct"] - COST
    return d


# ---------------------------------------------------------------- filters
# Each entry-time dimension: label -> boolean mask over the frame.
def _dims() -> dict[str, dict[str, pd.Series]]:
    g, w, r, p = "gap_pct", "wait_days", "risk_pct", "entry"
    return {
        "gap": {
            "any": pd.Series(True, index=df.index),
            "<6": df[g] < 6,
            "<7": df[g] < 7,
            "5-6": df[g].between(5, 6),
            "5-7": df[g].between(5, 7),
            "6-8": df[g].between(6, 8),
            "5-5.5": df[g] < 5.5,
            "5.5-6": df[g].between(5.5, 6),
        },
        "wait": {
            "any": pd.Series(True, index=df.index),
            "<=5": df[w] <= 5,
            "<=4": df[w] <= 4,
            "<=3": df[w] <= 3,
            "<=2": df[w] <= 2,
            "=1": df[w] == 1,
        },
        "risk": {
            "any": pd.Series(True, index=df.index),
            "<6": df[r] < 6,
            "<5": df[r] < 5,
            "4-8": df[r].between(4, 8),
            "4-6": df[r].between(4, 6),
            "3-8": df[r].between(3, 8),
            "2-6": df[r].between(2, 6),
            "1-6": df[r].between(1, 6),
            ">=8": df[r] >= 8,
            "5-9": df[r].between(5, 9),
        },
        "dow": {
            "any": pd.Series(True, index=df.index),
            "Wed": df["dow"] == "Wed",
            "notTue": df["dow"] != "Tue",
            "Mon+Wed": df["dow"].isin(["Mon", "Wed"]),
            "notTueFri": ~df["dow"].isin(["Tue", "Fri"]),
        },
        "price": {
            "any": pd.Series(True, index=df.index),
            ">=100": df[p] >= 100,
            "100-2000": df[p].between(100, 2000),
            "500-2000": df[p].between(500, 2000),
            "<100": df[p] < 100,
        },
    }


def fmt_row(label: str, s: dict) -> str:
    return (
        f"{label:<58} {s['IS_n']:>4} {s['IS_win']:>5.1f} {s['IS_netPF']:>5.2f} {s['IS_net%']:>6.2f} "
        f"{s['OOS_n']:>4} {s['OOS_win']:>5.1f} {s['OOS_netPF']:>5.2f} {s['OOS_net%']:>6.2f} "
        f"{s['min_netPF']:>5.2f} {s['min_win']:>5.1f} {s['min_net%']:>6.2f}"
    )


HDR = (
    f"{'combo':<58} {'ISn':>4} {'ISw%':>5} {'ISPF':>5} {'ISnet%':>6} "
    f"{'On':>4} {'Ow%':>5} {'OPF':>5} {'Onet%':>6} {'minPF':>5} {'minW':>5} {'minN%':>6}"
)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--min-side", type=int, default=80)
    ap.add_argument("--tp", default="5,7.5,10,12.5,15,20")
    args = ap.parse_args()

    df = pd.read_csv(args.csv)
    df["entry"] = pd.to_numeric(df["entry"], errors="coerce")
    out: list[str] = []
    add = out.append

    # ---- 0. baseline ------------------------------------------------------
    base = score(df)
    add("=" * 130)
    add("STAGE 3B EDGE SEARCH — entry x SL x TP combination grid (IS=2022-24 / OOS=2025-26)")
    add("=" * 130)
    add(f"source: {args.csv}  n={len(df)}  cost={COST}%  min-side={args.min_side}")
    add(f"baseline (v2 gates, no extra filter): IS n{base['IS_n']} win {base['IS_win']:.1f}% "
        f"netPF {base['IS_netPF']:.2f} net {base['IS_net%']:.2f}% | "
        f"OOS n{base['OOS_n']} win {base['OOS_win']:.1f}% netPF {base['OOS_netPF']:.2f} "
        f"net {base['OOS_net%']:.2f}% | minPF {base['min_netPF']:.2f} minW {base['min_win']:.1f} minN {base['min_net%']:.2f}")
    add("")

    # ---- 1. single-dimension IS/OOS detail (incl. gaps the analyzer skips)
    add("### 1. Single-dimension detail (IS/OOS both sides)")
    for dim, vals in [
        ("gap bucket", ["5-5.5", "5.5-6", "6-7", "7-8"]),
        ("risk band", ["1-2", "2-3", "3-4", "4-6", "6-8", "8+"]),
        ("dow", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
        ("price", ["<100", "100-500", "500-2000", "2000+"]),
    ]:
        add(f"  -- {dim}")
        add("  " + HDR)
        for v in vals:
            if dim == "gap bucket":
                lo, hi = v.split("-") if "-" in v else (v.replace("+", ""), "99")
                m = df["gap_pct"].between(float(lo), float(hi))
            elif dim == "risk band":
                if v.endswith("+"):
                    m = df["risk_pct"] >= float(v[:-1])
                else:
                    lo, hi = v.split("-")
                    m = df["risk_pct"].between(float(lo), float(hi))
            elif dim == "dow":
                m = df["dow"] == v
            else:
                if v.startswith("<"):
                    m = df["entry"] < float(v[1:])
                elif v.endswith("+"):
                    m = df["entry"] >= float(v[:-1])
                else:
                    lo, hi = v.split("-")
                    m = df["entry"].between(float(lo), float(hi))
            s = score(df[m])
            if s["IS_n"] and s["OOS_n"]:
                add("  " + fmt_row(v, s))
        add("")

    # ---- 2. full entry-combo grid ---------------------------------------
    dims = _dims()
    add(f"### 2. Entry-combo grid (gap x wait x SL-risk x dow x price), n>={args.min_side}/side")
    rows = []
    for gk, gm in dims["gap"].items():
        for wk, wm in dims["wait"].items():
            for rk, rm in dims["risk"].items():
                for dk, dm in dims["dow"].items():
                    for pk, pm in dims["price"].items():
                        m = gm & wm & rm & dm & pm
                        di = df[m]
                        if len(di) < 2 * args.min_side:
                            continue
                        s = score(di)
                        if s["IS_n"] < args.min_side or s["OOS_n"] < args.min_side:
                            continue
                        s["combo"] = f"gap={gk} wait={wk} risk={rk} dow={dk} price={pk}"
                        rows.append(s)
    grid = pd.DataFrame(rows)
    if grid.empty:
        add("  (no combos pass the sample gate)")
    else:
        # balanced rank: robustness + accuracy + return, rank-summed
        grid["rank_PF"] = grid["min_netPF"].rank(ascending=False, method="min")
        grid["rank_W"] = grid["min_win"].rank(ascending=False, method="min")
        grid["rank_N"] = grid["min_net%"].rank(ascending=False, method="min")
        grid["balanced"] = grid[["rank_PF", "rank_W", "rank_N"]].sum(axis=1)

        add(f"  eligible combos: {len(grid)}")
        add("\n  2a. Top 20 by worst-side netPF (robustness):")
        add("  " + HDR)
        for _, s in grid.sort_values("min_netPF", ascending=False).head(20).iterrows():
            add("  " + fmt_row(s["combo"], s))

        add("\n  2b. Top 15 by worst-side WIN RATE among combos with minPF>=1.5 (accuracy):")
        add("  " + HDR)
        sub = grid[grid["min_netPF"] >= 1.5]
        for _, s in sub.sort_values("min_win", ascending=False).head(15).iterrows():
            add("  " + fmt_row(s["combo"], s))

        add("\n  2c. Top 15 by worst-side NET AVG% among combos with minPF>=1.5 (return):")
        add("  " + HDR)
        for _, s in sub.sort_values("min_net%", ascending=False).head(15).iterrows():
            add("  " + fmt_row(s["combo"], s))

        add("\n  2d. Top 15 by BALANCED rank (rank-sum of minPF + minWin + minNet%, lower=better):")
        add("  " + HDR)
        for _, s in grid.sort_values("balanced").head(15).iterrows():
            add("  " + fmt_row(s["combo"], s))

        # ---- 3. TP overlay on baseline + top balanced combos -------------
        tps = [float(x) for x in args.tp.split(",")]
        add(f"\n### 3. TP overlay (ret capped at TP — LOWER BOUND, see docstring), TPs={tps}")
        add("  3a. Baseline with TP:")
        add(f"  {'TP':>6} {'IS_n':>5} {'ISwin':>6} {'ISPF':>6} {'ISnet%':>7} "
            f"{'OOS_n':>6} {'OOSwin':>7} {'OOSPF':>6} {'OOSnet%':>8} {'minPF':>6} {'minW':>6}")
        for tp in tps:
            s = score(cap_tp(df, tp))
            add(f"  {tp:>6.1f} {s['IS_n']:>5} {s['IS_win']:>6.1f} {s['IS_netPF']:>6.2f} {s['IS_net%']:>7.2f} "
                f"{s['OOS_n']:>6} {s['OOS_win']:>7.1f} {s['OOS_netPF']:>6.2f} {s['OOS_net%']:>8.2f} "
                f"{s['min_netPF']:>6.2f} {s['min_win']:>6.1f}")

        add("\n  3b. Top-8 balanced entry combos x TP (minPF / minWin / minNet%):")
        add(f"  {'combo':<58} " + " ".join(f"{f'TP{tp:g}':>16}" for tp in tps))
        for _, s0 in grid.sort_values("balanced").head(8).iterrows():
            parts = dict(p.split("=", 1) for p in s0["combo"].split(" "))
            m = (dims["gap"][parts["gap"]] & dims["wait"][parts["wait"]]
                 & dims["risk"][parts["risk"]] & dims["dow"][parts["dow"]]
                 & dims["price"][parts["price"]])
            sub_c = df[m]
            cells = []
            for tp in tps:
                st = score(cap_tp(sub_c, tp))
                cells.append(f"{st['min_netPF']:>5.2f}/{st['min_win']:>4.1f}/{st['min_net%']:>5.1f}")
            add(f"  {s0['combo']:<58} " + " ".join(f"{c:>16}" for c in cells))

        # ---- 4. anatomy: what happens after entry (not filterable) --------
        add("\n### 4. Exit-side anatomy (informational — cannot be filtered at entry)")
        add("  4a. Trail lag (EMA9-break -> SL hit), IS/OOS:")
        add("  " + HDR)
        for lab, m in [("lag=1", df["trail_lag"] == 1), ("lag=2", df["trail_lag"] == 2),
                       ("lag=3-4", df["trail_lag"].between(3, 4)), ("lag>=5", df["trail_lag"] >= 5)]:
            s = score(df[m])
            if s["IS_n"] and s["OOS_n"]:
                add("  " + fmt_row(lab, s))
        add("  4b. Hold days (outcome), IS/OOS:")
        add("  " + HDR)
        for lab, m in [("hold 1-4", df["hold_days"] <= 4), ("hold 5-7", df["hold_days"].between(5, 7)),
                       ("hold 8-11", df["hold_days"].between(8, 11)),
                       ("hold 12-19", df["hold_days"].between(12, 19)), ("hold 20+", df["hold_days"] >= 20)]:
            s = score(df[m])
            if s["IS_n"] and s["OOS_n"]:
                add("  " + fmt_row(lab, s))
        w = df[df["ret_pct"] > 0]["ret_pct"]
        add(f"  4c. Winner return percentiles: p25={w.quantile(.25):.1f}%  p50={w.quantile(.5):.1f}%  "
            f"p75={w.quantile(.75):.1f}%  p90={w.quantile(.9):.1f}%  max={w.max():.1f}%")
        add(f"  4d. Loser return percentiles: p10={df[df.ret_pct<0].ret_pct.quantile(.1):.1f}%  "
            f"p50={df[df.ret_pct<0].ret_pct.quantile(.5):.1f}%  "
            f"p90={df[df.ret_pct<0].ret_pct.quantile(.9):.1f}%")

        # ---- 4.5 robustness of the finalists ------------------------------
        add("\n### 4.5 Robustness checks on finalists (legs, leave-one-year-out, Q2-dependence)")
        mw = df["dow"].isin(["Mon", "Wed"])
        p100 = df["entry"].between(100, 2000)
        finalists = {
            "F1 top: Mon+Wed x wait<=4 x p100-2k": df[mw & (df["wait_days"] <= 4) & p100],
            "F2 Mon+Wed solo": df[mw],
            "F3 Mon+Wed x p100-2k": df[mw & p100],
            "F4 Mon+Wed x wait<=5 x p100-2k": df[mw & (df["wait_days"] <= 5) & p100],
            "F5 p100-2k x wait<=4": df[p100 & (df["wait_days"] <= 4)],
            "F6 Mon+Wed x risk4-8": df[mw & df["risk_pct"].between(4, 8)],
            "F7 gap 5-5.5 solo": df[df["gap_pct"] < 5.5],
            "F8 risk 4-8 solo": df[df["risk_pct"].between(4, 8)],
        }
        add("  " + HDR)
        for lab, d in finalists.items():
            add("  " + fmt_row(lab, score(d)))
        add("\n  Leg decomposition of F1 (which leg carries which side):")
        add("  " + HDR)
        for lab, d in [
            ("Mon only x wait<=4 x p100-2k", df[(df["dow"] == "Mon") & (df["wait_days"] <= 4) & p100]),
            ("Wed only x wait<=4 x p100-2k", df[(df["dow"] == "Wed") & (df["wait_days"] <= 4) & p100]),
            ("DOW solo: Mon", df[df["dow"] == "Mon"]),
            ("DOW solo: Wed", df[df["dow"] == "Wed"]),
        ]:
            add("  " + fmt_row(lab, score(d)))
        add("\n  Leave-one-year-out (does the combo survive losing its best year?):")
        add("  " + HDR)
        f1 = finalists["F1 top: Mon+Wed x wait<=4 x p100-2k"]
        for y in (2024, 2025, 2026):
            add("  " + fmt_row(f"F1 minus {y}", score(f1[f1["year"] != y])))
            add("  " + fmt_row(f"baseline minus {y}", score(df[df["year"] != y])))
        add("\n  Q2-dependence (2024Q2+2026Q2 are the two mega-rally quarters):")
        add("  " + HDR)
        for lab, d in [("baseline", df), ("Mon+Wed", df[mw]), ("F1 top", f1)]:
            add("  " + fmt_row(f"{lab} excl 2024Q2+2026Q2", score(d[~d["quarter"].isin(["2024Q2", "2026Q2"])])))

        # ---- 5. year table for the balanced winner -----------------------
        top = grid.sort_values("balanced").iloc[0]
        parts = dict(p.split("=", 1) for p in top["combo"].split(" "))
        m = (dims["gap"][parts["gap"]] & dims["wait"][parts["wait"]]
             & dims["risk"][parts["risk"]] & dims["dow"][parts["dow"]]
             & dims["price"][parts["price"]])
        add(f"\n### 5. Balanced-winner combo [{top['combo']}] — by year/quarter")
        add(f"{'seg':>8} {'n':>5} {'win%':>6} {'netPF':>6} {'net%':>7} {'sl%':>5}")
        for y, g in df[m].groupby("year"):
            add(f"{y:>8} {len(g):>5} {_win(g):>6.1f} {_netpf(g):>6.2f} {_net(g):>7.2f} "
                f"{(g['outcome']=='SL_HIT').mean()*100:>5.1f}")
        for q, g in df[m].groupby("quarter"):
            if len(g) >= 15:
                add(f"{q:>8} {len(g):>5} {_win(g):>6.1f} {_netpf(g):>6.2f} {_net(g):>7.2f} "
                    f"{(g['outcome']=='SL_HIT').mean()*100:>5.1f}")

    print("\n".join(out))
