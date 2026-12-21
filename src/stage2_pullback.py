"""
Stage-2 failure → EMA9/EMA15 pullback-reclaim watch ("PULLBACK ENTRY").

The add-on the flag scanner was missing: Stage-1 alerts a *pre-breakout* coiled
flag, and most of them break out. Some do not — the very next session the stock
rolls over instead of clearing the shelf and closes back below EMA9/EMA15. Those
failed names are put on a short watch list here (default 10 sessions) and
monitored for the classic green pullback reclaim:

    pullback candle : Close < EMA9 (or EMA15)                    ← the reset
    next candle     : GREEN  (Close > Open)
                      Close > EMA9  AND  Close > VWAP            ← the reclaim

VWAP is the daily candle's own VWAP, i.e. (High + Low + Close) / 3 — the value
a daily chart plots. Because that identity makes "Close > VWAP" equivalent to
"Close sits in the upper half of the candle's own range", the reclaim candle is
necessarily a strong one. `vwap_mode: rolling` switches to a rolling
volume-weighted average instead (see config/settings.yaml → stage2_pullback).

Rules (every threshold lives in config/settings.yaml → stage2_pullback):

  failure   first session AFTER the Stage-1 PRE_BREAKOUT alert (within
            `fail_window_days` sessions) whose Close is below the pullback EMA(s)
            (that candle is itself a valid reset if the next one reclaims)
  watch     exactly `track_days` (10) sessions counted from the failure session
  trigger   the FIRST pullback → reclaim pair inside that window
  entry     the reclaim candle's Close
  SL        pullback swing low (min Low since the failure) − sl_buffer_pct
  trail     the stop re-anchors under any later Close < EMA9 (monotonic)
  exit      stop hit or the `max_hold_sessions` cap (no fixed TP)

LIVE, NOT EOD: the Stage-2 live scanner (every ~10 min) evaluates TODAY's forming
daily candle, so the alert lands during the session. The Stage-1 EOD scan
re-evaluates the settled close afterwards as a catch-up and owns the state file.
Both legs dedupe through the shared `state/daily_alerts.json` session ledger on
trigger PULLBACK_ENTRY with the FAILURE date as the setup key, so a live alert is
never repeated by the EOD leg, and one failure can only ever alert once.

Pure helpers (no network, no state) are at the top; the two orchestration entry
points the runners call are `eod_update()` and `live_check()` at the bottom.
"""

from __future__ import annotations

import html
import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.gap_backtester import _floor_tick, _fmt_dt, compute_ema_pairs

logger = logging.getLogger("stage2_pullback")

VERSION = "stage2-pullback v1"
WATCH_FILE = "stage2_pullback_watch.json"

# Session-ledger trigger keys (distinct from PRE_BREAKOUT / live Stage-2 triggers)
TRIGGER_PULLBACK_ENTRY = "PULLBACK_ENTRY"

# Watch-entry lifecycle
STATUS_WATCHING = "watching"
STATUS_ALERTED = "alerted"
STATUS_MISSED = "missed"
STATUS_EXPIRED = "expired"
STATUS_REJECTED = "rejected"

# `evaluate_pullback_entry` statuses
ST_PENDING = "pending"                    # failure bar is the latest bar
ST_AWAITING_PULLBACK = "awaiting_pullback"  # window open, no reset candle yet
ST_AWAITING_RECLAIM = "awaiting_reclaim"    # reset printed, waiting on the green reclaim
ST_ENTRY = "entry"                        # reclaim printed on the LATEST bar → actionable
ST_MISSED = "missed"                      # reclaim printed on an earlier bar (nobody caught it)
ST_EXPIRED = "expired"                    # window closed with no trigger
ST_REJECTED = "rejected"                  # trigger hit but a gate (risk band) failed
ST_ERROR = "error"                        # failure date not present in the data

_EMA_ALIASES = {
    "EMA9": "EMA9", "9": "EMA9", "FAST": "EMA9",
    "EMA15": "EMA15", "15": "EMA15", "SLOW": "EMA15",
}


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

