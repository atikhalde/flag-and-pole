"""Full trade-by-trade audit of the v4 backtest CSV — answers three questions:

  Q1  why do some trades lose MORE than -10% / "why was the SL not booked"
  Q2  why do trades that showed +10% in days end with little/no profit
  Q3  sanity-check EVERY winning trade (and all invariants over all trades)

Reads the raw engine CSV (one row per trade, outcome/max_gain/final_sl columns)
and writes a human-readable report to output/backtest/trade_audit_v4.txt.

Usage:  PYTHONPATH=. .venv/bin/python scripts/trade_audit.py <csv>
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

OUT = Path("output/backtest/trade_audit_v4.txt")
EPS = 1e-9


def fmt_pct(x: float) -> str:
    return f"{x:+.2f}%"


def main() -> int:
    csv = Path(sys.argv[1] if len(sys.argv) > 1
               else "/tmp/arena-coding-uploads/gap_pullback_trades_5y_2026-12-17.csv")
    df = pd.read_csv(csv)
    df["gap_dow"] = pd.to_datetime(df.gap_date).dt.day_name().str[:3]
    n = len(df)
    wins = df[df.return_pct > 0]
    losses = df[df.return_pct < 0]
    flat = df[df.return_pct == 0]

    L: list[str] = []
    w = L.append
    w("=" * 96)
    w("TRADE AUDIT — Gap-Up EMA9/15 Pullback, v4 gates (SL floor 3%), full CSV")
    w(f"source: {csv}   n={n}")
    w("=" * 96)

    # ---------------------------------------------------------------- integrity
    w("")
    w("## 0. Report integrity (every gate re-checked from the raw rows)")
    w(f"  gap DOW            : {df.gap_dow.value_counts().to_dict()}  (allowed Mon/Wed)")
    w(f"  wait_days          : min {df.wait_days.min()} max {df.wait_days.max()}  (cap 4)")
    w(f"  entry price        : {df.entry_price.min():.2f} .. {df.entry_price.max():.2f}  (band 100-2000)")
    w(f"  risk_pct (SL dist) : min {df.risk_pct.min():.2f}%  max {df.risk_pct.max():.2f}%  (floor 3.0)")
    w(f"  outcomes           : {df.outcome.value_counts().to_dict()}")
    w(f"  win/loss/flat      : {len(wins)}/{len(losses)}/{len(flat)}"
      f"  -> win rate {len(wins)/n*100:.1f}% (flat counts as non-win)")
    w(f"  return range       : {df.return_pct.min():.2f}% .. {df.return_pct.max():.2f}%")
    dup = df.duplicated(subset=["symbol", "gap_date"]).sum()
    w(f"  duplicate trades   : {dup}")
    inv = []
    if (df.max_gain_pct < df.return_pct - EPS).sum():
        inv.append(f"mfe<ret in {(df.max_gain_pct < df.return_pct - EPS).sum()} rows")
    bad_sl_win = wins[wins.outcome == "SL_HIT"]
    if len(bad_sl_win):
        inv.append(f"{len(bad_sl_win)} winners classified SL_HIT")
    if (df.risk_pct < 3.0 - 1e-6).any():
        inv.append("risk floor violated")
    if (df.wait_days > 4).any():
        inv.append("wait cap violated")
    if (~df.gap_dow.isin(["Mon", "Wed"])).any():
        inv.append("DOW gate violated")
    if ((df.entry_price < 100) | (df.entry_price > 2000)).any():
        inv.append("price band violated")
    w(f"  INVARIANTS         : {'ALL HOLD' if not inv else '; '.join(inv)}")

    # ---------------------------------------------------- Q1: big losers / SL
    w("")
    w("=" * 96)
    w("## Q1. LOSERS <= -10% — was the SL booked?")
    w("=" * 96)
    w("")
    w("Engine stop mechanics (src/gap_backtester.py, simulate()):")
    w("  * entry-day+1 onward, each candle is checked BEFORE anything else:")
    w("      open  <= active_SL  -> exit AT THE OPEN (overnight gap through the stop)")
    w("      low   <= active_SL  -> exit AT THE SL price (stop booked exactly)")
    w("  * while every candle CLOSES above EMA9 the SL is STATIC at swing_low-0.02%")
    w("  * first close below EMA9 re-anchors the SL just under that candle's low")
    w("    (monotonic: max(active, new) — it only ever moves UP, never down)")
    w("  => a loss can exceed the planned risk in exactly two ways:")
    w("     (a) the initial SL itself was deep (swing low far below entry) —")
    w("         the v4 floor rejects SL < 3% but there is NO CEILING:")
    w(f"         risk_pct in this file runs 3.00% .. {df.risk_pct.max():.2f}%")
    w("     (b) the market gapped through the stop -> filled at the open, below SL")
    w("")
    big = df[df.return_pct <= -10].sort_values("return_pct")
    w(f"  Trades closing <= -10%: {len(big)}")
    w("  ----------------------------------------------------------------------")
    w(f"  {'symbol':<12} {'gap':<10} {'entry':>8} {'risk%':>6} {'sl':>8} "
      f"{'exit':>8} {'ret%':>7} {'gap?':>5} {'out':<15} {'hold':>4}")
    for _, t in big.iterrows():
        gapthru = "YES" if t.exit_price < t.final_sl_price - EPS else "-"
        w(f"  {t.symbol:<12} {t.gap_date:<10} {t.entry_price:>8.2f} {t.risk_pct:>6.2f} "
          f"{t.sl_price:>8.2f} {t.exit_price:>8.2f} {t.return_pct:>7.2f} {gapthru:>5} "
          f"{t.outcome:<15} {int(t.hold_days):>4}")
    w("")
    deep = df[df.risk_pct > 10]
    w(f"  (a) initial risk > 10%: {len(deep)} trades (risk 10-27%!). "
      f"avg ret {deep.return_pct.mean():.2f}% vs file avg {df.return_pct.mean():.2f}%, "
      f"win rate {(deep.return_pct > 0).mean() * 100:.0f}%")
    if len(deep):
        w("       " + ", ".join(f"{r.symbol}({r.risk_pct:.1f}%->{r.return_pct:+.1f}%)"
                              for _, r in deep.sort_values("risk_pct", ascending=False).iterrows()))
    gt = df[df.exit_price < df.final_sl_price - EPS]
    extra = (gt.final_sl_price - gt.exit_price) / gt.entry_price * 100
    w(f"  (b) gap-through exits (exit < active SL): {len(gt)}/{n} trades "
      f"({len(gt)/n*100:.0f}%) — avg extra loss beyond the stop {extra.mean():.2f}pp, "
      f"worst {extra.max():.2f}pp")
    w(f"      gap-through on losers only: {len(gt[gt.return_pct < 0])} of {len(losses)} losses; "
      f"their avg loss {gt[gt.return_pct < 0].return_pct.mean():.2f}% vs "
      f"on-SL losses {losses[~losses.index.isin(gt.index)].return_pct.mean():.2f}%")
    w("  => 'SL not booked' = gap-through (b) for the extra-beyond-SL cases,")
    w("     and a deep swing-low SL (a) for cases where the SL itself was >10% away.")

    # risk-band census — the small-SL question
    w("")
    w("  Risk-band census (all 282):")
    w(f"  {'band':<12} {'n':>4} {'win%':>6} {'avg ret':>8} {'avg R':>7} {'sum ret':>9}")
    bands = [("3-5%", 3, 5), ("5-8%", 5, 8), ("8-12%", 8, 12), (">12%", 12, 999)]
    for name, lo, hi in bands:
        b = df[(df.risk_pct >= lo) & (df.risk_pct < hi)]
        if len(b):
            w(f"  {name:<12} {len(b):>4} {(b.return_pct > 0).mean() * 100:>5.1f}% "
              f"{b.return_pct.mean():>7.2f}% {b.r_multiple.mean():>6.2f} "
              f"{b.return_pct.sum():>8.1f}%")

    # --------------------------------------------------- Q2: profit not booked
    w("")
    w("=" * 96)
    w("## Q2. TRADES THAT SHOWED >= +10% BUT DID NOT BOOK IT")
    w("=" * 96)
    w("")
    w("max_gain_pct = best mark-up (High) reached during the hold; return_pct = realised.")
    w("Giveback = max_gain_pct - return_pct (pp).")
    w("")
    hot = df[df.max_gain_pct >= 10]
    w(f"  Trades that touched +10%: {len(hot)}/{n} ({len(hot)/n*100:.0f}%)")
    w(f"    of those, finished < +10%      : {(hot.return_pct < 10).sum()}")
    w(f"    ... finished < +5%             : {(hot.return_pct < 5).sum()}")
    w(f"    ... finished < +2%             : {(hot.return_pct < 2).sum()}")
    w(f"    ... finished FLAT or NEGATIVE  : {(hot.return_pct <= 0).sum()}"
      f"  <-- full round-trip: +10% on paper, <=0 realised")
    w(f"  median giveback of the +10% club: {(hot.max_gain_pct - hot.return_pct).median():.1f}pp"
      f"   (mean {(hot.max_gain_pct - hot.return_pct).mean():.1f}pp)")
    w("")
    # early peak proxy: short holds where the +10% must have happened in the first days
    early = hot[hot.hold_days <= 3]
    w(f"  'gave +10% within 2-3 days' proxy (hold_days<=3 & mfe>=10): {len(early)} trades")
    if len(early):
        w(f"    realised: avg {early.return_pct.mean():.2f}%, "
          f"booked <50% of the mark-up: {(early.return_pct < early.max_gain_pct / 2).sum()}, "
          f"<=0: {(early.return_pct <= 0).sum()}")
    w("")
    w("  WHY: the trail is STATIC above EMA9 (Rule 8). Mechanically a +10% can")
    w("  evaporate three ways:")
    w("    W1  price fades but every candle still CLOSES above EMA9 -> the stop")
    w("        never moves; the whole mark-up rides back down to the initial SL")
    w("    W2  first close below EMA9 comes when the candle's low is already")
    w("        BELOW entry -> max(active, new) keeps the ORIGINAL swing SL")
    w("        (the ratchet locks nothing) -> exit at the initial SL = round trip")
    w("    W3  no take-profit by design: TP@10/20/30 tested on the v3 set and")
    w("        all three LOWERED the worst-side PF (1.94/3.17/3.86 vs 4.23) —")
    w("        the big winners (p75 +20.7%) are what pay for these givebacks")
    w("")
    # how the giveback actually resolved for the +10% club
    w("  Outcome of the +10% club (how the mark-up resolved):")
    w(f"    booked >= +10% (kept it)          : {(hot.return_pct >= 10).sum()}")
    w(f"    booked +5..10%                    : {((hot.return_pct >= 5) & (hot.return_pct < 10)).sum()}")
    w(f"    booked 0..+5%                     : {((hot.return_pct > 0) & (hot.return_pct < 5)).sum()}")
    w(f"    ended negative (round-trip)       : {(hot.return_pct < 0).sum()}")
    w("")
    worst_rt = hot[hot.return_pct <= 0].sort_values("return_pct").head(15)
    w("  Worst round-trips (touched +10%, closed <=0):")
    w(f"  {'symbol':<12} {'entry':>8} {'mfe%':>7} {'ret%':>7} {'giveback':>9} "
      f"{'risk%':>6} {'hold':>5} {'out':<15}")
    for _, t in worst_rt.iterrows():
        w(f"  {t.symbol:<12} {t.entry_price:>8.2f} {t.max_gain_pct:>7.2f} "
          f"{t.return_pct:>7.2f} {t.max_gain_pct - t.return_pct:>8.1f}p "
          f"{t.risk_pct:>6.2f} {int(t.hold_days):>5} {t.outcome:<15}")
    gb = hot.assign(giveback=hot.max_gain_pct - hot.return_pct).sort_values(
        "giveback", ascending=False).head(15)
    w("")
    w("  Largest givebacks of all:")
    w(f"  {'symbol':<12} {'entry':>8} {'mfe%':>7} {'ret%':>7} {'giveback':>9} "
      f"{'hold':>5} {'out':<15}")
    for _, t in gb.iterrows():
        w(f"  {t.symbol:<12} {t.entry_price:>8.2f} {t.max_gain_pct:>7.2f} "
          f"{t.return_pct:>7.2f} {t.max_gain_pct - t.return_pct:>8.1f}p "
          f"{int(t.hold_days):>5} {t.outcome:<15}")

    # ------------------------------------------- Q3: every winning trade check
    w("")
    w("=" * 96)
    w(f"## Q3. ALL {len(wins)} WINNING TRADES — checked one by one")
    w("=" * 96)
    w("")
    checks = {
        "return_pct > 0": (wins.return_pct > 0).all(),
        "exit_price > entry_price": (wins.exit_price > wins.entry_price).all(),
        "max_gain >= return (mfe invariant)": (wins.max_gain_pct >= wins.return_pct - EPS).all(),
        "outcome is EMA_BREAK_EXIT/TIME/OPEN (never SL_HIT)":
            wins.outcome.isin(["EMA_BREAK_EXIT", "TIME_EXIT", "OPEN"]).all(),
        "winners never exit below the INITIAL sl (gap-through may shave a"
        " ratcheted trail, still > entry — by design)":
            (wins.exit_price >= wins.sl_price - EPS).all(),
        "risk_pct >= 3 (v4 floor)": (wins.risk_pct >= 3.0 - EPS).all(),
        "r_multiple > 0 and sign-consistent with return":
            (wins.r_multiple > 0).all(),
        "hold_days within [0, 60]": ((wins.hold_days >= 0) & (wins.hold_days <= 60)).all(),
        "exit_date >= entry_date":
            (pd.to_datetime(wins.exit_date) >= pd.to_datetime(wins.entry_date)).all(),
    }
    allok = True
    for name, ok in checks.items():
        allok &= bool(ok)
        w(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    w("")
    w(f"  Winner profile: avg {wins.return_pct.mean():.2f}%  median {wins.return_pct.median():.2f}%  "
      f"avg R {wins.r_multiple.mean():.2f}  avg hold {wins.hold_days.mean():.1f}d")
    w(f"  by exit class: {wins.outcome.value_counts().to_dict()}")
    w(f"  >= +10% winners: {(wins.return_pct >= 10).sum()} "
      f"(sum {wins[wins.return_pct >= 10].return_pct.sum():.0f}% of total "
      f"{wins.return_pct.sum():.0f}% gross profit)")
    w("")
    w("  Full winner table (sorted by return):")
    w(f"  {'#':>3} {'symbol':<12} {'gap':<10} {'entry':>8} {'ret%':>7} {'R':>6} "
      f"{'mfe%':>7} {'risk%':>6} {'hold':>5} {'brk':<10} {'out':<15}")
    ws = wins.sort_values("return_pct", ascending=False)
    for i, (_, t) in enumerate(ws.iterrows(), 1):
        w(f"  {i:>3} {t.symbol:<12} {t.gap_date:<10} {t.entry_price:>8.2f} "
          f"{t.return_pct:>7.2f} {t.r_multiple:>6.2f} {t.max_gain_pct:>7.2f} "
          f"{t.risk_pct:>6.2f} {int(t.hold_days):>5} {str(t.ema_break_date):<10} "
          f"{t.outcome:<15}")

    # loss-class summary for completeness (the other side of Q3)
    w("")
    w(f"  Loss side ({len(losses)} trades): avg {losses.return_pct.mean():.2f}%, "
      f"worst {losses.return_pct.min():.2f}%, "
      f"gap-through among losses {len(gt[gt.return_pct < 0])}")
    w(f"  Flat ({len(flat)}): outcome {flat.outcome.tolist()} "
      f"(OPEN/zero-return rows count as non-wins in the report)")

    w("")
    w("=" * 96)
    w(f"VERDICT: invariants {'ALL HOLD — no engine bug found' if allok and not inv else 'VIOLATED (see above)'}")
    w("=" * 96)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(L) + "\n")
    print(f"wrote {OUT} ({len(L)} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
