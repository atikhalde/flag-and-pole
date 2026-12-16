#!/usr/bin/env python3
"""Stage 3B winner/SL/target edge search on a derived trade table.

Focus per the analysis brief:
  1. WINNERS — anatomy of every winning trade (size, R-multiple, hold, features).
  2. SMALL SL — entry-side grids over the initial risk band (entry -> swing-low
     SL), especially risk <= 5% / <= 6%.
  3. BIG TARGETS — TP overlay by capping returns (lower bound, see below) plus
     winner percentiles for target sizing.
  4. WIN RATES — every ranking reports worst-side (IS/OOS) win rate alongside
     netPF and avg net%.

TP truncation note: ret' = min(ret, TP). Trades whose final return exceeds TP
are capped exactly (price touched TP before the real exit); trades that touched
TP earlier but exited lower are counted at their real exit — so all TP figures
are a LOWER BOUND on a real take-profit (a real TP can only add wins).

Usage:
  python scripts/winner_edge.py --csv output/backtest/trades_5y_v3_derived.csv \
      [--min-side 30] [--tp 10,15,20,25,30]
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

COST = 0.25


def win(d: pd.DataFrame) -> float:
    return float((d["ret_pct"] > 0).mean() * 100) if len(d) else float("nan")


def net(d: pd.DataFrame, col: str = "net_ret") -> float:
    return float(d[col].mean()) if len(d) else float("nan")


def netpf(d: pd.DataFrame, col: str = "net_ret") -> float:
    if not len(d):
        return float("nan")
    pos = float(d.loc[d[col] > 0, col].sum())
    neg = float(-d.loc[d[col] < 0, col].sum())
    if neg <= 0:
        return 99.9 if pos > 0 else 0.0
    return pos / neg


def split(d: pd.DataFrame):
    return d[d["is_oos"].str.startswith("IS")], d[d["is_oos"].str.startswith("OOS")]


def score(d: pd.DataFrame) -> dict:
    di, do = split(d)
    return {
        "n": len(d), "IS_n": len(di), "OOS_n": len(do),
        "IS_win": win(di), "OOS_win": win(do),
        "IS_netPF": netpf(di), "OOS_netPF": netpf(do),
        "IS_net%": net(di), "OOS_net%": net(do),
        "min_netPF": min(netpf(di), netpf(do)),
        "min_win": min(win(di), win(do)),
        "min_net%": min(net(di), net(do)),
    }


def cap_tp(d: pd.DataFrame, tp: float) -> pd.DataFrame:
    d = d.copy()
    d["ret_pct"] = np.minimum(d["ret_pct"], tp)
    d["net_ret"] = d["ret_pct"] - COST
    return d


HDR = (
    f"{'combo':<52} {'ISn':>4} {'ISw%':>5} {'ISPF':>5} {'ISnet%':>6} "
    f"{'On':>4} {'Ow%':>5} {'OPF':>5} {'Onet%':>6} {'minPF':>5} {'minW':>5} {'minN%':>6}"
)


def fmt(lab: str, s: dict) -> str:
    return (
        f"{lab:<52} {s['IS_n']:>4} {s['IS_win']:>5.1f} {s['IS_netPF']:>5.2f} {s['IS_net%']:>6.2f} "
        f"{s['OOS_n']:>4} {s['OOS_win']:>5.1f} {s['OOS_netPF']:>5.2f} {s['OOS_net%']:>6.2f} "
        f"{s['min_netPF']:>5.2f} {s['min_win']:>5.1f} {s['min_net%']:>6.2f}"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--min-side", type=int, default=30)
    ap.add_argument("--tp", default="10,15,20,25,30")
    args = ap.parse_args()

    df = pd.read_csv(args.csv)
    out: list[str] = []
    add = out.append
    base = score(df)

    add("=" * 130)
    add("STAGE 3B WINNER / SMALL-SL / BIG-TARGET EDGE SEARCH (IS=2022-24 / OOS=2025-26)")
    add("=" * 130)
    add(f"source: {args.csv}  n={len(df)}  cost={COST}%  min-side={args.min_side}")
    add(f"baseline: IS n{base['IS_n']} win {base['IS_win']:.1f}% netPF {base['IS_netPF']:.2f} "
        f"net {base['IS_net%']:.2f}% | OOS n{base['OOS_n']} win {base['OOS_win']:.1f}% "
        f"netPF {base['OOS_netPF']:.2f} net {base['OOS_net%']:.2f}% | "
        f"minPF {base['min_netPF']:.2f} minW {base['min_win']:.1f} minN {base['min_net%']:.2f}")
    add("")

    # ---- 1. Winners anatomy ----------------------------------------------
    w = df[df["ret_pct"] > 0]
    l = df[df["ret_pct"] <= 0]
    add("### 1. Every winning trade — anatomy")
    add(f"  winners {len(w)}/{len(df)} ({len(w)/len(df)*100:.1f}%)  sum={w.ret_pct.sum():.0f}%  "
        f"avg={w.ret_pct.mean():.2f}%  median={w.ret_pct.median():.2f}%")
    add(f"  winner percentiles: p10={w.ret_pct.quantile(.1):.1f}  p25={w.ret_pct.quantile(.25):.1f}  "
        f"p50={w.ret_pct.quantile(.5):.1f}  p75={w.ret_pct.quantile(.75):.1f}  "
        f"p90={w.ret_pct.quantile(.9):.1f}  max={w.ret_pct.max():.1f}")
    add(f"  big winners: >=10%: {(w.ret_pct>=10).sum()} ({(w.ret_pct>=10).sum()/len(w)*100:.0f}% of wins, "
        f"sum {w.loc[w.ret_pct>=10,'ret_pct'].sum():.0f}%) | >=20%: {(w.ret_pct>=20).sum()} | "
        f">=30%: {(w.ret_pct>=30).sum()}")
    add(f"  R-multiple (ret / initial risk): winners avg {w.r_mult.mean():.2f}R med {w.r_mult.median():.2f}R | "
        f"losers avg {l.r_mult.mean():.2f}R | all avg {df.r_mult.mean():.2f}R")
    add(f"  losers: n={len(l)} sum={l.ret_pct.sum():.0f}% avg={l.ret_pct.mean():.2f}% "
        f"worst={l.ret_pct.min():.1f}%  (SL-hit share {(l.outcome=='SL_HIT').mean()*100:.0f}%)")
    add("")
    add("  Winners by feature (share of all winners, and win-rate of the segment):")
    add(f"  {'feature':<24} {'n_seg':>5} {'wins':>5} {'win%':>6} {'avg_win%':>9} {'sum%':>8}")
    feats = [
        ("wait=1", df.wait_days == 1), ("wait=2-3", df.wait_days.between(2, 3)),
        ("wait=4-5", df.wait_days.between(4, 5)),
        ("risk<5 (SL<=5%)", df.risk_pct < 5), ("risk 5-6 (SL<=6%)", df.risk_pct.between(5, 6)),
        ("risk>=6", df.risk_pct >= 6),
        ("gap 5-6", df.gap_pct < 6), ("gap 6-8", df.gap_pct >= 6),
        ("dow=Wed", df.dow == "Wed"), ("dow=Mon", df.dow == "Mon"),
        ("price 100-500", df.entry.between(100, 500)),
        ("price 500-2k", df.entry.between(500, 2000)),
        ("hold>=12", df.hold_days >= 12), ("hold<12", df.hold_days < 12),
        ("trail_lag>=3", df.trail_lag >= 3), ("trail_lag<3", df.trail_lag < 3),
    ]
    for lab, m in feats:
        seg = df[m]
        if not len(seg):
            continue
        nw = int((seg.ret_pct > 0).sum())
        add(f"  {lab:<24} {len(seg):>5} {nw:>5} {nw/len(seg)*100:>5.1f}% "
            f"{seg.loc[seg.ret_pct>0,'ret_pct'].mean() if nw else 0:>8.1f} "
            f"{seg.ret_pct.sum():>7.0f}")
    add("")
    add("  Top-15 winners by return:")
    cols = ["symbol", "entry_date", "gap_pct", "wait_days", "risk_pct", "r_mult",
            "ret_pct", "hold_days", "dow", "outcome"]
    add("  " + df.nlargest(15, "ret_pct")[cols].to_string(index=False))

    # ---- 2. Single-dimension IS/OOS (SL-focused) -------------------------
    add("\n### 2. Single-dimension IS/OOS detail — small-SL focus")
    add("  " + HDR)
    bands = [
        ("risk 1-2 (SL<=2%)", df.risk_pct.between(1, 2)),
        ("risk 2-3", df.risk_pct.between(2, 3)),
        ("risk 3-4", df.risk_pct.between(3, 4)),
        ("risk 4-5", df.risk_pct.between(4, 5)),
        ("risk 5-6", df.risk_pct.between(5, 6)),
        ("risk 6-8", df.risk_pct.between(6, 8)),
        ("risk 8+", df.risk_pct >= 8),
        ("AGG: risk <5 (SL<=5%)", df.risk_pct < 5),
        ("AGG: risk <6 (SL<=6%)", df.risk_pct < 6),
        ("AGG: risk 3-6", df.risk_pct.between(3, 6)),
        ("AGG: risk 4-6", df.risk_pct.between(4, 6)),
        ("AGG: risk 2-6", df.risk_pct.between(2, 6)),
        ("AGG: risk <=5 & >=3", df.risk_pct.between(3, 5)),
    ]
    for lab, m in bands:
        s = score(df[m])
        if s["IS_n"] and s["OOS_n"]:
            add("  " + fmt(lab, s))
    add("  -- wait / gap / dow / price")
    add("  " + HDR)
    others = [
        ("wait=1", df.wait_days == 1), ("wait<=3", df.wait_days <= 3),
        ("wait<=4", df.wait_days <= 4), ("wait 2-3", df.wait_days.between(2, 3)),
        ("wait 3-4", df.wait_days.between(3, 4)),
        ("gap 5-5.5", df.gap_pct < 5.5), ("gap 5-6", df.gap_pct < 6),
        ("gap 6-8", df.gap_pct >= 6),
        ("dow=Wed", df.dow == "Wed"), ("dow=Mon", df.dow == "Mon"),
        ("price 100-500", df.entry.between(100, 500)),
        ("price 500-2k", df.entry.between(500, 2000)),
        ("price>=100 & <=2k", df.entry.between(100, 2000)),
    ]
    for lab, m in others:
        s = score(df[m])
        if s["IS_n"] and s["OOS_n"]:
            add("  " + fmt(lab, s))

    # ---- 3. Combination grid --------------------------------------------
    g_m = {"any": pd.Series(True, index=df.index), "<6": df.gap_pct < 6,
           "<5.5": df.gap_pct < 5.5, "5-6": df.gap_pct.between(5, 6),
           "5-7": df.gap_pct.between(5, 7), "6-8": df.gap_pct.between(6, 8)}
    w_m = {"any": pd.Series(True, index=df.index), "<=1": df.wait_days <= 1,
           "<=2": df.wait_days <= 2, "<=3": df.wait_days <= 3, "<=4": df.wait_days <= 4}
    r_m = {"any": pd.Series(True, index=df.index),
           "<5": df.risk_pct < 5, "<6": df.risk_pct < 6,
           "3-6": df.risk_pct.between(3, 6), "4-6": df.risk_pct.between(4, 6),
           "2-6": df.risk_pct.between(2, 6), "3-5": df.risk_pct.between(3, 5),
           "4-8": df.risk_pct.between(4, 8), ">=6": df.risk_pct >= 6}
    d_m = {"any": pd.Series(True, index=df.index), "Wed": df.dow == "Wed",
           "Mon": df.dow == "Mon"}
    p_m = {"any": pd.Series(True, index=df.index),
           "100-500": df.entry.between(100, 500),
           "500-2k": df.entry.between(500, 2000),
           "100-2k": df.entry.between(100, 2000)}

    add(f"\n### 3. Entry-combo grid (gap x wait x SL-risk x dow x price), n>={args.min_side}/side")
    rows = []
    for gk, gm in g_m.items():
        for wk, wm in w_m.items():
            for rk, rm in r_m.items():
                for dk, dm in d_m.items():
                    for pk, pm in p_m.items():
                        di = df[gm & wm & rm & dm & pm]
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
        grid["rank_PF"] = grid["min_netPF"].rank(ascending=False, method="min")
        grid["rank_W"] = grid["min_win"].rank(ascending=False, method="min")
        grid["rank_N"] = grid["min_net%"].rank(ascending=False, method="min")
        grid["balanced"] = grid[["rank_PF", "rank_W", "rank_N"]].sum(axis=1)
        add(f"  eligible combos: {len(grid)}")

        add("\n  3a. Top 20 by worst-side netPF:")
        add("  " + HDR)
        for _, s in grid.sort_values("min_netPF", ascending=False).head(20).iterrows():
            add("  " + fmt(s["combo"], s))

        add(f"\n  3b. Top 15 by worst-side WIN RATE among minPF>=2.0:")
        add("  " + HDR)
        for _, s in grid[grid.min_netPF >= 2.0].sort_values("min_win", ascending=False).head(15).iterrows():
            add("  " + fmt(s["combo"], s))

        add("\n  3c. Top 15 by worst-side NET AVG% among minPF>=2.0:")
        add("  " + HDR)
        for _, s in grid[grid.min_netPF >= 2.0].sort_values("min_net%", ascending=False).head(15).iterrows():
            add("  " + fmt(s["combo"], s))

        add("\n  3d. Top 15 by BALANCED rank (rank-sum minPF+minWin+minNet%):")
        add("  " + HDR)
        for _, s in grid.sort_values("balanced").head(15).iterrows():
            add("  " + fmt(s["combo"], s))

        # ---- 4. TP overlay (big targets) --------------------------------
        tps = [float(x) for x in args.tp.split(",")]
        add(f"\n### 4. TP overlay (ret capped at TP — LOWER BOUND), TPs={tps}")
        add(f"  {'TP':>6} {'ISwin':>6} {'ISPF':>6} {'ISnet%':>7} {'OOSwin':>7} {'OOSPF':>6} "
            f"{'OOSnet%':>8} {'minPF':>6} {'minW':>6} {'minN%':>6}")
        for tp in tps:
            s = score(cap_tp(df, tp))
            add(f"  {tp:>6.0f} {s['IS_win']:>6.1f} {s['IS_netPF']:>6.2f} {s['IS_net%']:>7.2f} "
                f"{s['OOS_win']:>7.1f} {s['OOS_netPF']:>6.2f} {s['OOS_net%']:>8.2f} "
                f"{s['min_netPF']:>6.2f} {s['min_win']:>6.1f} {s['min_net%']:>6.2f}")

        add("\n  4b. Top-8 balanced combos x TP (minPF/minWin/minNet%):")
        add(f"  {'combo':<52} " + " ".join(f"{f'TP{tp:g}':>17}" for tp in tps))
        for _, s0 in grid.sort_values("balanced").head(8).iterrows():
            parts = dict(p.split("=", 1) for p in s0["combo"].split(" "))
            m = (g_m[parts["gap"]] & w_m[parts["wait"]] & r_m[parts["risk"]]
                 & d_m[parts["dow"]] & p_m[parts["price"]])
            cells = []
            for tp in tps:
                st = score(cap_tp(df[m], tp))
                cells.append(f"{st['min_netPF']:>5.2f}/{st['min_win']:>4.1f}/{st['min_net%']:>5.1f}")
            add(f"  {s0['combo']:<52} " + " ".join(f"{c:>17}" for c in cells))

        # ---- 5. Robustness of the balanced winner ------------------------
        top = grid.sort_values("balanced").iloc[0]
        parts = dict(p.split("=", 1) for p in top["combo"].split(" "))
        m = (g_m[parts["gap"]] & w_m[parts["wait"]] & r_m[parts["risk"]]
             & d_m[parts["dow"]] & p_m[parts["price"]])
        tw = df[m]
        add(f"\n### 5. Robustness of balanced winner [{top['combo']}] (n={len(tw)})")
        add("  " + HDR)
        for y in sorted(df.year.unique()):
            add("  " + fmt(f"year {y}", score(tw[tw.year == y])))
        add("  " + HDR)
        for y in sorted(df.year.unique()):
            add("  " + fmt(f"baseline year {y}", score(df[df.year == y])))
        add("\n  leave-one-year-out:")
        add("  " + HDR)
        for y in sorted(df.year.unique()):
            add("  " + fmt(f"winner minus {y}", score(tw[tw.year != y])))
        add("\n  excluding 2024Q2+2026Q2 (mega-rally quarters):")
        add("  " + HDR)
        add("  " + fmt("winner excl Q2s", score(tw[~tw.quarter.isin(["2024Q2", "2026Q2"])])))
        add("  " + fmt("baseline excl Q2s", score(df[~df.quarter.isin(["2024Q2", "2026Q2"])])))
        add(f"\n  winner year table:")
        add(f"  {'seg':>8} {'n':>4} {'win%':>6} {'netPF':>6} {'net%':>7} {'sl%':>5} {'avgR':>5}")
        for y, gy in tw.groupby("year"):
            add(f"  {y:>8} {len(gy):>4} {win(gy):>5.1f}% {netpf(gy):>6.2f} {net(gy):>6.2f}% "
                f"{(gy.outcome=='SL_HIT').mean()*100:>4.0f}% {gy.r_mult.mean():>5.2f}")

    print("\n".join(out))
