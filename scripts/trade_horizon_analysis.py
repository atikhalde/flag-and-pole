#!/usr/bin/env python3
"""Three-config trade analysis: fixed horizons (3/5/15/30/50d) + TP ladder.

Runs the EXACT Stage-3B engine under three gap_pullback configurations over
one shared Yahoo fetch, then enriches every trade with:
  * close-to-entry returns at +3 / +5 / +15 / +30 / +50 sessions
  * Stage-3 TP-ladder simulation (TP1 +4.5% book45 -> BE, TP2 +10% book30
    -> trail to TP1, TP3 +18% ride 25%) + TP touch flags

Configs (all share the same window & data so comparisons are fair):
  A repo_v5     — config/settings.yaml exactly as shipped (the live rules)
  B loose_v1    — pre-validation loose gates (matches the user's 3375-trade
                  12-16 PDF: wait<=10, any DOW, any price, no risk band,
                  EMA9-only touches allowed, no gap cap)
  C mid_v4      — current DOW/price/gap/wait gates but WITHOUT the deep-touch
                  and risk-cap filters (matches the user's 337-trade 12-17
                  PDF)

Outputs (committed by the workflow):
  output/backtest/horizon_analysis_<tag>.json   — per-trade rows, all configs
  output/backtest/horizon_analysis_<tag>.md     — summary tables + n checks

Usage:
  PYTHONPATH=. python scripts/trade_horizon_analysis.py --start 2021-12-17 --end 2026-12-16
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

from src.config_loader import REPO_ROOT, load_config
from src.data_fetcher import fetch_daily_batch
from src.gap_backtester import (
    GapPullbackTrade,
    backtest_single_symbol,
    compute_ema_pairs,
    compute_gap_summary,
)
from src.horizon_analysis import (
    HORIZONS,
    aggregate_gate_kpis,
    aggregate_horizons,
    aggregate_ladder_kpis,
    aggregate_mfe_grid,
    aggregate_time_kpis,
    enrich_trade,
    walk_gate_ratchet,
)
from src.market_cap import coverage_floor_pct, filter_symbols_by_market_cap
from src.market_hours import now_ist
from src.run_gap_backtest import _compute_warmup_bounds
from src.run_visibility import publish_abort
from src.universe import fetch_nse_universe

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("horizon_analysis")

# Expected trade counts from the user's local PDFs (same engine, window
# +/- 1 day, data through 2026-12-16). Small deltas are expected and are
# reported, not fatal.
EXPECTED_N = {"loose_v1": 3375, "mid_v4": 337}

CONFIG_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "repo_v5": {},  # settings.yaml untouched
    "loose_v1": {
        "max_gap_pct": 999.0,
        "allowed_gap_dows": [],
        "max_wait_days": 10,
        "require_both_ema_touch": False,
        "min_entry_price": 0.0,
        "max_entry_price": 0.0,
        "min_risk_pct": 0.0,
        "max_risk_pct": 0.0,
    },
    "mid_v4": {
        "require_both_ema_touch": False,
        "max_risk_pct": 0.0,
    },
    # One-factor-at-a-time decompositions of A (repo_v5): isolate how much of
    # the edge comes from the deep-touch rule vs the 25% risk tail ceiling.
    "no_deep": {
        "require_both_ema_touch": False,
    },
    "no_riskcap": {
        "max_risk_pct": 0.0,
    },
}

# MFE-capture grid (repo_v5 only): stop-stack combinations that could book
# more of each trade's maximum favorable excursion — chandelier trail
# (peak - k*R ratcheted daily) x calendar floors x hold cap. The day-3 gate
# is EXCLUDED (measured: -31% expectancy); gate is off in every combo.
FLOOR_SETS = {
    "none": (),
    "be": ((4, 0.0),),
    "be1": ((4, 0.0), (8, 1.0)),
    "tiers": ((4, 0.0), (8, 1.0), (14, 2.0), (22, 3.0)),
}
GRID_COMBOS: List[Dict[str, Any]] = [
    {
        "chand": ck,
        "floors": FLOOR_SETS[fname],
        "floors_name": fname,
        "cap": cap,
        "pct_keep": None,
        "label": f"chand={ck:g}R floors={fname} cap={cap or 'none'}",
    }
    for ck in (0.0, 1.0, 1.5, 2.0)
    for fname in ("none", "be", "be1", "tiers")
    for cap in (0, 15)
]
# Round 2: the two directions the first grid left untested —
# (a) BE from d1/d2 (decomposition: losers' peaks = 19% of SigmaMFE and a
#     perfect BE would be worth +9.4pp capture; earlier arm = more of it
#     saved, more winner shakeouts),
# (b) %-of-peak give-back floors (winners' peak->exit give-back = 30% of
#     SigmaMFE; keep 50/60% of whatever peak was seen).
GRID_COMBOS += [
    {"chand": 0.0, "floors": ((1, 0.0),), "floors_name": "be_d1", "cap": 15,
     "pct_keep": None, "label": "chand=0R floors=be_d1 cap=15"},
    {"chand": 0.0, "floors": ((2, 0.0),), "floors_name": "be_d2", "cap": 15,
     "pct_keep": None, "label": "chand=0R floors=be_d2 cap=15"},
    {"chand": 0.0, "floors": (), "floors_name": "none", "cap": 15,
     "pct_keep": 0.6, "label": "chand=0R pct_keep=0.6 cap=15"},
    {"chand": 0.0, "floors": (), "floors_name": "none", "cap": 15,
     "pct_keep": 0.5, "label": "chand=0R pct_keep=0.5 cap=15"},
]

CONFIG_LABELS = {
    "repo_v5": "A: repo v5 (live rules: gap5-8 Mon/Wed, ₹100-2k, wait<=4, deep touch, risk 3-25%)",
    "loose_v1": "B: loose pre-validation (wait<=10, any DOW/price, no risk band, EMA9-only touches)",
    "mid_v4": "C: mid (gap5-8 Mon/Wed, ₹100-2k, wait<=4, NO deep-touch, NO risk cap)",
    "no_deep": "D: A minus deep-touch (EMA9-only touches allowed; risk 3-25% kept)",
    "no_riskcap": "E: A minus risk cap (stops >25% allowed; deep touch kept)",
}


def _build_cfg(base: Dict[str, Any], overrides: Dict[str, Any]) -> Dict[str, Any]:
    cfg = copy.deepcopy(base)
    cfg["gap_pullback"].update(overrides)
    return cfg


def _trade_row(tr: GapPullbackTrade) -> Dict[str, Any]:
    return tr.to_dict()


def run_analysis(
    cfg: Dict[str, Any],
    start: str,
    end: str,
    limit: int = 0,
    no_live_refresh: bool = False,
) -> Dict[str, Any]:
    t0 = time.time()
    u_cfg = cfg["universe"]
    f_cfg = cfg["fetcher"]

    symbols, name_map = fetch_nse_universe(
        nse_url=u_cfg["nse_equity_csv_url"],
        fallback_csv=u_cfg["fallback_csv_abs"],
        custom_watchlist_path=u_cfg.get("custom_watchlist_abs"),
        refresh_live=not no_live_refresh,
    )
    if limit > 0:
        symbols = symbols[:limit]

    dl_start, eff_start, eff_end = _compute_warmup_bounds(
        period="custom",
        start_date=start,
        end_date=end,
        now_date=pd.Timestamp(now_ist().date()),
    )
    dl_end = (pd.Timestamp(eff_end) + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    logger.info(
        "Horizon analysis window: signals %s -> %s | data %s -> %s | symbols=%d",
        eff_start, eff_end, dl_start, dl_end, len(symbols),
    )

    daily_map = fetch_daily_batch(
        symbols=symbols,
        start=dl_start,
        end=dl_end,
        batch_size=min(int(f_cfg["batch_size"]), 80),
        batch_sleep_sec=float(f_cfg["batch_sleep_sec"]),
        max_retries=int(f_cfg["max_retries"]),
        repair_nan_today=False,
    )
    fetched_pct = len(daily_map) / len(symbols) * 100.0 if symbols else 0.0
    logger.info("Downloaded %d / %d symbols (%.1f%%) in %.1fs",
                len(daily_map), len(symbols), fetched_pct, time.time() - t0)
    if not daily_map or fetched_pct < 50.0:
        msg = f"Only {len(daily_map)}/{len(symbols)} symbols fetched ({fetched_pct:.1f}%)"
        publish_abort(msg, {"fetched": len(daily_map), "requested": len(symbols)})
        raise SystemExit(f"ABORT: {msg}")

    tp_cfg = cfg["trade_plan"]
    tp_pct = (
        float(tp_cfg.get("tp1_pct_target", 4.5)),
        float(tp_cfg.get("tp2_pct_target", 10.0)),
        float(tp_cfg.get("tp3_pct_target", 18.0)),
    )
    cost_pct = float(tp_cfg.get("round_trip_cost_pct", 0.25))
    g_cfg = cfg["gap_pullback"]
    sl_buffer = float(g_cfg.get("sl_buffer_pct", 0.02))
    max_hold = int(g_cfg.get("max_hold_days", 60))

    results: Dict[str, Any] = {}
    for name, overrides in CONFIG_OVERRIDES.items():
        cfg_n = _build_cfg(cfg, overrides)
        g_n = cfg_n["gap_pullback"]
        trades: List[GapPullbackTrade] = []
        t_scan = time.time()
        for sym, df_d in daily_map.items():
            if len(df_d) >= int(g_n.get("min_history_bars", 40)):
                trades.extend(
                    backtest_single_symbol(
                        symbol=sym,
                        company_name=name_map.get(sym, sym),
                        df=df_d,
                        cfg=cfg_n,
                        start_date=eff_start,
                        end_date=eff_end,
                    )
                )
        trades.sort(key=lambda tr: (tr.entry_date, tr.symbol))

        # USER FILTER: market cap > ₹1000 Cr on this config's traded symbols
        # (quotes come from the state cache; dropped symbol = all its trades).
        if float(cfg.get("gap_pullback", {}).get("min_market_cap_cr", 0.0)) > 0 and trades:
            traded = sorted({tr.symbol for tr in trades})
            mcap_filter = filter_symbols_by_market_cap(traded, cfg)
            trades = [tr for tr in trades if tr.symbol in mcap_filter["keep"]]
            logger.info(
                "Market-cap filter (%s): traded symbols %d → kept %d, dropped %d, unverified %d, coverage %.1f%%",
                name, len(traded), len(mcap_filter["keep"]), len(mcap_filter["drop"]),
                len(mcap_filter["unverified"]), mcap_filter["coverage_pct"],
            )
            floor = 0.0 if limit > 0 else coverage_floor_pct(cfg)
            if mcap_filter["coverage_pct"] < floor:
                msg = (
                    f"Market-cap coverage {mcap_filter['coverage_pct']:.1f}% below the {floor:.0f}% floor "
                    f"({len(mcap_filter['unverified'])}/{len(traded)} traded symbols unquotable)"
                )
                publish_abort(msg, {"coverage_pct": mcap_filter["coverage_pct"], "config": name})
                raise SystemExit(f"ABORT: {msg}")

        summary = compute_gap_summary(trades, round_trip_cost_pct=cost_pct)

        # Enrich with horizons + TP ladder
        rows: List[Dict[str, Any]] = []
        for tr in trades:
            df_d = daily_map.get(tr.symbol)
            if df_d is None:
                continue
            try:
                ema9, _ = compute_ema_pairs(
                    df_d["Close"].to_numpy(dtype=float),
                    int(g_n.get("ema_fast", 9)),
                    int(g_n.get("ema_slow", 15)),
                )
            except Exception:  # noqa: BLE001
                continue
            rows.append(
                enrich_trade(
                    _trade_row(tr), df_d, ema9, tp_pct, sl_buffer, max_hold, HORIZONS
                )
            )

        horizons = aggregate_horizons(rows, HORIZONS)
        ladder = aggregate_ladder_kpis(rows, cost_pct)
        time_k = aggregate_time_kpis(rows, cost_pct)
        gate_k = aggregate_gate_kpis(rows, cost_pct)

        # MFE-capture grid: stop-stack combos on the live-config trades only
        mfe_grid = None
        if name == "repo_v5":
            for row in rows:
                df_d = daily_map.get(row.get("symbol"))
                if df_d is None or not row.get("enrich_ok"):
                    row["gq"] = None
                    continue
                try:
                    entry_idx = int(df_d.index.get_loc(pd.Timestamp(row["entry_date"])))
                    ema9, _ = compute_ema_pairs(
                        df_d["Close"].to_numpy(dtype=float),
                        int(g_n.get("ema_fast", 9)),
                        int(g_n.get("ema_slow", 15)),
                    )
                except Exception:  # noqa: BLE001
                    row["gq"] = None
                    continue
                gq = []
                for cb in GRID_COMBOS:
                    res = walk_gate_ratchet(
                        df=df_d, ema9=ema9, entry_idx=entry_idx,
                        entry_price=float(row["entry_price"]),
                        sl_init=float(row["sl_price"]),
                        sl_buffer_pct=sl_buffer,
                        gate_r=None,                 # gate excluded from the grid
                        floors=cb["floors"],
                        max_hold_days=cb["cap"],
                        chand_k=cb["chand"],
                        pct_keep=cb.get("pct_keep"),
                    )
                    if res["gr_outcome"] == "OPEN":
                        gq.append(None)
                    else:
                        gq.append([res["gr_ret_pct"], res["gr_r"], res["gr_mfe_pct"]])
                row["gq"] = gq
            mfe_grid = aggregate_mfe_grid(rows, cost_pct, GRID_COMBOS)
        exp = EXPECTED_N.get(name)
        results[name] = {
            "label": CONFIG_LABELS[name],
            "overrides": overrides,
            "n_trades": len(trades),
            "expected_n": exp,
            "n_check": (
                "OK" if exp is None or abs(len(trades) - exp) <= 15
                else f"DELTA {len(trades) - exp:+d} vs PDF {exp}"
            ),
            "summary": summary,
            "horizons": horizons,
            "ladder": ladder,
            "time_ladder": time_k,
            "gate_ratchet": gate_k,
            "mfe_grid": mfe_grid,
            "trades": rows,
            "scan_seconds": round(time.time() - t_scan, 1),
        }
        logger.info(
            "%s -> n=%d (expected %s, %s) | WR=%.1f%% PF=%.2f | scan %.1fs",
            name, len(trades), exp, results[name]["n_check"],
            summary.get("win_rate_pct", 0.0), summary.get("profit_factor", 0.0),
            results[name]["scan_seconds"],
        )

    meta = {
        "generated_at_ist": now_ist().strftime("%Y-%m-%d %H:%M IST"),
        "window": {"start": eff_start, "end": eff_end, "data_start": dl_start, "data_end": dl_end},
        "universe": len(symbols),
        "fetched": len(daily_map),
        "horizons": list(HORIZONS),
        "tp_pct": {"tp1": tp_pct[0], "tp2": tp_pct[1], "tp3": tp_pct[2]},
        "cost_pct": cost_pct,
        "elapsed_s": round(time.time() - t0, 1),
    }
    return {"meta": meta, "configs": results}


def _fmt_horizon_table(res: Dict[str, Any]) -> str:
    lines = [
        "| T | n | cens | avg % | med % | win% | ≥4.5% | ≥10% | ≥18% | PF g/n | avg R | beat actual% |",
        "|---|---|------|-------|-------|------|-------|------|------|--------|-------|--------------|",
    ]
    for T in HORIZONS:
        h = res["horizons"].get(str(T), {})
        if not h or not h.get("n"):
            lines.append(f"| {T} | 0 | {h.get('censored', '-')} | - | - | - | - | - | - | - | - | - |")
            continue
        lines.append(
            f"| {T} | {h['n']} | {h.get('censored', 0)} | {h['avg_pct']:+.2f} | "
            f"{h['median_pct']:+.2f} | {h['win_rate_pct']:.1f} | {h['pct_ge_4p5']:.1f} | "
            f"{h['pct_ge_10']:.1f} | {h['pct_ge_18']:.1f} | "
            f"{h.get('pf_gross', '-')} / {h.get('pf_net', '-')} | "
            f"{h.get('avg_r', '-')} | {h.get('beat_actual_pct', '-')} |"
        )
    return "\n".join(lines)


def _fmt_time_table(res: Dict[str, Any]) -> str:
    tl = res.get("time_ladder", {})
    lines = [
        "| variant | n | win% | avg % | med % | PF gross/net | Σ % |",
        "|---|---|------|-------|-------|--------------|-----|",
    ]
    labels = [
        ("actual_no_tp", "actual (engine, no TP)"),
        ("price_ladder", "price ladder (+4.5/10/18%)"),
        ("time_overlay", "time books on actual path"),
        ("time_walk", "time-ladder walk (SL→BE→trail)"),
    ]
    for key, label in labels:
        s = tl.get(key, {})
        if not s or not s.get("n"):
            lines.append(f"| {label} | 0 | - | - | - | - | - |")
            continue
        lines.append(
            f"| {label} | {s['n']} | {s['win_rate_pct']:.1f} | {s['avg_pct']:+.2f} | "
            f"{s['median_pct']:+.2f} | {s.get('pf_gross', '-')} / {s.get('pf_net', '-')} | "
            f"{s['sum_pct']:+.1f} |"
        )
    br = tl.get("book_rates_pct", {})
    lines += [
        "",
        f"- Book execution: walk survived to d3 **{br.get('walk_d3', '-')}%** · "
        f"d5 **{br.get('walk_d5', '-')}%** · d15 **{br.get('walk_d15', '-')}%** · "
        f"overlay avg books/trade **{br.get('overlay_avg_books', '-')}**/3",
        f"- Time-walk outcomes: {json.dumps(tl.get('time_walk_outcomes', {}))}",
    ]
    return "\n".join(lines)


def _fmt_gate_table(res: Dict[str, Any]) -> str:
    g = res.get("gate_ratchet", {})
    lines = [
        "| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | top10 avg R | max R |",
        "|---|---|------|-------|--------|----------|---------|-------------|-------|",
    ]
    for key, label in (
        ("actual_v6", "actual (v6 engine)"),
        ("rule_no_cap", "gate+ratchet (as specified, no cap)"),
        ("rule_v6_cap", "gate+ratchet + v6 15d cap"),
    ):
        s = g.get(key, {})
        if not s or not s.get("n"):
            lines.append(f"| {label} | 0 | - | - | - | - | - | - | - |")
            continue
        lines.append(
            f"| {label} | {s['n']} | {s['win_rate_pct']:.1f} | {s['avg_r']:+.2f} | "
            f"{s.get('pf_net', '-')} | {s['avg_net_pct']:+.2f} | {s['maxdd_r']} | "
            f"{s['top10_avg_r']} | {s['max_r']} |"
        )
    gs = g.get("gate_split", {})
    gf = g.get("gate_fail_exit", {})
    lines += [
        "",
        f"- Gate split: **pass {gs.get('pass', 0)}** · fail {gs.get('fail', 0)} · "
        f"pre-gate stop {gs.get('not_reached', 0)}",
        f"- Gate-fail sells at d3 close: n={gf.get('n', 0)} avg {gf.get('avg_pct', 0):+.2f}% "
        f"WR {gf.get('win_rate_pct', 0)}%",
        f"- Rule (no cap) outcomes: {json.dumps(g.get('rule_outcomes', {}))}",
    ]
    return "\n".join(lines)


def _fmt_mfe_grid(res: Dict[str, Any]) -> str:
    grid = res.get("mfe_grid") or {}
    actual = grid.get("actual", {})
    lines = [
        "| variant | n | WR% | avg R | PF net | avg net% | MaxDD R | capture% | kept10% |",
        "|---|---|------|-------|--------|----------|---------|----------|---------|",
    ]
    if actual:
        lines.append(
            f"| **actual (v6 baseline)** | {actual['n']} | {actual['win_rate_pct']:.1f} | "
            f"{actual['avg_r']:+.2f} | {actual.get('pf_net', '-')} | {actual['avg_net_pct']:+.2f} | "
            f"{actual['maxdd_r']} | {actual.get('capture_pct', '-')} | {actual.get('kept10_pct', '-')} |"
        )
    ranked = sorted(
        grid.get("combos", []),
        key=lambda c: c.get("avg_net_pct", -99),
        reverse=True,
    )
    for c in ranked[:10]:
        lines.append(
            f"| {c['label']} | {c['n']} | {c['win_rate_pct']:.1f} | {c['avg_r']:+.2f} | "
            f"{c.get('pf_net', '-')} | {c['avg_net_pct']:+.2f} | {c['maxdd_r']} | "
            f"{c.get('capture_pct', '-')} | {c.get('kept10_pct', '-')} |"
    )
    lines.append("")
    lines.append(
        f"_capture% = Σexit / ΣMFE (share of favorable excursion booked); "
        f"kept10% = trades with MFE ≥10% that finished ≥+10%. "
        f"All {len(grid.get('combos', []))} combos in the JSON._"
    )
    return "\n".join(lines)


def render_markdown(result: Dict[str, Any]) -> str:
    meta = result["meta"]
    out = [
        "# Stage-3B Trade Horizon & TP-Ladder Analysis",
        "",
        f"- Generated: **{meta['generated_at_ist']}**",
        f"- Window: signals {meta['window']['start']} → {meta['window']['end']} "
        f"(data {meta['window']['data_start']} → {meta['window']['data_end']})",
        f"- Universe: {meta['universe']} requested / {meta['fetched']} fetched",
        f"- Horizons: {meta['horizons']} sessions after entry (close vs entry price)",
        f"- TP ladder: TP1 +{meta['tp_pct']['tp1']}% book45→BE, "
        f"TP2 +{meta['tp_pct']['tp2']}% book30→trail TP1, TP3 +{meta['tp_pct']['tp3']}% ride25 "
        f"(cost {meta['cost_pct']}% round trip)",
        f"- Time ladder: TP1 = close of session 3, TP2 = close of session 5, "
        f"TP3 = close of session 15 (book 45/30/25)",
        f"- Gate rule: full quantity, day-3 close ≥ entry+1R keeps the position "
        f"(else sell at that close); ratchet floors BE d4 → +1R d8 → +2R d14 → "
        f"+3R d22 (max with swing stop, never down); no partials",
        "",
    ]
    for name, res in result["configs"].items():
        s = res["summary"]
        out += [
            f"## {res['label']}",
            "",
            f"- **n = {res['n_trades']}** (expected {res['expected_n'] or '—'} → **{res['n_check']}**)",
            f"- Win rate **{s.get('win_rate_pct', 0):.1f}%** | PF gross **{s.get('profit_factor', 0):.2f}** "
            f"/ net **{s.get('net_profit_factor', 0):.2f}** | avg **{s.get('avg_return_pct', 0):+.2f}%** "
            f"({s.get('avg_r_multiple', 0):+.2f}R) | avg hold {s.get('avg_hold_days', 0):.1f}d",
            "",
            "### Fixed-horizon returns (close at entry+T vs entry)",
            "",
            _fmt_horizon_table(res),
            "",
            "### TP-ladder overlay vs actual no-TP exit",
            "",
            f"- TP touch rates: **TP1 {res['ladder']['tp_touch_pct']['tp1']}%** · "
            f"**TP2 {res['ladder']['tp_touch_pct']['tp2']}%** · "
            f"**TP3 {res['ladder']['tp_touch_pct']['tp3']}%**",
            f"- Actual (no TP): {json.dumps(res['ladder']['actual_no_tp'])}",
            f"- With TP ladder: {json.dumps(res['ladder']['with_tp_ladder'])}",
            f"- Ladder outcomes: {json.dumps(res['ladder']['ladder_outcomes'])}",
            "",
            "### Time-ladder overlay (TP1 = d3, TP2 = d5, TP3 = d15; book 45/30/25)",
            "",
            _fmt_time_table(res),
            "",
            "### Day-3 gate + ratchet trail (full quantity, no partials)",
            "",
            _fmt_gate_table(res),
            "",
        ]
        if res.get("mfe_grid"):
            out += [
                "### MFE-capture grid (chandelier × floors × cap, gate off)",
                "",
                _fmt_mfe_grid(res),
                "",
            ]
    out.append(f"_Elapsed {meta['elapsed_s']}s · engine: zero-look-ahead Stage-3B walk-forward_")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage-3B horizon + TP-ladder analysis (3 configs)")
    ap.add_argument("--start", default="2021-12-17", help="signal window start")
    ap.add_argument("--end", default="2026-12-16", help="signal window end (inclusive)")
    ap.add_argument("--limit", type=int, default=0, help="cap universe (smoke tests)")
    ap.add_argument("--no-live-refresh", action="store_true", help="bundled universe CSV only")
    ap.add_argument("--tag", default=None, help="output file tag (default: end date)")
    args = ap.parse_args()

    cfg = load_config()
    result = run_analysis(
        cfg, start=args.start, end=args.end,
        limit=args.limit, no_live_refresh=args.no_live_refresh,
    )

    tag = args.tag or args.end
    out_dir = REPO_ROOT / "output" / "backtest"
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"horizon_analysis_{tag}.json"
    md_path = out_dir / f"horizon_analysis_{tag}.md"

    json_path.write_text(json.dumps(result, default=str), encoding="utf-8")
    md = render_markdown(result)
    md_path.write_text(md, encoding="utf-8")

    print(md)
    print(f"\nJSON: {json_path}\nMD:   {md_path}")
    for name, res in result["configs"].items():
        if res["n_check"] != "OK":
            print(f"WARNING: {name} n-check -> {res['n_check']}")


if __name__ == "__main__":
    main()
