"""
Stage-3B Gap-Up EMA Pullback — LIVE signal logic (exact backtest parity).

Pure functions only: no network, no Telegram, no state files. The EOD scanner
(`src/run_gap_scan`) and the intraday monitor (`src/run_gap_live_scan`) both
drive these, and `tests/test_gap_scan.py` asserts decision-by-decision parity
against the backtest engine (`src/gap_backtester.py`) itself.

Signal lifecycle mirrors the backtest rule-for-rule:

  Rule 1/2/3  gap day: allowed weekday (Mon/Wed), open +5..8% vs prev close,
              close >= +5% vs prev close, signal-day close inside the universe
              price band
  Rule 4      touch: Low pierces BOTH EMA9 and EMA15 within <= max_wait
              sessions after the gap day (deep reset; touch day = gap+1..)
  Rule 5      bounce: green body >= min_bounce_body_pct, Close > EMA9
              (the touch day itself may be the bounce day)
  Rule 6      entry = the bounce candle's Close, inside [min,max]_entry_price
  Rule 7      SL = swing low (min Low from the day after the gap through the
              bounce) - sl_buffer_pct, floored to tick; risk band gates
              [min_risk_pct, max_risk_pct] (3-25% by default)
  Rule 8/9    trail: stop static while Close >= EMA9; first Close < EMA9
              re-anchors the SL just below that candle (monotonic — never
              widens); exit on SL hit (at the open when the market gaps
              through it) or at the hold cap.

Backtest-only concepts intentionally absent here: cooldown between trades is
enforced by the runner (one open position per symbol), and the walk-forward
gap scan is replaced by per-candidate evaluation keyed on gap_date.
"""

from __future__ import annotations

import html
from typing import Any, Dict, List, Optional

import pandas as pd

from src.gap_backtester import _floor_tick, _fmt_dt, _simulate_forward, compute_ema_pairs
from src.market_cap import market_cap_ok

# Alert triggers (session-ledger dedup keys; distinct from Stage-1/2 triggers)
TRIGGER_GAP_WATCH = "GAP_WATCH"
TRIGGER_GAP_ENTRY = "GAP_ENTRY"
TRIGGER_GAP_EXIT = "GAP_EXIT"
TRIGGER_LIVE_BREACH = "SL_BREACH"
TRIGGER_LIVE_FORMING = "GAP_ENTRY_FORMING"
TRIGGER_LIVE_TRAIL = "TRAIL_WATCH"

_DOW_NUMS = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
_DOW_NAMES = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}


def _gates(cfg: Dict[str, Any]) -> Dict[str, Any]:
    g = cfg.get("gap_pullback", {}) or {}
    u = cfg.get("universe", {}) or {}
    dow_cfg = g.get("allowed_gap_dows", ["Mon", "Wed"])
    allowed = (
        {_DOW_NUMS[str(d)[:3].capitalize()] for d in dow_cfg if str(d)[:3].capitalize() in _DOW_NUMS}
        if dow_cfg
        else None
    )
    return {
        "min_gap": float(g.get("min_gap_pct", 5.0)),
        "max_gap": float(g.get("max_gap_pct", 8.0)),
        "min_close_gain": float(g.get("min_close_gain_pct", 5.0)),
        "max_wait": max(1, int(g.get("max_wait_days", 4))),
        "require_both": bool(g.get("require_both_ema_touch", True)),
        "touch_tol": float(g.get("ema_touch_tolerance_pct", 0.0)) / 100.0,
        "min_body": float(g.get("min_bounce_body_pct", 0.0)),
        "sl_buffer": float(g.get("sl_buffer_pct", 0.02)),
        "min_risk": float(g.get("min_risk_pct", 3.0)),
        "max_risk": float(g.get("max_risk_pct", 25.0)),
        "min_entry": float(g.get("min_entry_price", 100.0)),
        "max_entry": float(g.get("max_entry_price", 2000.0)),
        "min_signal_price": float(g.get("min_signal_price", 0.0)),
        "min_mcap": float(g.get("min_market_cap_cr", 0.0)),
        "warmup": max(1, int(g.get("ema_warmup_bars", 20))),
        "hold_cap": int(g.get("max_hold_days", 15)),
        "fast": int(g.get("ema_fast", 9)),
        "slow": int(g.get("ema_slow", 15)),
        "allowed_dows": allowed,
        "u_min": float(u.get("min_price", 0.0)),
        "u_max": float(u.get("max_price", float("inf"))),
    }


