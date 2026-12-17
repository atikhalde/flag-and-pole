"""Market-cap quotes for the Stage-3B filters (price > ₹100, mcap > ₹1000 Cr).

Yahoo per-symbol quotes through yfinance (`Ticker.info["marketCap"]`, raw ₹
→ Crores via /1e7), memoised in `state/market_caps.json` with a TTL so the
EOD scanner, the intraday monitor, the backtest and the horizon study only
hit the network for symbols not yet cached (the workflows already commit
`state/`, so the cache survives across CI runs).

Fail-open contract (mirrors the repo's data-integrity gates):
  * a symbol we cannot quote is returned as ``None`` (UNVERIFIED) and
    PASSES the filter — an intermittent Yahoo miss must not silently kill
    signals;
  * callers get ``coverage_pct`` from ``filter_symbols_by_market_cap`` and
    must abort when it falls below ``fetcher.min_mcap_coverage_pct``
    (endpoint down → nothing verified → never ship an unfiltered report).
"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import yfinance as yf

logger = logging.getLogger(__name__)

CACHE_VERSION = 1
_CR_DIVISOR = 1e7  # Yahoo marketCap is raw ₹; 1 Cr = 1e7 ₹
_DEFAULT_TTL_DAYS = 7
_DEFAULT_COVERAGE_PCT = 50.0
_MAX_WORKERS = 6


def _cache_path(cfg: Optional[Dict[str, Any]]) -> Path:
    state_dir = str((cfg or {}).get("runtime", {}).get("state_dir", "state"))
    return Path(state_dir) / "market_caps.json"


def _ttl_days(cfg: Optional[Dict[str, Any]]) -> int:
    try:
        return int((cfg or {}).get("fetcher", {}).get("market_cap_cache_days", _DEFAULT_TTL_DAYS))
    except (TypeError, ValueError):
        return _DEFAULT_TTL_DAYS


def load_cache(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and int(data.get("version", 0)) == CACHE_VERSION:
            entries = data.get("entries")
            if isinstance(entries, dict):
                return {"version": CACHE_VERSION, "entries": entries}
    except (OSError, ValueError, TypeError):
        pass
    return {"version": CACHE_VERSION, "entries": {}}


def save_cache(path: Path, cache: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
    except OSError as exc:  # cache is an optimisation — never fail a run over it
        logger.warning("Could not write market-cap cache %s: %s", path, exc)


def _fresh(entry: Any, ttl_days: int) -> bool:
    if not isinstance(entry, dict):
        return False
    try:
        fetched = datetime.strptime(str(entry.get("fetched_at", "")), "%Y-%m-%d").date()
    except ValueError:
        return False
    return datetime.utcnow().date() - fetched <= timedelta(days=ttl_days)


def _quote_cr(symbol: str) -> Optional[float]:
    """One Yahoo quote → market cap in ₹ Cr, or None when unavailable."""
    try:
        info = yf.Ticker(f"{symbol}.NS").info
        raw = info.get("marketCap") if isinstance(info, dict) else None
        if raw is None:
            return None
        mcap_cr = float(raw) / _CR_DIVISOR
        return mcap_cr if mcap_cr > 0 else None
    except Exception as exc:  # noqa: BLE001 — Yahoo raises a zoo of types
        logger.debug("market-cap quote failed for %s: %s", symbol, exc)
        return None


def fetch_market_cap_cr(
    symbol: str,
    cfg: Optional[Dict[str, Any]] = None,
    cache_path: Optional[Path] = None,
    force_refresh: bool = False,
) -> Optional[float]:
    """Market cap in ₹ Cr for one symbol (cache → Yahoo → None = unverified)."""
    sym = str(symbol).strip().upper()
    if not sym:
        return None
    path = Path(cache_path) if cache_path is not None else _cache_path(cfg)
    ttl = _ttl_days(cfg)
    cache = load_cache(path)
    entry = cache["entries"].get(sym)
    if not force_refresh and _fresh(entry, ttl):
        return float(entry["mcap_cr"])

    mcap_cr = _quote_cr(sym)
    if mcap_cr is not None:
        cache["entries"][sym] = {
            "mcap_cr": round(mcap_cr, 2),
            "fetched_at": datetime.utcnow().strftime("%Y-%m-%d"),
        }
        save_cache(path, cache)
    return mcap_cr


def fetch_market_caps_cr(
    symbols: Iterable[str],
    cfg: Optional[Dict[str, Any]] = None,
    cache_path: Optional[Path] = None,
) -> Tuple[Dict[str, float], int]:
    """Threaded fetch for many symbols → ({symbol: mcap_cr}, n_unverified).

    Only missing/stale cache entries hit the network.
    """
    syms: List[str] = sorted({str(s).strip().upper() for s in symbols if str(s).strip()})
    if not syms:
        return {}, 0
    path = Path(cache_path) if cache_path is not None else _cache_path(cfg)
    ttl = _ttl_days(cfg)
    cache = load_cache(path)

    out: Dict[str, float] = {}
    missing: List[str] = []
    for sym in syms:
        entry = cache["entries"].get(sym)
        if _fresh(entry, ttl):
            out[sym] = float(entry["mcap_cr"])
        else:
            missing.append(sym)

    if missing:
        with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as pool:
            futures = {pool.submit(_quote_cr, sym): sym for sym in missing}
            for fut in as_completed(futures):
                sym = futures[fut]
                try:
                    mcap_cr = fut.result()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("market-cap quote crashed for %s: %s", sym, exc)
                    mcap_cr = None
                if mcap_cr is not None:
                    out[sym] = mcap_cr
                    cache["entries"][sym] = {
                        "mcap_cr": round(mcap_cr, 2),
                        "fetched_at": datetime.utcnow().strftime("%Y-%m-%d"),
                    }
        save_cache(path, cache)

    unverified = len(syms) - len(out)
    if unverified:
        logger.warning("Market-cap unverified for %d/%d symbol(s) (fail-open)", unverified, len(syms))
    return out, unverified


def market_cap_ok(mcap_cr: Optional[float], min_cr: float) -> bool:
    """Strict '>' per the user rule (price/mcap must EXCEED the floor).

    min_cr <= 0 disables the filter; None (unverified) passes — fail-open.
    """
    if min_cr is None or float(min_cr) <= 0:
        return True
    if mcap_cr is None:
        return True
    return float(mcap_cr) > float(min_cr)


def filter_symbols_by_market_cap(
    symbols: Iterable[str],
    cfg: Optional[Dict[str, Any]] = None,
    cache_path: Optional[Path] = None,
    fetch_fn: Optional[Any] = None,
) -> Dict[str, Any]:
    """Split symbols into keep/drop/unverified by the mcap floor.

    Returns {keep, drop, unverified, requested, coverage_pct}. coverage_pct
    = share of requested symbols that received a real quote; callers must
    abort below fetcher.min_mcap_coverage_pct when requested > 0.
    """
    g = (cfg or {}).get("gap_pullback", {}) or {}
    min_cr = float(g.get("min_market_cap_cr", 0.0))
    syms: Set[str] = {str(s).strip().upper() for s in symbols if str(s).strip()}
    result: Dict[str, Any] = {
        "keep": set(),
        "drop": set(),
        "unverified": set(),
        "requested": len(syms),
        "coverage_pct": 100.0 if not syms else 0.0,
        "min_market_cap_cr": min_cr,
    }
    if not syms:
        return result
    if min_cr <= 0:
        result["keep"] = set(syms)
        result["coverage_pct"] = 100.0  # nothing needed verifying
        return result

    if fetch_fn is None:
        quotes, _unverified = fetch_market_caps_cr(syms, cfg=cfg, cache_path=cache_path)
    else:
        quotes = fetch_fn(syms) or {}

    for sym in syms:
        mcap_cr = quotes.get(sym)
        if mcap_cr is None:
            result["unverified"].add(sym)
            result["keep"].add(sym)  # fail-open
        elif float(mcap_cr) > min_cr:
            result["keep"].add(sym)
        else:
            result["drop"].add(sym)
    quoted = len(syms) - len(result["unverified"])
    result["coverage_pct"] = round(100.0 * quoted / len(syms), 1)
    return result


def coverage_floor_pct(cfg: Optional[Dict[str, Any]]) -> float:
    try:
        return float((cfg or {}).get("fetcher", {}).get("min_mcap_coverage_pct", _DEFAULT_COVERAGE_PCT))
    except (TypeError, ValueError):
        return _DEFAULT_COVERAGE_PCT
