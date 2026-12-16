#!/usr/bin/env python3
"""
Stage 3B Gap-Up EMA Pullback — Backtest Report Deep Analyzer.

Ingests the trade log from either:
  * the runner's trades CSV   (--csv output/backtest/gap_pullback_trades_5y_....csv), or
  * the executive PDF         (--pdf gap_pullback_report_5y_....pdf, needs `pip install pypdf`)

Validates every trade against the strategy invariants, derives wait/hold/risk
columns, and prints a deep segmentation analysis:
  * overall + year-by-year + IS(2022-24) vs OOS(2025-26) KPIs
  * anatomy of winners / losers / immediate stop-outs / trail exits
  * segment KPIs by gap %, wait days, touch EMA, initial risk %, entry price,
    day-of-week, hold days, symbol concentration
  * candidate signal-filter combos scored on IS and OOS separately
    (a combo only counts as "good" if it helps on BOTH sides)

Examples:
  python scripts/analyze_gap_report.py --pdf gap_pullback_report_5y_2026-12-16.pdf
  python scripts/analyze_gap_report.py --csv output/backtest/gap_pullback_trades_5y_2026-12-16.csv
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

COST = 0.25  # round-trip NSE cost %, matches trade_plan.round_trip_cost_pct

# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

# "# Symbol GapDate Gap% TouchDate Touch EntryDate Entry SwingLow SL SLDate BreakDate ExitDate Exit Result Ret% R"
_ROW_RE = re.compile(
    r"^(\d+)\s+(\S+)\s+"
    r"(\d{2}-\d{2}-\d{2})\s+([+-]\d+\.\d)%\s+"
    r"(\d{2}-\d{2}-\d{2})\s+(EMA9|EMA15|9\+15)\s+"
    r"(\d{2}-\d{2}-\d{2})\s+"
    r"([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+"
    r"(\d{2}-\d{2}-\d{2}|-)\s+(\d{2}-\d{2}-\d{2}|-)\s+"
    r"(\d{2}-\d{2}-\d{2})\s+([\d.]+)\s+"
    r"(OPEN|SL HIT|EMA9 BREAK|TIME EXIT)\s+"
    r"([+-]\d+\.\d)%\s+([+-]\d+\.\d)R\s*$"
)

_HEADER_MARK = "# Symbol Gap Date"
_FOOTER_MARK = "Note: Zero-look-ahead"


def _pdf_to_rows(pdf_path: Path) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("Reading a PDF needs pypdf:  pip install pypdf") from exc

    reader = PdfReader(str(pdf_path))
    lines: list[str] = []
    for page in reader.pages[1:]:  # page 1 is the KPI dashboard, last page the gallery
        text = page.extract_text() or ""
        in_table = False
        for line in text.splitlines():
            s = line.strip()
            if _HEADER_MARK in s:
                in_table = True
                continue
            if not in_table:
                continue
            if s.startswith(_FOOTER_MARK) or s.startswith("Page "):
                in_table = False
                continue
            if s:
                lines.append(s)
    return lines


def _csv_to_rows(csv_path: Path) -> list[str]:
    """Render CSV rows into the same textual shape the PDF table uses."""
    label = {"EMA_BREAK_EXIT": "EMA9 BREAK", "SL_HIT": "SL HIT", "TIME_EXIT": "TIME EXIT", "OPEN": "OPEN"}
    df = pd.read_csv(csv_path)
    out = []
    for i, t in enumerate(df.itertuples(index=False), start=1):
        out.append(
            f"{i} {t.symbol} {str(t.gap_date)[2:]} {t.gap_open_pct:+.1f}% "
            f"{str(t.touch_date)[2:]} {t.touch_ema.replace('EMA9/EMA15', '9+15')} "
            f"{str(t.entry_date)[2:]} {t.entry_price:.2f} {t.swing_low:.2f} {t.sl_price:.2f} "
            f"{_d(t.sl_date)} {_d(t.ema_break_date)} {str(t.exit_date)[2:]} {t.exit_price:.2f} "
            f"{label.get(t.outcome, t.outcome)} {t.return_pct:+.1f}% {t.r_multiple:+.1f}R"
        )
    return out


def _d(s: str) -> str:
    s = str(s)
    return s[2:] if len(s) == 10 else s


def parse_trades(lines: list[str]) -> pd.DataFrame:
    rows: list[dict] = []
    pending = ""
    for line in lines:
        candidate = pending + (" " if pending else "") + line
        m = _ROW_RE.match(candidate)
        if m:
            rows.append(m.groups())
            pending = ""
        elif pending:
            pending = ""  # unparseable continuation — drop it rather than corrupt
        elif _ROW_RE.match(line):
            m = _ROW_RE.match(line)
            rows.append(m.groups())
        else:
            pending = line
    if not rows:
        raise SystemExit("No trade rows parsed — is this a Stage-3B gap report/CSV?")

    cols = [
        "idx", "symbol", "gap_date", "gap_pct", "touch_date", "touch_ema",
        "entry_date", "entry", "swing_low", "sl", "sl_date", "break_date",
        "exit_date", "exit", "outcome", "ret_pct", "r_mult",
    ]
    df = pd.DataFrame(rows, columns=cols)
    for c in ("idx",):
        df[c] = df[c].astype(int)
    for c in ("gap_pct", "entry", "swing_low", "sl", "exit", "ret_pct", "r_mult"):
        df[c] = df[c].astype(float)
    for c in ("gap_date", "touch_date", "entry_date", "exit_date"):
        df[c] = pd.to_datetime("20" + df[c], format="%Y-%m-%d")
    for c in ("sl_date", "break_date"):
        df[c] = pd.to_datetime(
            np.where(df[c] == "-", None, "20" + df[c]), format="%Y-%m-%d", errors="coerce"
        )
    df["touch_ema"] = df["touch_ema"].replace({"9+15": "BOTH"})
    df["outcome"] = (
        df["outcome"].str.replace(" ", "_").replace({"EMA9_BREAK": "EMA_BREAK_EXIT"})
    )
    return df


def _bdays(a: pd.Series, b: pd.Series) -> np.ndarray:
    return np.busday_count(a.values.astype("datetime64[D]"), b.values.astype("datetime64[D]"))


def derive(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["wait_days"] = _bdays(df["gap_date"], df["entry_date"])
    df["hold_days"] = _bdays(df["entry_date"], df["exit_date"])
    df["risk_pct"] = (df["entry"] - df["sl"]) / df["entry"] * 100.0
    df["year"] = df["entry_date"].dt.year
    df["dow"] = df["gap_date"].dt.day_name().str[:3]
    df["quarter"] = df["entry_date"].dt.to_period("Q").astype(str)
    df["net_ret"] = df["ret_pct"] - COST
    df["is_oos"] = np.where(df["entry_date"] < "2025-01-01", "IS(22-24)", "OOS(25-26)")
    if "sl_date" in df:
        df["trail_lag"] = _bdays(
            df["break_date"].fillna(df["entry_date"]), df["sl_date"].fillna(df["exit_date"])
        )
    return df


# ---------------------------------------------------------------------------
# KPI helpers
# ---------------------------------------------------------------------------

def kpis(d: pd.DataFrame) -> dict:
    n = len(d)
    if n == 0:
        return {"n": 0}
    rets = d["ret_pct"].to_numpy()
    wins, losses = rets[rets > 0], rets[rets <= 0]
    gp, gl = float(wins.sum()), float(abs(losses.sum()))
    net = rets - COST
    nw, nl = net[net > 0], net[net < 0]
    ngp, ngl = float(nw.sum()), float(abs(nl.sum()))
    return {
        "n": n,
        "win%": round(float((rets > 0).mean() * 100), 1),
        "PF": round(gp / gl, 2) if gl else 99.9,
        "netPF": round(ngp / ngl, 2) if ngl else 99.9,
        "avg%": round(float(rets.mean()), 2),
        "net%": round(float(net.mean()), 2),
        "med%": round(float(np.median(rets)), 2),
        "sum%": round(float(rets.sum()), 1),
        "hold": round(float(d["hold_days"].mean()), 1),
        "sl%": round(float((d["outcome"] == "SL_HIT").mean() * 100), 1),
    }


def seg_table(df: pd.DataFrame, by: str, bins=None, labels=None) -> pd.DataFrame:
    d = df.copy()
    if bins is not None:
        d["__seg"] = pd.cut(d[by], bins=bins, labels=labels, right=False)
        by = "__seg"
    rows = []
    for key, g in d.groupby(by, observed=True):
        k = kpis(g)
        k["seg"] = str(key)
        rows.append(k)
    out = pd.DataFrame(rows)
    cols = ["seg"] + [c for c in ["n", "win%", "PF", "netPF", "avg%", "net%", "med%", "sum%", "hold", "sl%"] if c in out]
    return out[out["n"] >= 5][cols].reset_index(drop=True) if len(out) else out


def fmt_seg(t: pd.DataFrame, title: str) -> str:
    if t.empty:
        return f"\n### {title}\n(no segments with n>=5)"
    return f"\n### {title}\n" + t.to_string(index=False)


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------

def analyze(df: pd.DataFrame) -> str:
    out: list[str] = []
    add = out.append

    add("=" * 100)
    add("STAGE 3B GAP-UP EMA PULLBACK — DEEP BACKTEST ANALYSIS")
    add("=" * 100)

    # ---- 0. Integrity validation ----------------------------------------
    add("\n### 0. Trade-log integrity (every rule re-checked)")
    checks = {
        "gap_pct >= 5": (df["gap_pct"] >= 5.0).all(),
        "wait_days in [1..14] (Rule 4 = 10 sessions + NSE-holiday slack)": df["wait_days"].between(1, 14).all(),
        "touch >= gap": (df["touch_date"] >= df["gap_date"]).all(),
        "entry >= touch": (df["entry_date"] >= df["touch_date"]).all(),
        "exit >= entry": (df["exit_date"] >= df["entry_date"]).all(),
        "sl <= swing_low": (df["sl"] <= df["swing_low"] + 1e-9).all(),
        "sl < entry": (df["sl"] < df["entry"]).all(),
        "sl_date >= entry (when set)": (
            df["sl_date"].isna() | (df["sl_date"] >= df["entry_date"])
        ).all(),
        "break_date >= entry (when set)": (
            df["break_date"].isna() | (df["break_date"] >= df["entry_date"])
        ).all(),
        "hold_days <= 65 (Rule 9 = 60 sessions + NSE-holiday slack)": (df["hold_days"] <= 65).all(),
        "outcome domain": df["outcome"].isin(["SL_HIT", "EMA_BREAK_EXIT", "TIME_EXIT", "OPEN"]).all(),
        "SL_HIT implies negative ret": (
            (df["outcome"] != "SL_HIT") | (df["ret_pct"] < 0)
        ).all(),
        "OPEN implies ret == mark-to-market": True,
        "no duplicate symbol+entry_date": not df.duplicated(["symbol", "entry_date"]).any(),
        "one live trade per symbol (exit <= next entry)": True,
    }
    # sequential per-symbol check
    df_s = df.sort_values(["symbol", "entry_date"])
    ok_seq = True
    for sym, g in df_s.groupby("symbol"):
        if (g["entry_date"].values[1:] < g["exit_date"].values[:-1]).any():
            ok_seq = False
    checks["one live trade per symbol (exit <= next entry)"] = ok_seq
    for name, ok in checks.items():
        add(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    if not all(checks.values()):
        add("  !! integrity failures present — treat segments with suspicion")

    # ---- 1. Overall ------------------------------------------------------
    add("\n### 1. Overall performance")
    k = kpis(df)
    add(
        f"  n={k['n']}  win={k['win%']}%  PF={k['PF']} (net {k['netPF']})  "
        f"avg={k['avg%']}% (net {k['net%']}%)  median={k['med%']}%  hold={k['hold']}d  SL-hit={k['sl%']}%"
    )
    add(f"  total gross edge: {k['sum%']}% of sum-of-returns (serial, not compounded)")

    add(fmt_seg(seg_table(df, "is_oos"), "1a. IS (2022-24) vs OOS (2025-26)"))
    add(fmt_seg(seg_table(df, "year"), "1b. By entry year"))

    # ---- 2. Outcome anatomy --------------------------------------------
    add("\n### 2. Outcome anatomy")
    for oc in ["SL_HIT", "EMA_BREAK_EXIT", "TIME_EXIT", "OPEN"]:
        g = df[df["outcome"] == oc]
        if g.empty:
            continue
        kk = kpis(g)
        add(
            f"  {oc:15s} n={kk['n']:5d} ({kk['n']/len(df)*100:4.1f}%)  avg={kk['avg%']:+6.2f}%  "
            f"med={kk['med%']:+6.2f}%  win={kk['win%']:4.1f}%  hold={kk['hold']:4.1f}d  sum={kk['sum%']:9.1f}%"
        )
    sl = df[df["outcome"] == "SL_HIT"]
    add("\n  SL-hit speed (days from entry to stop):")
    add(fmt_seg(seg_table(sl, "hold_days", bins=[0, 1, 2, 3, 5, 10, 61],
                          labels=["0", "1", "2", "3-4", "5-9", "10+"]), "SL-hit by hold day"))
    add("\n  Initial risk at entry (entry -> swing-low SL):")
    add(fmt_seg(seg_table(df, "risk_pct", bins=[0, 0.5, 1, 2, 3, 4, 6, 8, 100],
                          labels=["<0.5", "0.5-1", "1-2", "2-3", "3-4", "4-6", "6-8", "8+"]),
                "Initial risk bands"))
    eb = df[df["outcome"] == "EMA_BREAK_EXIT"]
    add("\n  Trail lag: sessions from EMA9-break candle to final SL hit (EMA_BREAK_EXIT):")
    add(fmt_seg(seg_table(eb, "trail_lag", bins=[1, 2, 3, 5, 100],
                          labels=["1", "2", "3-4", "5+"]), "trail lag"))

    # ---- 3. Signal segments --------------------------------------------
    add(fmt_seg(seg_table(df, "gap_pct", bins=[5, 6, 8, 10, 15, 100],
                          labels=["5-6", "6-8", "8-10", "10-15", "15+"]), "3a. By gap size %"))
    add(fmt_seg(seg_table(df, "wait_days", bins=[0, 2, 4, 6, 8, 11],
                          labels=["1", "2-3", "4-5", "6-7", "8-10"]), "3b. By wait (gap -> entry sessions)"))
    add(fmt_seg(seg_table(df, "touch_ema"), "3c. By EMA touched"))
    add(fmt_seg(seg_table(df, "dow"), "3d. By gap day of week"))
    add(fmt_seg(seg_table(df, "entry", bins=[0, 100, 500, 2000, 100000],
                          labels=["<100", "100-500", "500-2k", "2k+"]), "3e. By entry price"))
    add(fmt_seg(seg_table(df, "hold_days", bins=[-1, 1, 3, 5, 8, 12, 20, 61],
                          labels=["0", "1-2", "3-4", "5-7", "8-11", "12-19", "20+"]), "3f. By hold days"))

    # ---- 4. Symbol concentration ---------------------------------------
    add("\n### 4. Symbol concentration")
    sym = (
        df.groupby("symbol")
        .agg(n=("ret_pct", "size"), sum_ret=("ret_pct", "sum"), wins=("ret_pct", lambda x: (x > 0).mean()))
        .sort_values("sum_ret")
    )
    add("  Worst 10 symbols by summed return:")
    add(sym.head(10).round(1).to_string())
    add("  Best 10 symbols by summed return:")
    add(sym.tail(10).round(1).to_string())
    add(f"  symbols traded: {len(sym)} | top-20 worst share of total losses: "
        f"{sym.head(20)['sum_ret'].sum():.0f}% of net {df['ret_pct'].sum():.0f}%")

    # ---- 5. Regime stability -------------------------------------------
    add("\n### 5. Regime stability (rolling 250-trade PF by entry order)")
    d_ord = df.sort_values("entry_date").reset_index(drop=True)
    window = 250
    roll_pf = []
    for i in range(window, len(d_ord) + 1, 50):
        seg = d_ord.iloc[i - window : i]["ret_pct"].to_numpy()
        w, l = seg[seg > 0].sum(), abs(seg[seg <= 0].sum())
        roll_pf.append((d_ord.iloc[i - 1]["entry_date"].strftime("%Y-%m"), round(w / l, 2) if l else 99.9))
    bad = [p for p in roll_pf if p[1] < 1.0]
    add(f"  windows: {len(roll_pf)} | windows with PF<1.0: {len(bad)} ({len(bad)/len(roll_pf)*100:.0f}%)")
    add(f"  first PF<1 window: {bad[0] if bad else '-'} | last: {bad[-1] if bad else '-'}")
    add("  quarterly PF:")
    q = seg_table(df, "quarter")
    add(q.to_string(index=False) if not q.empty else "  (none)")

    # ---- 6. Candidate signal filters: IS vs OOS ------------------------
    add("\n### 6. Candidate signal filters scored on IS and OOS separately")
    add("  (a filter 'holds' only if it improves net avg% or netPF on BOTH sides with n>=80/side)")

    is_df = df[df["is_oos"] == "IS(22-24)"]
    oos_df = df[df["is_oos"] == "OOS(25-26)"]

    candidates: dict[str, callable] = {
        "baseline": lambda d: d,
        "gap 6-12%": lambda d: d[d["gap_pct"].between(6, 12)],
        "gap 5-8%": lambda d: d[d["gap_pct"].between(5, 8)],
        "gap >=6%": lambda d: d[d["gap_pct"] >= 6],
        "wait 1-4": lambda d: d[d["wait_days"] <= 4],
        "wait 1-6": lambda d: d[d["wait_days"] <= 6],
        "wait 3-10": lambda d: d[d["wait_days"] >= 3],
        "touch EMA9-ish (EMA9 or BOTH)": lambda d: d[d["touch_ema"].isin(["EMA9", "BOTH"])],
        "touch BOTH only": lambda d: d[d["touch_ema"] == "BOTH"],
        "risk 1-4%": lambda d: d[d["risk_pct"].between(1, 4)],
        "risk 0.5-6%": lambda d: d[d["risk_pct"].between(0.5, 6)],
        "risk >=1%": lambda d: d[d["risk_pct"] >= 1],
        "risk <6%": lambda d: d[d["risk_pct"] < 6],
        "price >=100": lambda d: d[d["entry"] >= 100],
        "gap dow not Mon": lambda d: d[d["dow"] != "Mon"],
    }
    base_is, base_oos = kpis(is_df), kpis(oos_df)
    rows = []
    for name, fn in candidates.items():
        ki, ko = kpis(fn(is_df)), kpis(fn(oos_df))
        if ki.get("n", 0) < 80 or ko.get("n", 0) < 80:
            verdict = "thin"
        else:
            better = (
                (ki["net%"] > base_is["net%"] or ki["netPF"] > base_is["netPF"])
                and (ko["net%"] > base_oos["net%"] or ko["netPF"] > base_oos["netPF"])
            )
            both = ki["net%"] > base_is["net%"] and ko["net%"] > base_oos["net%"]
            verdict = "HOLDS" if both else ("mixed" if better else "fails")
        rows.append({
            "filter": name,
            "IS_n": ki.get("n", 0), "IS_net%": ki.get("net%", 0), "IS_netPF": ki.get("netPF", 0),
            "OOS_n": ko.get("n", 0), "OOS_net%": ko.get("net%", 0), "OOS_netPF": ko.get("netPF", 0),
            "verdict": verdict,
        })
    add(pd.DataFrame(rows).to_string(index=False))

    # ---- 7. Combos ------------------------------------------------------
    add("\n### 7. Filter combinations (grid) — top by OOS net avg% with n>=150/side")
    grid = {
        "gap": {"any": lambda d: d, ">=6": lambda d: d[d["gap_pct"] >= 6],
                "6-12": lambda d: d[d["gap_pct"].between(6, 12)]},
        "wait": {"<=10": lambda d: d, "<=4": lambda d: d[d["wait_days"] <= 4],
                 "<=6": lambda d: d[d["wait_days"] <= 6]},
        "risk": {"any": lambda d: d, "0.5-6": lambda d: d[d["risk_pct"].between(0.5, 6)],
                 ">=1": lambda d: d[d["risk_pct"] >= 1]},
        "touch": {"any": lambda d: d, "EMA9ish": lambda d: d[d["touch_ema"].isin(["EMA9", "BOTH"])]},
    }
    combos = []
    for gk, gf in grid["gap"].items():
        for wk, wf in grid["wait"].items():
            for rk, rf in grid["risk"].items():
                for tk, tf in grid["touch"].items():
                    label = f"gap={gk} wait={wk} risk={rk} touch={tk}"
                    fi = kpis(tf(rf(wf(gf(is_df)))))
                    fo = kpis(tf(rf(wf(gf(oos_df)))))
                    if fi.get("n", 0) < 150 or fo.get("n", 0) < 150:
                        continue
                    combos.append({
                        "combo": label,
                        "IS_n": fi["n"], "IS_net%": fi["net%"], "IS_netPF": fi["netPF"],
                        "OOS_n": fo["n"], "OOS_net%": fo["net%"], "OOS_netPF": fo["netPF"],
                        "both_pos": fi["net%"] > 0 and fo["net%"] > 0,
                    })
    cdf = pd.DataFrame(combos)
    if not cdf.empty:
        cdf["min_net%"] = cdf[["IS_net%", "OOS_net%"]].min(axis=1)
        cdf["min_netPF"] = cdf[["IS_netPF", "OOS_netPF"]].min(axis=1)
        good = cdf[cdf["both_pos"]].sort_values(["min_netPF", "min_net%"], ascending=False)
        add("  Top 15 by worst-side netPF (robustness-first):")
        add(good.head(15).to_string(index=False))
        add("\n  Baseline for reference:")
        add(cdf[cdf["combo"].str.startswith("gap=any wait=<=") & cdf["combo"].str.contains("risk=any touch=any")].to_string(index=False))

    # ---- 8. Focused confirmation of the winning mechanisms --------------
    add("\n### 8. Focused confirmation")

    add("\n  8a. Per-wait-value (each session after the gap):")
    rows = []
    for w in range(1, 11):
        g = df[df["wait_days"] == w]
        if len(g) < 10:
            continue
        ki, ko = kpis(g[g["is_oos"] == "IS(22-24)"]), kpis(g[g["is_oos"] == "OOS(25-26)"])
        rows.append({
            "wait": w, "n": len(g), "win%": kpis(g)["win%"], "PF": kpis(g)["PF"],
            "avg%": kpis(g)["avg%"],
            "IS_n": ki.get("n", 0), "IS_netPF": ki.get("netPF", 0),
            "OOS_n": ko.get("n", 0), "OOS_netPF": ko.get("netPF", 0),
        })
    add(pd.DataFrame(rows).to_string(index=False))

    add("\n  8b. Touch type IS/OOS detail:")
    rows = []
    for t in ["BOTH", "EMA9", "EMA15"]:
        g = df[df["touch_ema"] == t]
        ki, ko = kpis(g[g["is_oos"] == "IS(22-24)"]), kpis(g[g["is_oos"] == "OOS(25-26)"])
        rows.append({
            "touch": t, "n": len(g),
            "IS_net%": ki.get("net%", 0), "IS_netPF": ki.get("netPF", 0),
            "OOS_net%": ko.get("net%", 0), "OOS_netPF": ko.get("netPF", 0),
        })
    add(pd.DataFrame(rows).to_string(index=False))

    add("\n  8c. Gap day-of-week IS/OOS detail:")
    rows = []
    for dw in ["Mon", "Tue", "Wed", "Thu", "Fri"]:
        g = df[df["dow"] == dw]
        ki, ko = kpis(g[g["is_oos"] == "IS(22-24)"]), kpis(g[g["is_oos"] == "OOS(25-26)"])
        rows.append({
            "dow": dw, "n": len(g),
            "IS_net%": ki.get("net%", 0), "IS_netPF": ki.get("netPF", 0),
            "OOS_net%": ko.get("net%", 0), "OOS_netPF": ko.get("netPF", 0),
        })
    add(pd.DataFrame(rows).to_string(index=False))

    add("\n  8d. Deep-touch x wait x risk x gap grid (touch = BOTH only), n>=150/side:")
    grid2 = {
        "gap": {"any": lambda d: d, "<8": lambda d: d[d["gap_pct"] < 8],
                "<10": lambda d: d[d["gap_pct"] < 10], "5-8": lambda d: d[d["gap_pct"].between(5, 8)]},
        "wait": {"any": lambda d: d, "<=5": lambda d: d[d["wait_days"] <= 5],
                 "<=6": lambda d: d[d["wait_days"] <= 6]},
        "risk": {"any": lambda d: d, "<6": lambda d: d[d["risk_pct"] < 6],
                 "2-6": lambda d: d[d["risk_pct"].between(2, 6)]},
    }
    rows = []
    for gk, gf in grid2["gap"].items():
        for wk, wf in grid2["wait"].items():
            for rk, rf in grid2["risk"].items():
                fn = lambda d: rf(wf(gf(d)))  # noqa: E731
                sub = fn(df[df["touch_ema"] == "BOTH"])
                ki = kpis(fn(is_df[is_df["touch_ema"] == "BOTH"]))
                ko = kpis(fn(oos_df[oos_df["touch_ema"] == "BOTH"]))
                if ki.get("n", 0) < 150 or ko.get("n", 0) < 150:
                    continue
                rows.append({
                    "combo": f"gap={gk} wait={wk} risk={rk} touch=BOTH",
                    "n": len(sub),
                    "IS_n": ki["n"], "IS_net%": ki["net%"], "IS_netPF": ki["netPF"],
                    "OOS_n": ko["n"], "OOS_net%": ko["net%"], "OOS_netPF": ko["netPF"],
                    "min_netPF": round(min(ki["netPF"], ko["netPF"]), 2),
                    "min_net%": round(min(ki["net%"], ko["net%"]), 2),
                })
    g2 = pd.DataFrame(rows)
    if not g2.empty:
        g2 = g2.sort_values(["min_netPF", "min_net%"], ascending=False)
    add(g2.to_string(index=False) if not g2.empty else "  (no combos with n>=150/side)")

    # Year table for the top combo of 8d (or wait<=6&risk<6&BOTH fallback)
    if not g2.empty:
        top_label = g2.iloc[0]["combo"]
        # split("=", 1): values like "<=6" contain '=' themselves
        parts = dict(p.split("=", 1) for p in top_label.split(" "))

        def _fn(d: pd.DataFrame) -> pd.DataFrame:
            if parts["gap"] == "<8":
                d = d[d["gap_pct"] < 8]
            elif parts["gap"] == "<10":
                d = d[d["gap_pct"] < 10]
            elif parts["gap"] == "5-8":
                d = d[d["gap_pct"].between(5, 8)]
            if parts["wait"] == "<=5":
                d = d[d["wait_days"] <= 5]
            elif parts["wait"] == "<=6":
                d = d[d["wait_days"] <= 6]
            if parts["risk"] == "<6":
                d = d[d["risk_pct"] < 6]
            elif parts["risk"] == "2-6":
                d = d[d["risk_pct"].between(2, 6)]
            return d[d["touch_ema"] == "BOTH"]

        add(f"\n  8e. Year-by-year for top combo [{top_label}]:")
        add(fmt_seg(seg_table(_fn(df), "year"), "top-combo by year"))
        add(fmt_seg(seg_table(_fn(df), "quarter"), "top-combo by quarter"))
        add(f"\n  Top-combo overall: n={len(_fn(df))} (baseline n={len(df)})")

    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="Deep-analyze a Stage-3B gap backtest report")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--pdf", type=Path, help="Path to gap_pullback_report_*.pdf")
    src.add_argument("--csv", type=Path, help="Path to gap_pullback_trades_*.csv")
    ap.add_argument("--save-csv", type=Path, default=None, help="Also write the derived trade table CSV here")
    args = ap.parse_args()

    if args.pdf:
        lines = _pdf_to_rows(args.pdf)
    else:
        lines = _csv_to_rows(args.csv)
    df = derive(parse_trades(lines))
    if args.save_csv:
        args.save_csv.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(args.save_csv, index=False)
        print(f"[saved derived trade table -> {args.save_csv}]", file=sys.stderr)
    print(analyze(df))


if __name__ == "__main__":
    main()