def detect_gap_day(df: pd.DataFrame, cfg: Dict[str, Any], idx: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """
    Rule 1-3 on bar `idx` (default: last bar of df). Returns the discovery
    payload for state/gap_candidates.json, or None when the bar is not a
    qualifying gap day. Mirrors the backtest's gap-day gate exactly.
    """
    if df is None or df.empty or len(df) < 2:
        return None
    k = len(df) - 1 if idx is None else int(idx)
    if k < 1:
        return None
    g = _gates(cfg)
    if k < g["warmup"]:
        return None  # EMA settled-bar skip (parity with the backtest loop start)

    bar_ts = pd.Timestamp(df.index[k])
    if g["allowed_dows"] is not None and bar_ts.day_of_week not in g["allowed_dows"]:
        return None

    opens = df["Open"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    prev_c = closes[k - 1]
    if prev_c <= 0:
        return None

    gap_pct = (opens[k] / prev_c - 1.0) * 100.0
    if gap_pct < g["min_gap"] or gap_pct > g["max_gap"]:
        return None
    close_pct = (closes[k] / prev_c - 1.0) * 100.0
    if close_pct < g["min_close_gain"]:
        return None
    if closes[k] < g["u_min"] or closes[k] > g["u_max"]:
        return None  # Stage-3 parity: universe price band on the signal-day close
    if g["min_signal_price"] > 0.0 and closes[k] <= g["min_signal_price"]:
        return None  # USER FILTER: gap-day close must be > ₹100 (penny gap-downs)

    return {
        "gap_date": _fmt_dt(df.index[k]),
        "dow": _DOW_NAMES.get(bar_ts.day_of_week, ""),
        "prev_close": round(float(prev_c), 2),
        "gap_open_pct": round(float(gap_pct), 2),
        "gap_close_pct": round(float(close_pct), 2),
        "signal_close": round(float(closes[k]), 2),
    }


def recheck_gap_day(df: pd.DataFrame, candidate: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """
    Re-run the gap-day gates on the candidate's own gap bar, for candidates
    queued from a forming candle (no `gap_settled` flag). `df` must hold
    settled bars only.

    Status: unsettled (gap bar not in the data yet) / valid (+ settled `gap`
    payload) / invalid (the gap day did not hold its gates into the close).
    """
    k = int(df.index.get_indexer([pd.Timestamp(str(candidate["gap_date"]))])[0])
    if k < 0:
        return {"status": "unsettled"}
    gap = detect_gap_day(df, cfg, idx=k)
    return {"status": "valid", "gap": gap} if gap is not None else {"status": "invalid"}


def watch_alert_actionable(candidate: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    """False when the gap-day close is above the entry band: such a stock is
    still tracked (a deep pullback can bring it back inside the band, exactly
    as in the backtest) but a GAP WATCH alert for it would be noise."""
    max_entry = _gates(cfg)["max_entry"]
    return max_entry <= 0.0 or float(candidate.get("signal_close") or 0.0) <= max_entry


def entry_decision(
    df: pd.DataFrame,
    ema9: Any,
    ema15: Any,
    candidate: Dict[str, Any],
    cfg: Dict[str, Any],
    market_cap_cr: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Evaluate one pending gap candidate against the bars in `df` (last bar =
    latest settled session for the EOD scanner, the forming session for the
    intraday monitor).

    `market_cap_cr` is the symbol's current market cap in ₹ Cr (None =
    unverified → fail-open); the signal-price / market-cap USER FILTERS are
    re-checked here so candidates queued BEFORE the filters existed still
    cannot enter (new discoveries are filtered in `detect_gap_day`).

    Status:
      pending   window (gap + max_wait sessions) still open, trigger not hit
      entry     bounce confirmed on the LAST bar -> actionable now
      expired   window closed without touch/bounce
      missed    bounce happened on an earlier bar (scanner was down) — the
                backtest would have entered at that close; live cannot
      rejected  trigger hit but a gate failed (entry band / risk band / SL /
                signal price / market cap)
      error     gap_date missing from the data
    """
    g = _gates(cfg)
    # USER FILTERS first — cheap, symbol-level, no bar work needed.
    if g["min_signal_price"] > 0.0:
        sc = float(candidate.get("signal_close") or 0.0)
        if 0.0 < sc <= g["min_signal_price"]:
            return {"status": "rejected", "reason": "signal_price", "signal_close": round(sc, 2)}
    if not market_cap_ok(market_cap_cr, g["min_mcap"]):
        return {"status": "rejected", "reason": "market_cap", "market_cap_cr": market_cap_cr}
    try:
        indexer = df.index.get_indexer([pd.Timestamp(str(candidate["gap_date"]))])
        g_idx = int(indexer[0]) if len(indexer) else -1
    except Exception:
        g_idx = -1
    if g_idx < 0:
        return {"status": "error", "reason": "gap_date_not_in_data", "gap_date": candidate.get("gap_date")}

    today = len(df) - 1
    if g_idx >= today:
        return {"status": "pending", "reason": "window_not_started"}

    window_end = min(today, g_idx + g["max_wait"])
    lows = df["Low"].to_numpy(dtype=float)
    opens = df["Open"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)

    # Rule 4 — touch (first session whose Low reaches the EMA cluster)
    touch_idx: Optional[int] = None
    for j in range(g_idx + 1, window_end + 1):
        hit9 = lows[j] <= ema9[j] * (1.0 + g["touch_tol"])
        hit15 = lows[j] <= ema15[j] * (1.0 + g["touch_tol"])
        if (hit9 and hit15) if g["require_both"] else (hit9 or hit15):
            touch_idx = j
            break
    if touch_idx is None:
        if today < g_idx + g["max_wait"]:
            return {"status": "pending", "reason": "awaiting_touch"}
        return {"status": "expired", "reason": "no_touch"}

    # Rule 5 — bounce (touch day allowed)
    bounce_idx: Optional[int] = None
    for j in range(touch_idx, window_end + 1):
        o_j = opens[j]
        if o_j <= 0:
            continue
        body_pct = (closes[j] - o_j) / o_j * 100.0
        if closes[j] > o_j and body_pct >= g["min_body"] and closes[j] > ema9[j]:
            bounce_idx = j
            break
    if bounce_idx is None:
        if today < g_idx + g["max_wait"]:
            return {"status": "pending", "reason": "awaiting_bounce"}
        return {"status": "expired", "reason": "no_bounce"}

    if bounce_idx < today:
        return {
            "status": "missed",
            "reason": "bounce_not_seen_live",
            "bounce_date": _fmt_dt(df.index[bounce_idx]),
        }

    # Rule 6 — entry at the bounce close, price band
    entry_price = float(closes[bounce_idx])
    if entry_price <= 0:
        return {"status": "rejected", "reason": "invalid_close"}
    if g["min_entry"] > 0.0 and entry_price < g["min_entry"]:
        return {"status": "rejected", "reason": "entry_band", "entry_price": round(entry_price, 2)}
    if g["max_entry"] > 0.0 and entry_price > g["max_entry"]:
        return {"status": "rejected", "reason": "entry_band", "entry_price": round(entry_price, 2)}

    # Rule 7 — swing low / SL / risk band
    swing_low = float(lows[g_idx + 1 : bounce_idx + 1].min())
    sl_init = _floor_tick(swing_low * (1.0 - g["sl_buffer"] / 100.0))
    if sl_init <= 0 or entry_price <= sl_init:
        return {"status": "rejected", "reason": "invalid_sl"}
    risk_pct = (entry_price - sl_init) / entry_price * 100.0
    if g["min_risk"] > 0.0 and risk_pct < g["min_risk"]:
        return {"status": "rejected", "reason": "risk_band", "risk_pct": round(risk_pct, 2)}
    if g["max_risk"] > 0.0 and risk_pct > g["max_risk"]:
        return {"status": "rejected", "reason": "risk_band", "risk_pct": round(risk_pct, 2)}

    # Which EMA(s) did the touch pierce? (alert text parity with the report)
    e9_hit = lows[touch_idx] <= ema9[touch_idx] * (1.0 + g["touch_tol"])
    e15_hit = lows[touch_idx] <= ema15[touch_idx] * (1.0 + g["touch_tol"])
    touch_ema = "EMA9/EMA15" if (e9_hit and e15_hit) else ("EMA9" if e9_hit else "EMA15")

    return {
        "status": "entry",
        "gap_date": _fmt_dt(df.index[g_idx]),
        "touch_date": _fmt_dt(df.index[touch_idx]),
        "touch_ema": touch_ema,
        "bounce_date": _fmt_dt(df.index[bounce_idx]),
        "wait_days": int(bounce_idx - g_idx),
        "entry_date": _fmt_dt(df.index[bounce_idx]),
        "entry_price": round(entry_price, 2),
        "swing_low": round(swing_low, 2),
        "sl_price": round(float(sl_init), 2),
        "risk_pct": round(float(risk_pct), 2),
    }


def manage_position(
    df: pd.DataFrame,
    ema9: Any,
    position: Dict[str, Any],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Re-simulate an open position forward through the last bar of `df` using
    the BACKTEST's own `_simulate_forward` — management decisions are therefore
    bit-identical to the engine (SL-at-open gap-through, SL fill, Rule-9
    re-anchor, hold cap). Stateless: the stored position is only a record.
    """
    g = _gates(cfg)
    try:
        entry_idx = int(df.index.get_loc(pd.Timestamp(str(position["entry_date"]))))
    except Exception:
        return {"status": "error", "reason": "entry_date_not_in_data"}
    today = len(df) - 1
    if today <= entry_idx:
        return {"status": "open"}

    sim, _exit_idx = _simulate_forward(
        df=df,
        entry_idx=entry_idx,
        entry_price=float(position["entry_price"]),
        sl_init=float(position["sl_price"]),
        ema9=ema9,
        sl_buffer_pct=g["sl_buffer"],
        max_hold_days=g["hold_cap"],
    )
    if sim is None:
        return {"status": "error", "reason": "simulate_failed"}

    if str(sim["outcome"]) == "OPEN":
        return {
            "status": "open",
            "final_sl_price": round(float(sim["final_sl"]), 2),
            "ema_break_date": str(sim["ema_break_date"]),
            "sl_move_date": str(sim["sl_move_date"]),
        }

    exit_price = float(sim["exit_price"])
    final_sl = float(sim["final_sl"])
    return {
        "status": "exited",
        "outcome": str(sim["outcome"]),
        "exit_date": _fmt_dt(df.index[_exit_idx]),
        "exit_price": round(exit_price, 2),
        "final_sl_price": round(final_sl, 2),
        # True when the fill landed BELOW the active stop (gap-through: the
        # market opened under the SL, so no fill at the stop was possible).
        "gap_through": bool(exit_price < final_sl - 1e-9),
        "return_pct": float(sim["ret_pct"]),
        "r_multiple": float(sim["r_mult"]),
        "hold_days": int(_exit_idx - entry_idx),
        "ema_break_date": str(sim["ema_break_date"]),
        "sl_move_date": str(sim["sl_move_date"]),
    }


# --------------------------------------------------------------------------- #
# Telegram captions (HTML) — same style as the Stage-1/2 formatters
# --------------------------------------------------------------------------- #

def _tv_link(symbol: str, tv_url_template: str) -> str:
    try:
        return str(tv_url_template).format(symbol=symbol)
    except Exception:
        return ""


def format_watch_alert(cand: Dict[str, Any], cfg: Dict[str, Any], tv_url_template: str = "") -> str:
    """Stage-1/2-style caption: header link + facts + 🎯 TRADE PLAN block."""
    g = _gates(cfg)
    sym = html.escape(str(cand["symbol"]))
    name = html.escape(str(cand.get("company_name") or sym)[:30])
    link = _tv_link(cand["symbol"], tv_url_template)
    head = (
        f"👀 <b>GAP WATCH: <a href='{link}'>{sym}</a></b> ({name})"
        if link
        else f"👀 <b>GAP WATCH: {sym}</b> ({name})"
    )
    lines = [
        head,
        f"🕒 Gap {cand['dow']} <b>{cand['gap_date']}</b> · open <b>+{cand['gap_open_pct']:.2f}%</b>"
        f" → close <b>+{cand['gap_close_pct']:.2f}%</b> (prev ₹{cand['prev_close']:.2f})",
        f"🔎 Window <b>≤{g['max_wait']} sessions</b> for a deep EMA9/EMA15 touch + green bounce close above EMA9",
        "",
        f"🎯 <b>TRADE PLAN (fires on the bounce close):</b>",
        f"• <b>Entry:</b> bounce close · ₹{g['min_entry']:g}–{g['max_entry']:g} band"
        f" · risk {g['min_risk']:g}–{g['max_risk']:g}%",
        f"• <b>Stop Loss:</b> pullback swing low −{g['sl_buffer']:g}% (SL-first fills)",
        f"• <b>Trail:</b> re-anchor below any Close &lt; EMA9 (monotonic, never down)",
        f"• <b>Exit:</b> SL hit or {g['hold_cap']}-session cap · no TP (engine holds to trail/cap)",
    ]
    return "\n".join(lines)


def format_entry_alert(d: Dict[str, Any], cfg: Dict[str, Any], tv_url_template: str = "", forming: bool = False) -> str:
    g = _gates(cfg)
    sym = html.escape(str(d["symbol"]))
    name = html.escape(str(d.get("company_name") or sym)[:30])
    link = _tv_link(d["symbol"], tv_url_template)
    label = "ENTRY FORMING (must hold into the close)" if forming else "GAP-PULLBACK ENTRY"
    icon = "⏳" if forming else "🚨"
    head = (
        f"{icon} <b>{label}: <a href='{link}'>{sym}</a></b> ({name})"
        if link
        else f"{icon} <b>{label}: {sym}</b> ({name})"
    )
    lines = [
        head,
        f"🕒 Gap <b>{d['gap_date']}</b> (+{d['gap_open_pct']:.2f}% / +{d['gap_close_pct']:.2f}%)"
        f" → touch <b>{d['touch_date']}</b> ({d['touch_ema']})"
        f" → bounce <b>{d['bounce_date']}</b> (wait {d['wait_days']}d)",
        f"💹 Entry <b>₹{d['entry_price']:.2f}</b> · risk <b>{d['risk_pct']:.2f}%</b>"
        f" · SL ₹{d['sl_price']:.2f} (swing ₹{d['swing_low']:.2f} −{g['sl_buffer']:g}%)",
        "",
        f"🎯 <b>TRADE PLAN:</b>",
        f"• <b>Entry:</b> ₹{d['entry_price']:.2f} (bounce close above EMA9)",
        f"• <b>Stop Loss:</b> ₹{d['sl_price']:.2f} (−{d['risk_pct']:.2f}% below swing low · SL-first fills)",
        f"• <b>Trail:</b> re-anchor below any Close &lt; EMA9 (monotonic, never down)",
        f"• <b>Exit:</b> SL hit or {g['hold_cap']}-session cap · no TP (engine holds to trail/cap)",
    ]
    if forming:
        lines.append("<i>Forming candle — the trigger must survive the close; EOD scan confirms.</i>")
    return "\n".join(lines)


def format_exit_alert(pos: Dict[str, Any], res: Dict[str, Any], cfg: Dict[str, Any], tv_url_template: str = "") -> str:
    g = _gates(cfg)
    link = _tv_link(pos["symbol"], tv_url_template)
    outcome = str(res.get("outcome", ""))
    label = {"SL_HIT": "STOP HIT", "EMA_BREAK_EXIT": "EMA9-TRAIL STOP", "TIME_EXIT": "HOLD CAP"}.get(outcome, outcome)
    arrow = " ▼ gapped through the stop (filled at the open)" if res.get("gap_through") else ""
    ret = float(res.get("return_pct", 0.0))
    sign = "✅" if ret > 0 else ("➖" if ret == 0 else "🛑")
    r = float(res.get("r_multiple", 0.0))
    hold = int(res.get("hold_days", 0))
    sym = html.escape(str(pos["symbol"]))
    name = html.escape(str(pos.get("company_name") or sym)[:30])
    head = (
        f"{sign} <b>EXIT {label}: <a href='{link}'>{sym}</a></b> ({name})"
        if link
        else f"{sign} <b>EXIT {label}: {sym}</b> ({name})"
    )
    lines = [
        head,
        f"🕒 Entry ₹{float(pos['entry_price']):.2f} ({pos['entry_date']}) →"
        f" exit <b>₹{float(res['exit_price']):.2f}</b> ({res['exit_date']})"
        f" = <b>{ret:+.2f}%</b> ({r:+.2f}R)",
        f"💹 Held {hold} sessions · gap {pos['gap_date']}{arrow}",
        "",
        f"🎯 <b>TRADE PLAN (as executed):</b>",
        f"• <b>Entry:</b> ₹{float(pos['entry_price']):.2f} · initial SL ₹{float(pos['sl_price']):.2f}"
        f" (swing −{g['sl_buffer']:g}%)",
        f"• <b>Trail:</b> re-anchored to ₹{float(res['final_sl_price']):.2f} by the EMA9 rule (monotonic)",
        f"• <b>Exit:</b> {label} @ ₹{float(res['exit_price']):.2f} = <b>{ret:+.2f}%</b> ({r:+.2f}R)"
        f" in {hold} sessions",
    ]
    return "\n".join(lines)


def format_breach_alert(pos: Dict[str, Any], res: Dict[str, Any], live_price: float, cfg: Dict[str, Any], tv_url_template: str = "") -> str:
    """Intraday SL breach: price has traded through the active stop — exit now."""
    link = _tv_link(pos["symbol"], tv_url_template)
    arrow = " (market gapped through the stop)" if res.get("gap_through") else ""
    sym = html.escape(str(pos["symbol"]))
    name = html.escape(str(pos.get("company_name") or sym)[:30])
    head = (
        f"🚨 <b>STOP BREACH (exit now): <a href='{link}'>{sym}</a></b> ({name})"
        if link
        else f"🚨 <b>STOP BREACH (exit now): {sym}</b> ({name})"
    )
    entry_p = float(pos["entry_price"])
    live_ret = (live_price - entry_p) / entry_p * 100.0 if entry_p > 0 else 0.0
    final_sl = float(res.get("final_sl_price", pos["final_sl_price"]))
    lines = [
        head,
        f"🕒 Entry ₹{entry_p:.2f} ({pos['entry_date']}) · gap {pos['gap_date']}",
        f"💹 Active SL ₹{final_sl:.2f} — live ₹{live_price:.2f}{arrow}"
        f" · open result <b>{live_ret:+.2f}%</b>",
        "",
        f"🎯 <b>TRADE PLAN (exit now):</b>",
        f"• <b>Stop Loss:</b> ₹{final_sl:.2f} traded through — the backtest exits here intraday;"
        f" do not wait for the close",
        f"• <b>Entry:</b> ₹{entry_p:.2f} ({pos['entry_date']}) · risk was {float(pos.get('risk_pct', 0.0)):.2f}%",
        f"• <b>After exit:</b> gap cooldown — no re-entry on this gap",
    ]
    return "\n".join(lines)


def format_trail_alert(pos: Dict[str, Any], new_sl: float, cfg: Dict[str, Any], tv_url_template: str = "") -> str:
    g = _gates(cfg)
    link = _tv_link(pos["symbol"], tv_url_template)
    sym = html.escape(str(pos["symbol"]))
    name = html.escape(str(pos.get("company_name") or sym)[:30])
    head = (
        f"🔁 <b>TRAIL RE-ANCHOR (at today's close): <a href='{link}'>{sym}</a></b> ({name})"
        if link
        else f"🔁 <b>TRAIL RE-ANCHOR (at today's close): {sym}</b> ({name})"
    )
    old_sl = float(pos["final_sl_price"])
    lines = [
        head,
        f"🕒 Entry ₹{float(pos['entry_price']):.2f} ({pos['entry_date']}) · gap {pos['gap_date']}",
        f"💹 SL ₹{old_sl:.2f} → <b>₹{new_sl:.2f}</b> (forming candle closing below EMA9)",
        "",
        f"🎯 <b>TRADE PLAN:</b>",
        f"• <b>Stop Loss:</b> ₹{old_sl:.2f} → ₹{new_sl:.2f} — just under today's low (monotonic, never down)",
        f"• <b>Trail:</b> the next Close &lt; EMA9 re-anchors again at that candle's low −{g['sl_buffer']:g}%",
        f"• <b>Exit:</b> SL hit or {g['hold_cap']}-session cap · no TP",
    ]
    return "\n".join(lines)


def group_candidates(candidates: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Symbol -> candidates sorted by gap_date (oldest first = engine order)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for c in candidates:
        if not isinstance(c, dict) or not c.get("symbol") or not c.get("gap_date"):
            continue
        out.setdefault(str(c["symbol"]).strip().upper(), []).append(c)
    for sym in out:
        out[sym].sort(key=lambda c: str(c["gap_date"]))
    return out


def compute_ema_for(df: pd.DataFrame, cfg: Dict[str, Any]):
    """EMA9/EMA15 over the full provided history (fetch period must match the
    backtest's `fetcher.daily_period` so values are identical)."""
    g = _gates(cfg)
    return compute_ema_pairs(df["Close"].to_numpy(dtype=float), g["fast"], g["slow"])


def pdc_addon_entry_decision(
    df: pd.DataFrame,
    candidate: Dict[str, Any],
    cfg: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """
    Additive 9+15 Touch + PDC Pullback entry decision (does NOT alter Stage 3B
    `entry_decision`). Fires ONLY when:
      - Gap day % is in [5.0, 7.0] (opt_max_gap_pct default 7.0)
      - Dip candle (after gap day, within max_wait_days) has Low <= EMA9 AND <= EMA15
      - The NEXT candle (touch_idx + 1, latest bar in df) closes > EMA9 AND > PDC
      - Entry price in [min_entry_price, max_entry_price]
      - Initial risk % in [5.0, 12.0] (opt_min_risk_pct/opt_max_risk_pct)
    """
    if df is None or len(df) < 25:
        return None
    g_cfg = cfg.get("gap_pullback", {})
    g = _gates(cfg)
    gap_pct = float(candidate.get("gap_open_pct", 0.0))
    opt_max_gap = float(g_cfg.get("opt_max_gap_pct", 7.0))
    if gap_pct < g["min_gap"] or gap_pct > opt_max_gap:
        return None

    gap_date = str(candidate.get("gap_date") or "")
    if not gap_date:
        return None

    dates = [_fmt_dt(ts) for ts in df.index]
    try:
        gap_idx = dates.index(gap_date)
    except ValueError:
        return None

    n = len(df)
    entry_idx = n - 1
    max_wait = int(g["max_wait"])
    if entry_idx <= gap_idx + 1 or entry_idx > gap_idx + max_wait:
        return None

    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    ema9, ema15 = compute_ema_pairs(closes, g["fast"], g["slow"])
    touch_tol = float(g_cfg.get("ema_touch_tolerance_pct", 0.0)) / 100.0

    # Dip candle must be the candle immediately BEFORE entry_idx
    touch_idx = entry_idx - 1
    hit9 = lows[touch_idx] <= ema9[touch_idx] * (1.0 + touch_tol)
    hit15 = lows[touch_idx] <= ema15[touch_idx] * (1.0 + touch_tol)
    if not (hit9 and hit15):
        return None

    # Entry candle must close > EMA9 AND > PDC (dip candle's close)
    pdc = float(closes[touch_idx])
    entry_price = float(closes[entry_idx])
    if not (entry_price > float(ema9[entry_idx]) and entry_price > pdc):
        return None

    if g["min_entry"] > 0.0 and entry_price < g["min_entry"]:
        return None
    if g["max_entry"] > 0.0 and entry_price > g["max_entry"]:
        return None

    swing_low = float(np.min(lows[gap_idx + 1 : entry_idx + 1]))
    sl_buffer = float(g["sl_buffer"])
    sl_price = _floor_tick(swing_low * (1.0 - sl_buffer / 100.0))
    if sl_price <= 0 or sl_price >= entry_price:
        return None

    risk_pct = (entry_price - sl_price) / entry_price * 100.0
    opt_min_risk = float(g_cfg.get("opt_min_risk_pct", 5.0))
    opt_max_risk = float(g_cfg.get("opt_max_risk_pct", 12.0))
    if risk_pct < opt_min_risk or risk_pct > opt_max_risk:
        return None

    return {
        "symbol": str(candidate.get("symbol") or "").strip().upper(),
        "company_name": str(candidate.get("company_name") or candidate.get("symbol") or ""),
        "gap_date": gap_date,
        "gap_open_pct": round(gap_pct, 2),
        "touch_date": dates[touch_idx],
        "touch_ema": "9+15",
        "entry_date": dates[entry_idx],
        "entry_price": round(entry_price, 2),
        "pdc": round(pdc, 2),
        "ema9_entry": round(float(ema9[entry_idx]), 2),
        "swing_low": round(swing_low, 2),
        "sl_price": round(sl_price, 2),
        "risk_pct": round(risk_pct, 2),
        "wait_days": int(entry_idx - gap_idx),
        "hold_cap": int(g_cfg.get("opt_max_hold_days", 5)),
    }


def format_pdc_addon_alert(
    d: Dict[str, Any],
    cfg: Dict[str, Any],
    tv_url_template: str = "",
    forming: bool = False,
) -> str:
    """Format the additive [ADD-ON: 9+15 PDC] Telegram alert (distinct from Stage 3B)."""
    link = _tv_link(d["symbol"], tv_url_template)
    sym = html.escape(str(d["symbol"]))
    name = html.escape(str(d.get("company_name") or sym)[:30])
    tag = "LIVE FORMING" if forming else "EOD CONFIRMED"
    head = (
        f"🆕 <b>[ADD-ON: 9+15 PDC] {tag}: <a href='{link}'>{sym}</a></b> ({name})"
        if link
        else f"🆕 <b>[ADD-ON: 9+15 PDC] {tag}: {sym}</b> ({name})"
    )
    return "\n".join([
        head,
        f"📅 Gap {d['gap_date']} (+{d['gap_open_pct']:.1f}%) → 9+15 Dip {d['touch_date']} → Entry {d['entry_date']} ({d['wait_days']}d)",
        f"💹 Entry: <b>₹{d['entry_price']:.2f}</b> (&gt; EMA9 ₹{d['ema9_entry']:.2f} &amp; &gt; PDC ₹{d['pdc']:.2f})",
        f"🛡 SL: <b>₹{d['sl_price']:.2f}</b> (swing low ₹{d['swing_low']:.2f}, risk {d['risk_pct']:.1f}%)",
        f"⏳ Suggested hold cap: <b>{d['hold_cap']} sessions</b> (or SL hit / EMA9 break trail)",
    ])