def _gates(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise the `stage2_pullback` config section (safe on a partial config)."""
    s = (cfg or {}).get("stage2_pullback", {}) or {}

    raw_emas = s.get("pullback_emas", ["EMA9", "EMA15"])
    if isinstance(raw_emas, str):
        raw_emas = [raw_emas]
    below: set[str] = set()
    for item in raw_emas or []:
        key = _EMA_ALIASES.get(str(item).strip().upper().replace(" ", ""))
        if key:
            below.add(key)
    if not below:  # never allow a config typo to make the reset invisible
        below = {"EMA9", "EMA15"}

    return {
        "enabled": bool(s.get("enabled", True)),
        "track_days": max(1, int(s.get("track_days", 10))),
        "fail_window_days": max(1, int(s.get("fail_window_days", 3))),
        "below_ema9": "EMA9" in below,
        "below_ema15": "EMA15" in below,
        "require_below_all": bool(s.get("require_below_all", False)),
        "require_above_ema9": bool(s.get("require_above_ema9", True)),
        "require_above_ema15": bool(s.get("require_above_ema15", False)),
        "require_above_vwap": bool(s.get("require_above_vwap", True)),
        "require_green": bool(s.get("require_green", True)),
        "min_body_pct": float(s.get("min_body_pct", 0.0)),
        "sl_buffer": float(s.get("sl_buffer_pct", 0.02)),
        "min_risk": float(s.get("min_risk_pct", 0.0)),
        "max_risk": float(s.get("max_risk_pct", 0.0)),
        "max_hold": int(s.get("max_hold_sessions", 15)),
        "lookback_days": max(1, int(s.get("discovery_lookback_days", 15))),
        "max_watch": max(1, int(s.get("max_watch", 60))),
        "max_charts": max(0, int(s.get("max_chart_alerts", 6))),
        "min_price": float(s.get("min_price", 0.0)),
        "max_price": float(s.get("max_price", 0.0)),
        "vwap_mode": str(s.get("vwap_mode", "daily_typical")).strip().lower(),
        "rolling_vwap_bars": max(1, int(s.get("rolling_vwap_bars", 20))),
        "fast": int(s.get("ema_fast", 9)),
        "slow": int(s.get("ema_slow", 15)),
        "warmup": max(1, int(s.get("ema_warmup_bars", 20))),
    }


# --------------------------------------------------------------------------- #
# Indicators
# --------------------------------------------------------------------------- #

def day_vwap(
    df: pd.DataFrame,
    mode: str = "daily_typical",
    rolling_bars: int = 20,
) -> np.ndarray:
    """
    Daily VWAP series aligned to `df`.

    daily_typical : (High + Low + Close) / 3 per bar — what a daily chart's VWAP
                    shows for a one-bar session. Close > this ⟺ the Close sits in
                    the upper half of that candle's own range.
    rolling       : volume-weighted average of the typical price over the last N
                    bars (a rolling VWAP line).
    """
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    typical = (highs + lows + closes) / 3.0
    if str(mode).strip().lower() != "rolling":
        return typical
    if "Volume" not in df.columns:
        return pd.Series(typical).rolling(int(rolling_bars), min_periods=1).mean().to_numpy()
    vols = df["Volume"].to_numpy(dtype=float)
    tp_v = pd.Series(typical * vols)
    vol = pd.Series(vols)
    num = tp_v.rolling(int(rolling_bars), min_periods=1).sum().to_numpy()
    den = vol.rolling(int(rolling_bars), min_periods=1).sum().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(den > 0, num / den, typical)
    return np.asarray(out, dtype=float)


def compute_indicators(df: pd.DataFrame, cfg: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(EMA fast, EMA slow, daily VWAP) for the whole frame — causal by construction."""
    g = _gates(cfg)
    closes = df["Close"].to_numpy(dtype=float)
    ema_fast, ema_slow = compute_ema_pairs(closes, g["fast"], g["slow"])
    vwap = day_vwap(df, mode=g["vwap_mode"], rolling_bars=g["rolling_vwap_bars"])
    return ema_fast, ema_slow, vwap


def _resolve_index(df: pd.DataFrame, day: Any) -> int:
    """Bar index for `day`; exact match first, else the last bar at/behind it."""
    if day is None or str(day).strip() in ("", "None"):
        return -1
    try:
        ts = pd.Timestamp(str(day)[:10])
    except (ValueError, TypeError):
        return -1
    indexer = df.index.get_indexer([ts])
    if len(indexer) and indexer[0] >= 0:
        return int(indexer[0])
    pos = int(df.index.searchsorted(ts, side="right")) - 1
    return pos if 0 <= pos < len(df) else -1


def _below_pullback(closes: np.ndarray, ema_fast: np.ndarray, ema_slow: np.ndarray, i: int, g: Dict[str, Any]) -> bool:
    """True when bar i closed below the configured pullback EMA(s)."""
    flags: List[bool] = []
    if g["below_ema9"]:
        flags.append(bool(closes[i] < ema_fast[i]))
    if g["below_ema15"]:
        flags.append(bool(closes[i] < ema_slow[i]))
    if not flags:
        return False
    return all(flags) if g["require_below_all"] else any(flags)


def _emas_below(closes: np.ndarray, ema_fast: np.ndarray, ema_slow: np.ndarray, i: int) -> List[str]:
    """Which EMAs bar i closed under (for the alert/report text)."""
    out: List[str] = []
    if closes[i] < ema_fast[i]:
        out.append("EMA9")
    if closes[i] < ema_slow[i]:
        out.append("EMA15")
    return out


def _is_reclaim(
    opens: np.ndarray,
    closes: np.ndarray,
    ema_fast: np.ndarray,
    ema_slow: np.ndarray,
    vwap: np.ndarray,
    k: int,
    g: Dict[str, Any],
) -> bool:
    """Green candle closing above EMA9 / EMA15 / VWAP, per configuration."""
    if g["require_green"] and not bool(closes[k] > opens[k]):
        return False
    if g["min_body_pct"] > 0.0:
        o = float(opens[k])
        if o <= 0:
            return False
        if (float(closes[k]) - o) / o * 100.0 < g["min_body_pct"]:
            return False
    if g["require_above_ema9"] and not bool(closes[k] > ema_fast[k]):
        return False
    if g["require_above_ema15"] and not bool(closes[k] > ema_slow[k]):
        return False
    if g["require_above_vwap"] and not bool(closes[k] > vwap[k]):
        return False
    return True


# --------------------------------------------------------------------------- #
# Failure detection (Stage-1 pre-breakout alert → Stage-2 failure)
# --------------------------------------------------------------------------- #

def detect_stage2_failure(
    df: pd.DataFrame,
    alert_date: Any,
    cfg: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """
    Did the alerted setup FAIL in Stage-2?

    Looks at the sessions right after the PRE_BREAKOUT alert (`fail_window_days`,
    default 3) for the first Close below the pullback EMA(s). Returns the failure
    record, or None when the stock is still acting like a valid setup.

    Deliberately price-action only: no shelf level is re-read here, because the
    watched name is identified from the alert history (`state/daily_alerts.json`)
    which does not carry the original shelf geometry.
    """
    if df is None or df.empty or len(df) < 3:
        return None
    g = _gates(cfg)
    df = df if df.index.is_monotonic_increasing else df.sort_index()
    n = len(df)
    if n < g["warmup"]:
        return None

    for col in ("Open", "High", "Low", "Close"):
        if col not in df.columns:
            return None

    alert_idx = _resolve_index(df, alert_date)
    if alert_idx < 0 or alert_idx >= n - 1:
        return None  # alert session missing, or it IS the latest bar (no next session yet)

    closes = df["Close"].to_numpy(dtype=float)
    ema_fast, ema_slow, vwap = compute_indicators(df, cfg)
    alert_high = float(df["High"].iloc[alert_idx])

    start = alert_idx + 1
    end = min(n - 1, alert_idx + g["fail_window_days"])
    for i in range(start, end + 1):
        if not _below_pullback(closes, ema_fast, ema_slow, i, g):
            continue
        # Not a failure if the name actually broke out and closed above the
        # alert-day high on an earlier session — that is the breakout working.
        if i > start and bool(closes[i - 1] > alert_high):
            continue
        return {
            "fail_date": _fmt_dt(df.index[i]),
            "fail_close": round(float(closes[i]), 2),
            "fail_ema9": round(float(ema_fast[i]), 2),
            "fail_ema15": round(float(ema_slow[i]), 2),
            "fail_vwap": round(float(vwap[i]), 2),
            "failed_below": _emas_below(closes, ema_fast, ema_slow, i),
            "sessions_after_alert": int(i - alert_idx),
            "alert_close": round(float(closes[alert_idx]), 2),
        }
    return None


# --------------------------------------------------------------------------- #
# Pullback-reclaim trigger
# --------------------------------------------------------------------------- #

def evaluate_pullback_entry(
    df: pd.DataFrame,
    watch: Dict[str, Any],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Evaluate one watch entry against `df` (last bar = the session being judged:
    today's forming candle in the live leg, today's settled close in the EOD leg).

    Scans from the failure session for the FIRST pullback → reclaim pair inside
    `track_days`. The reclaim candle must be the bar AFTER the reset candle, and
    the reset itself may be the failure candle (a one-session reset + reclaim).
    """
    g = _gates(cfg)
    if df is None or df.empty:
        return {"status": ST_ERROR, "reason": "no_data"}
    df = df if df.index.is_monotonic_increasing else df.sort_index()
    for col in ("Open", "High", "Low", "Close"):
        if col not in df.columns:
            return {"status": ST_ERROR, "reason": "missing_ohlc"}

    fail_idx = _resolve_index(df, watch.get("fail_date"))
    if fail_idx < 0:
        return {"status": ST_ERROR, "reason": "fail_date_not_in_data"}

    n = len(df)
    today = n - 1
    if today <= fail_idx:
        return {"status": ST_PENDING, "sessions_since_fail": 0}

    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    ema_fast, ema_slow, vwap = compute_indicators(df, cfg)

    track_days = int(g["track_days"])
    track_end = min(today, fail_idx + track_days)
    in_window = today < fail_idx + track_days

    last_pullback: Optional[Dict[str, Any]] = None
    # The FAILURE candle itself can be the reset: BBOX closed below EMA9 on
    # 15-Dec (the failure) and reclaimed it on 16-Dec, with no extra pullback
    # bar in between. So the reset scan starts AT the failure session.
    for j in range(fail_idx, track_end + 1):
        if not _below_pullback(closes, ema_fast, ema_slow, j, g):
            continue
        reset = {
            "pullback_date": _fmt_dt(df.index[j]),
            "pullback_close": round(float(closes[j]), 2),
            "pullback_ema9": round(float(ema_fast[j]), 2),
            "pullback_ema15": round(float(ema_slow[j]), 2),
            "pullback_below": _emas_below(closes, ema_fast, ema_slow, j),
            "sessions_since_fail": int(j - fail_idx),
        }
        last_pullback = reset
        k = j + 1
        if k > today:
            return {"status": ST_AWAITING_RECLAIM, **reset}
        if k > track_end:
            return {"status": ST_EXPIRED, "reason": "window_closed", **reset}
        if not _is_reclaim(opens, closes, ema_fast, ema_slow, vwap, k, g):
            continue  # this reset did not reclaim — the next reset candles are still scanned

        entry_price = float(closes[k])
        if entry_price <= 0:
            return {"status": ST_REJECTED, "reason": "invalid_close", **reset}
        if g["min_price"] > 0.0 and entry_price < g["min_price"]:
            return {"status": ST_REJECTED, "reason": "price_band", "entry_price": round(entry_price, 2), **reset}
        if g["max_price"] > 0.0 and entry_price > g["max_price"]:
            return {"status": ST_REJECTED, "reason": "price_band", "entry_price": round(entry_price, 2), **reset}

        pullback_low = float(lows[fail_idx : k + 1].min())
        sl_price = float(_floor_tick(pullback_low * (1.0 - g["sl_buffer"] / 100.0)))
        if sl_price <= 0 or entry_price <= sl_price:
            return {"status": ST_REJECTED, "reason": "invalid_sl", "entry_price": round(entry_price, 2), **reset}
        risk_pct = (entry_price - sl_price) / entry_price * 100.0 if entry_price > 0 else 0.0
        if g["min_risk"] > 0.0 and risk_pct < g["min_risk"]:
            return {
                "status": ST_REJECTED, "reason": "risk_band", "entry_price": round(entry_price, 2),
                "risk_pct": round(float(risk_pct), 2), **reset,
            }
        if g["max_risk"] > 0.0 and risk_pct > g["max_risk"]:
            return {
                "status": ST_REJECTED, "reason": "risk_band", "entry_price": round(entry_price, 2),
                "risk_pct": round(float(risk_pct), 2), **reset,
            }

        o_k = float(opens[k])
        body_pct = ((entry_price - o_k) / o_k * 100.0) if o_k > 0 else 0.0
        prev_close = float(closes[k - 1]) if k > 0 else entry_price
        return {
            "status": ST_ENTRY if k == today else ST_MISSED,
            "reason": "reclaim_on_latest_bar" if k == today else "reclaim_not_seen_live",
            **reset,
            "entry_date": _fmt_dt(df.index[k]),
            "entry_price": round(entry_price, 2),
            "entry_open": round(o_k, 2),
            "entry_high": round(float(highs[k]), 2),
            "entry_low": round(float(lows[k]), 2),
            "entry_ema9": round(float(ema_fast[k]), 2),
            "entry_ema15": round(float(ema_slow[k]), 2),
            "entry_vwap": round(float(vwap[k]), 2),
            "body_pct": round(float(body_pct), 2),
            "day_chg_pct": round((entry_price / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else 0.0,
            "pullback_low": round(pullback_low, 2),
            "sl_price": round(sl_price, 2),
            "risk_pct": round(float(risk_pct), 2),
            "sessions_since_fail": int(k - fail_idx),
            "track_days": track_days,
            "sessions_left": int(max(0, fail_idx + track_days - k)),
        }

    if last_pullback is not None:
        return {"status": ST_AWAITING_RECLAIM, **last_pullback}
    if in_window:
        return {"status": ST_AWAITING_PULLBACK, "sessions_since_fail": int(today - fail_idx), "track_days": track_days}
    return {"status": ST_EXPIRED, "reason": "no_reset_candle", "track_days": track_days}


# --------------------------------------------------------------------------- #
# Watch-list state
# --------------------------------------------------------------------------- #

def _state_path(cfg: Dict[str, Any]) -> Path:
    return Path(cfg["runtime"]["state_dir"]) / WATCH_FILE


def load_watch_state(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Load `state/stage2_pullback_watch.json` (tolerant of a missing/corrupt file)."""
    path = _state_path(cfg)
    default: Dict[str, Any] = {"version": VERSION, "watch": [], "history": []}
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Unreadable %s — starting from an empty pullback watch.", path)
        return default
    if not isinstance(data, dict):
        return default
    watch = [w for w in data.get("watch", []) if isinstance(w, dict) and w.get("symbol") and w.get("fail_date")]
    history = [w for w in data.get("history", []) if isinstance(w, dict)]
    return {"version": data.get("version", VERSION), "watch": watch, "history": history}


def save_watch_state(cfg: Dict[str, Any], state: Dict[str, Any], now: datetime) -> Path:
    path = _state_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": VERSION,
        "updated_at_ist": now.strftime("%Y-%m-%d %H:%M:%S IST"),
        "watch": state.get("watch", []),
        "history": state.get("history", [])[-200:],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def watching_entries(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Active watch entries (status `watching`, or legacy entries with no status)."""
    if not _gates(cfg)["enabled"]:
        return []
    state = load_watch_state(cfg)
    return [w for w in state["watch"] if str(w.get("status", STATUS_WATCHING)) == STATUS_WATCHING]


def watched_symbols(cfg: Dict[str, Any]) -> List[str]:
    """Unique symbols the live scanner must add to its fetch/scan list."""
    return sorted({str(w["symbol"]).strip().upper() for w in watching_entries(cfg)})


# --------------------------------------------------------------------------- #
# Alert caption (Stage-1/2 HTML style)
# --------------------------------------------------------------------------- #

def _tv_link(symbol: str, tv_url_template: str) -> str:
    try:
        return str(tv_url_template).format(symbol=symbol)
    except Exception:  # noqa: BLE001 - a bad template must not break an alert
        return ""


def format_pullback_entry_alert(
    d: Dict[str, Any],
    cfg: Dict[str, Any],
    tv_url_template: str = "",
    forming: bool = False,
) -> str:
    """Stage-1/2-style caption: header link + failure/pullback facts + TRADE PLAN."""
    g = _gates(cfg)
    sym = html.escape(str(d.get("symbol") or ""))
    name = html.escape(str(d.get("company_name") or sym)[:30])
    link = _tv_link(str(d.get("symbol") or ""), tv_url_template)
    stamp = html.escape(str(d.get("timestamp_ist") or ""))
    head = (
        f"🔁 <b>PULLBACK ENTRY: <a href='{link}'>{sym}</a></b> ({name})"
        if link
        else f"🔁 <b>PULLBACK ENTRY: {sym}</b> ({name})"
    )

    below = "/".join(d.get("pullback_below") or d.get("failed_below") or ["EMA9"])
    fail_line = (
        f"📉 Stage-1 alert <b>{d.get('alert_date', '-')}</b>"
        + (f" (setup {d['setup_date']})" if d.get("setup_date") and d.get("setup_date") != "*" else "")
        + f" → failed <b>{d.get('fail_date', '-')}</b> closing under {below}"
    )
    reclaim_line = (
        f"🔁 Pullback <b>{d.get('pullback_date', '-')}</b> "
        f"(₹{float(d.get('pullback_close') or 0):,.2f}) → reclaim <b>{d.get('entry_date', '-')}</b>: "
        f"green <b>{float(d.get('body_pct') or 0):+.2f}%</b> · EMA9 ₹{float(d.get('entry_ema9') or 0):,.2f}"
        f" · VWAP ₹{float(d.get('entry_vwap') or 0):,.2f}"
    )
    day_line = (
        f"💹 Entry <b>₹{float(d.get('entry_price') or 0):,.2f}</b>"
        f" ({float(d.get('day_chg_pct') or 0):+.2f}% on the day)"
        f" · session <b>{int(d.get('sessions_since_fail') or 0)}/{int(d.get('track_days') or g['track_days'])}</b> of the failure watch"
    )

    lines = [
        head,
        f"🕒 {stamp}" + (" · forming candle — must hold into the close" if forming else ""),
        fail_line,
        reclaim_line,
        day_line,
        "",
        "🎯 <b>TRADE PLAN:</b>",
        f"• <b>Entry:</b> ₹{float(d.get('entry_price') or 0):,.2f} (reclaim close above EMA9 + VWAP)",
        f"• <b>Stop Loss:</b> ₹{float(d.get('sl_price') or 0):,.2f}"
        f" <i>(pullback low ₹{float(d.get('pullback_low') or 0):,.2f} −{g['sl_buffer']:g}%)</i>"
        f" = risk <b>{float(d.get('risk_pct') or 0):.2f}%</b>",
        "• <b>Trail:</b> re-anchor under any later Close &lt; EMA9 (monotonic, never down)",
        f"• <b>Exit:</b> stop hit or {g['max_hold']}-session cap · no fixed TP (EMA9 trail owns the exit)",
    ]
    if forming:
        lines.append("<i>Live trigger on today's forming candle; the EOD scan confirms the settled close.</i>")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Delivery + orchestration
# --------------------------------------------------------------------------- #

def _deliver(
    *,
    cfg: Dict[str, Any],
    session_ledger: Any,
    notifier: Any,
    charts_dir: str | Path,
    df: pd.DataFrame,
    payload: Dict[str, Any],
    text: str,
    charts_left: int,
    now: datetime,
    dry_run: bool,
) -> Tuple[bool, bool, bool]:
    """
    Send one pullback alert (chart + caption, text fallback).

    Returns (delivered, chart_used, dedup_suppressed).
    """
    sym = str(payload.get("symbol") or "").strip().upper()
    setup = str(payload.get("fail_date") or "")
    if session_ledger is not None and not session_ledger.is_eligible(now.date(), sym, setup, TRIGGER_PULLBACK_ENTRY):
        return False, False, True

    send_charts = bool((cfg.get("telegram", {}) or {}).get("send_charts", True))
    delivered = False
    chart_used = False
    if send_charts and charts_left > 0 and notifier is not None and df is not None and not df.empty:
        try:
            from src.chart_generator import generate_pullback_chart

            chart_path = Path(charts_dir) / f"PULLBACK_{sym}_{setup}.png"
            generate_pullback_chart(
                symbol=sym,
                df_daily=df,
                output_path=chart_path,
                plan=payload,
            )
            delivered = bool(notifier.send_photo(chart_path, text))
            chart_used = delivered
        except Exception as exc:  # noqa: BLE001 - a chart failure must not lose the alert
            logger.warning("Pullback chart failed for %s (%s) — sending text", sym, exc)
            delivered = False

    if not delivered and notifier is not None:
        delivered = bool(notifier.send_message(text))

    if delivered and not dry_run and session_ledger is not None:
        session_ledger.mark_sent(now.date(), sym, setup, TRIGGER_PULLBACK_ENTRY)
    return delivered, chart_used, False


def _entry_payload(watch: Dict[str, Any], res: Dict[str, Any], cfg: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    payload = dict(watch)
    payload.update({k: v for k, v in res.items() if k != "status"})
    payload["symbol"] = str(watch.get("symbol") or "").strip().upper()
    payload["company_name"] = watch.get("company_name") or payload["symbol"]
    payload["timestamp_ist"] = now.strftime("%Y-%m-%d %H:%M IST")
    payload["kind"] = "entry"
    payload["track_days"] = int(res.get("track_days") or _gates(cfg)["track_days"])
    return payload


def _close_watch_entry(
    state: Dict[str, Any],
    entry: Dict[str, Any],
    status: str,
    now: datetime,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Move an entry out of `watch` into `history` with a terminal status."""
    if any(w is entry for w in state["watch"]):
        state["watch"] = [w for w in state["watch"] if w is not entry]
    elif entry in state["watch"]:
        state["watch"].remove(entry)
    record = dict(entry)
    record.update({"status": status, "closed_at_ist": now.strftime("%Y-%m-%d %H:%M:%S IST")})
    if extra:
        record.update(extra)
    state["history"].append(record)


def eod_update(
    cfg: Dict[str, Any],
    daily_map: Dict[str, pd.DataFrame],
    session_ledger: Any,
    notifier: Any,
    charts_dir: str | Path,
    now: datetime,
    dry_run: bool = False,
    fetch_missing: Optional[Callable[[str], pd.DataFrame]] = None,
    name_map: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Stage-1 EOD leg: discover new Stage-2 failures from the PRE_BREAKOUT alert
    history, advance every active watch entry on the settled close (EOD catch-up
    for a live alert the tick scheduler may have missed), and persist state.
    """
    g = _gates(cfg)
    if not g["enabled"]:
        return {"enabled": False}

    daily_map = daily_map or {}
    name_map = name_map or {}
    state = load_watch_state(cfg)
    today = now.date()

    def _frame(sym: str) -> Optional[pd.DataFrame]:
        df = daily_map.get(sym)
        if (df is None or df.empty) and fetch_missing is not None:
            try:
                df = fetch_missing(sym)
            except Exception as exc:  # noqa: BLE001 - a single fetch failure must not kill the leg
                logger.warning("Pullback watch: fetch failed for %s: %s", sym, exc)
                df = None
        return df

    # ---------------------------- 1. discover failures ---------------------
    known = {
        (str(w.get("symbol", "")).strip().upper(), str(w.get("alert_date") or ""))
        for w in list(state["watch"]) + list(state["history"])
        if isinstance(w, dict)
    }
    discovered: List[Dict[str, Any]] = []
    rows: List[Tuple[date, str, str]] = []
    for row in sorted(getattr(session_ledger, "alerts", set()) or set()):
        try:
            day_str, sym, setup, trigger = row
        except (TypeError, ValueError):
            continue
        if str(trigger) != "PRE_BREAKOUT":
            continue
        try:
            alert_day = pd.Timestamp(str(day_str)).date()
        except (ValueError, TypeError):
            continue
        if alert_day >= today or (today - alert_day).days > g["lookback_days"]:
            continue
        rows.append((alert_day, str(sym).strip().upper(), str(setup or "*")))

    for alert_day, sym, setup in rows:
        if len(state["watch"]) >= g["max_watch"]:
            logger.info("Pullback watch is full (%d) — not tracking %s.", g["max_watch"], sym)
            break
        if (sym, alert_day.isoformat()) in known:
            continue
        # One ACTIVE watch per symbol: a setup that alerted on consecutive days
        # must not create two watches that fire the same reclaim twice.
        if any(str(w.get("symbol", "")).strip().upper() == sym for w in state["watch"]):
            continue
        df = _frame(sym)
        if df is None or df.empty:
            continue
        failure = detect_stage2_failure(df, alert_day.isoformat(), cfg)
        if not failure:
            continue
        entry = {
            "symbol": sym,
            "company_name": name_map.get(sym, sym),
            "alert_date": alert_day.isoformat(),
            "setup_date": setup,
            "status": STATUS_WATCHING,
            "state": ST_AWAITING_PULLBACK,
            "created_at_ist": now.strftime("%Y-%m-%d %H:%M:%S IST"),
            **failure,
        }
        state["watch"].append(entry)
        known.add((sym, alert_day.isoformat()))
        discovered.append(entry)
        logger.info(
            "Stage-2 FAILURE tracked: %s — Stage-1 alert %s, closed %.2f below %s on %s (watching the next %d sessions)",
            sym,
            alert_day.isoformat(),
            float(failure["fail_close"]),
            "/".join(failure["failed_below"]),
            failure["fail_date"],
            g["track_days"],
        )

    # ------------------------ 2. advance the watch -------------------------
    tv_tpl = (cfg.get("telegram", {}) or {}).get("tradingview_url_template", "")
    alerts: List[Dict[str, Any]] = []
    alerted_this_run: set[str] = set()
    missed: List[str] = []
    expired: List[str] = []
    rejected: List[str] = []
    errors: List[str] = []
    charts_sent = 0

    for entry in list(state["watch"]):
        sym = str(entry.get("symbol") or "").strip().upper()
        if str(entry.get("status", STATUS_WATCHING)) != STATUS_WATCHING:
            continue
        df = _frame(sym)
        if df is None or df.empty:
            errors.append(sym)
            continue
        res = evaluate_pullback_entry(df, entry, cfg)
        status = str(res.get("status"))
        entry["state"] = status

        if status == ST_ENTRY:
            if sym in alerted_this_run:
                _close_watch_entry(state, entry, STATUS_ALERTED, now, {"note": "duplicate_of_run"})
                continue
            payload = _entry_payload(entry, res, cfg, now)
            text = format_pullback_entry_alert(payload, cfg, tv_tpl)
            delivered, chart_used, dupe = _deliver(
                cfg=cfg,
                session_ledger=session_ledger,
                notifier=notifier,
                charts_dir=charts_dir,
                df=df,
                payload=payload,
                text=text,
                charts_left=g["max_charts"] - charts_sent,
                now=now,
                dry_run=dry_run,
            )
            charts_sent += 1 if chart_used else 0
            if dupe:
                logger.info("Pullback entry for %s already alerted today — closing the watch.", sym)
                _close_watch_entry(state, entry, STATUS_ALERTED, now, {"entry_date": payload.get("entry_date"), "entry_price": payload.get("entry_price")})
            elif delivered or dry_run:
                alerted_this_run.add(sym)
                alerts.append(payload)
                logger.info(
                    "PULLBACK ENTRY (EOD catch-up) %s @ ₹%.2f (failure %s, reset %s)",
                    sym, float(payload.get("entry_price") or 0.0), payload.get("fail_date"), payload.get("pullback_date"),
                )
                if not dry_run:
                    _close_watch_entry(state, entry, STATUS_ALERTED, now, {"entry_date": payload.get("entry_date"), "entry_price": payload.get("entry_price")})
            else:
                logger.warning("Pullback entry delivery FAILED for %s — keeping the watch open for a retry.", sym)
        elif status == ST_MISSED:
            missed.append(sym)
            logger.info("Pullback entry for %s happened on %s and was never seen live — watch closed.", sym, res.get("entry_date"))
            _close_watch_entry(state, entry, STATUS_MISSED, now, {"entry_date": res.get("entry_date"), "entry_price": res.get("entry_price")})
        elif status == ST_EXPIRED:
            expired.append(sym)
            _close_watch_entry(state, entry, STATUS_EXPIRED, now, {"expired_reason": res.get("reason")})
        elif status == ST_REJECTED:
            rejected.append(sym)
            _close_watch_entry(state, entry, STATUS_REJECTED, now, {"rejected_reason": res.get("reason")})
        elif status == ST_ERROR:
            # A watch whose failure date can no longer be located (data gap or a
            # corporate action rewriting history) must not linger forever.
            errors.append(sym)
            try:
                age_days = (today - pd.Timestamp(str(entry.get("fail_date"))).date()).days
            except (ValueError, TypeError):
                age_days = 10**6
            if age_days > g["track_days"] * 4:
                _close_watch_entry(state, entry, STATUS_EXPIRED, now, {"expired_reason": "data_unavailable"})
        elif status == ST_PENDING:
            pass  # failure bar is the latest close; nothing to judge yet

    # Housekeeping: anything not actively watched belongs in history, so the
    # watch list stays a true "still waiting for the reclaim" list.
    for stale in list(state["watch"]):
        if str(stale.get("status", STATUS_WATCHING)) != STATUS_WATCHING:
            _close_watch_entry(state, stale, str(stale.get("status")), now)

    if not dry_run:
        save_watch_state(cfg, state, now)

    return {
        "enabled": True,
        "discovered": [w["symbol"] for w in discovered],
        "alerts": [a["symbol"] for a in alerts],
        "alert_payloads": alerts,
        "charts_sent": charts_sent,
        "watching": len(state["watch"]),
        "missed": missed,
        "expired": expired,
        "rejected": rejected,
        "errors": errors,
    }


def live_check(
    cfg: Dict[str, Any],
    daily_map: Dict[str, pd.DataFrame],
    session_ledger: Any,
    notifier: Any,
    charts_dir: str | Path,
    now: datetime,
    dry_run: bool = False,
    market_open: bool = True,
) -> Dict[str, Any]:
    """
    Stage-2 live leg: evaluate TODAY's forming daily candle for every active watch
    entry and fire the pullback entry the moment it qualifies. Read-only on the
    watch state file (the EOD leg owns it).
    """
    g = _gates(cfg)
    if not g["enabled"]:
        return {"enabled": False, "watching": 0, "alerts": []}
    if not market_open:
        return {"enabled": True, "skipped": True, "reason": "market_closed", "watching": 0, "alerts": []}

    entries = watching_entries(cfg)
    if not entries:
        return {"enabled": True, "watching": 0, "alerts": [], "suppressed_by_dedup": 0}

    today = now.date()
    alerts: List[Dict[str, Any]] = []
    suppressed = 0
    errors: List[str] = []
    charts_sent = 0
    tv_tpl = (cfg.get("telegram", {}) or {}).get("tradingview_url_template", "")

    for entry in entries:
        sym = str(entry.get("symbol") or "").strip().upper()
        df = (daily_map or {}).get(sym)
        if df is None or df.empty:
            errors.append(sym)
            continue
        if pd.Timestamp(df.index[-1]).date() != today:
            continue  # no bar for this session yet — never judge a stale close as live
        res = evaluate_pullback_entry(df, entry, cfg)
        if str(res.get("status")) != ST_ENTRY:
            continue
        payload = _entry_payload(entry, res, cfg, now)
        text = format_pullback_entry_alert(payload, cfg, tv_tpl, forming=True)
        delivered, chart_used, dupe = _deliver(
            cfg=cfg,
            session_ledger=session_ledger,
            notifier=notifier,
            charts_dir=charts_dir,
            df=df,
            payload=payload,
            text=text,
            charts_left=g["max_charts"] - charts_sent,
            now=now,
            dry_run=dry_run,
        )
        charts_sent += 1 if chart_used else 0
        if dupe:
            suppressed += 1
            continue
        if delivered or dry_run:
            alerts.append(payload)
            logger.info(
                "PULLBACK ENTRY (live) %s @ ₹%.2f — green reclaim above EMA9 ₹%.2f + VWAP ₹%.2f (failure %s)",
                sym,
                float(payload.get("entry_price") or 0.0),
                float(payload.get("entry_ema9") or 0.0),
                float(payload.get("entry_vwap") or 0.0),
                payload.get("fail_date"),
            )
        else:
            suppressed += 1

    return {
        "enabled": True,
        "watching": len(entries),
        "alerts": [a["symbol"] for a in alerts],
        "alert_payloads": alerts,
        "charts_sent": charts_sent,
        "suppressed_by_dedup": suppressed,
        "errors": errors,
    }
