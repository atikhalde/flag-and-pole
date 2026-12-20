"""Aakash Reversal historical daily-candle backtest logic."""
from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Optional
import pandas as pd


@dataclass
class AakashReversalTrade:
    symbol: str
    setup_week: str
    entry_time: str
    previous_day_high: float
    entry_price: float
    market_cap_cr: float
    setup_swing_low: float
    initial_stop: float
    target_price: float
    exit_time: str = ""
    exit_price: float = 0.0
    exit_reason: str = "OPEN"
    return_pct: float = 0.0


def weekly_setup_mask(weekly: pd.DataFrame, market_cap_cr: Optional[float]) -> pd.Series:
    required = {"Open", "High", "Low", "Close"}
    if not required.issubset(weekly.columns):
        raise ValueError(f"weekly data must contain {sorted(required)}")
    out = pd.Series(False, index=weekly.index, dtype=bool)
    if market_cap_cr is None or market_cap_cr <= 1000:
        return out
    for i in range(10, len(weekly)):
        row, prev = weekly.iloc[i], weekly.iloc[i - 1]
        c, o, h, lo = (float(row[x]) for x in ("Close", "Open", "High", "Low"))
        lows = [float(weekly.iloc[i-j]["Low"]) for j in range(1, 10)]
        span = h - lo
        if span <= 0:
            continue
        out.iloc[i] = (
            c > o and c >= float(prev["High"]) * .99 and h >= float(prev["High"])
            and c >= float(prev["High"])
            and c + float(prev["Close"]) > o + float(prev["Open"])
            and (c-o)/span >= .5 and all(lo < x for x in lows)
            and all(lows[j] < lows[j+1] for j in range(4))
        )
    return out


def backtest_entries(symbol: str, daily: pd.DataFrame,
                     market_cap_cr: Optional[float]) -> list[AakashReversalTrade]:
    """Simulate daily-close entries, 0.2% weekly-swing-low stop, 2R target and EMA15 trail.

    New entries require Close >= both prior session Close and High, after the
    qualifying weekly candle is complete. Stop/target checks begin the following
    session. If both are touched in one daily bar, the stop is conservatively
    assumed first. EMA15 is a ratcheting stop: it may tighten, never loosen.
    """
    if daily.empty or market_cap_cr is None or market_cap_cr <= 1000:
        return []
    d = daily.sort_index().copy()
    d.index = pd.to_datetime(d.index)
    if d.index.tz is not None:
        d.index = d.index.tz_convert("Asia/Kolkata").tz_localize(None)
    d.index = d.index.normalize()
    d = d[~d.index.duplicated(keep="last")]
    weekly = d.resample("W-FRI").agg({"Open":"first", "High":"max", "Low":"min", "Close":"last"}).dropna()
    eligible = weekly_setup_mask(weekly, market_cap_cr)
    ema15 = d["Close"].ewm(span=15, adjust=False, min_periods=15).mean()
    trades = []
    for wi, flag in enumerate(eligible):
        if not flag:
            continue
        setup_date = pd.Timestamp(weekly.index[wi]).normalize()
        setup_low = float(weekly.iloc[wi]["Low"])
        candidates = d.index[d.index > setup_date]
        for day in candidates:
            prior_dates = d.index[d.index < day]
            if not len(prior_dates):
                continue
            prior = d.loc[prior_dates[-1]]
            entry = float(d.loc[day, "Close"])
            if entry < float(prior["Close"]) or entry < float(prior["High"]):
                continue
            stop = setup_low * (1 - .002)
            if stop >= entry:
                break
            risk = entry - stop
            trade = AakashReversalTrade(symbol, setup_date.date().isoformat(), day.date().isoformat(),
                float(prior["High"]), entry, float(market_cap_cr), setup_low, stop, entry + 2*risk)
            active_stop = stop
            for exit_day in d.index[d.index > day]:
                candle = d.loc[exit_day]
                # Stop first is the conservative tie-break when both levels hit.
                if float(candle["Low"]) <= active_stop:
                    trade.exit_time, trade.exit_price, trade.exit_reason = exit_day.date().isoformat(), active_stop, "STOP/EMA15"
                    break
                if float(candle["High"]) >= trade.target_price:
                    trade.exit_time, trade.exit_price, trade.exit_reason = exit_day.date().isoformat(), trade.target_price, "TARGET_2R"
                    break
                ema = ema15.loc[exit_day]
                if pd.notna(ema):
                    active_stop = max(active_stop, float(ema))
            if not trade.exit_time:
                last = d.index[-1]
                trade.exit_time, trade.exit_price, trade.exit_reason = last.date().isoformat(), float(d.loc[last, "Close"]), "END_OF_DATA"
            trade.return_pct = (trade.exit_price / entry - 1) * 100
            trades.append(trade)
            # Single-position, non-overlapping simulation per symbol.
            break
    return trades


def trades_to_frame(trades: list[AakashReversalTrade]) -> pd.DataFrame:
    return pd.DataFrame([asdict(t) for t in trades])
