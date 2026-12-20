"""Aakash Reversal historical daily-candle backtest logic.

The input to this engine is unadjusted OHLC data with a datetime index. Weekly
setups are built from completed daily bars, and the signal week is never used
for an entry until the following trading session.
"""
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
    setup_body_range_pct: float
    setup_close_position_pct: float
    setup_close_vs_prev_high_pct: float
    setup_sweep_below_prev_low_pct: float
    prior_5w_low_descent_pct: float
    entry_breakout_pct: float
    initial_risk_pct: float
    hold_sessions: int = 0
    exit_time: str = ""
    exit_price: float = 0.0
    exit_reason: str = "OPEN"
    return_pct: float = 0.0


def weekly_setup_mask(weekly: pd.DataFrame, market_cap_cr: Optional[float]) -> pd.Series:
    """Evaluate every user-specified weekly setup rule on a weekly OHLC frame."""
    required = {"Open", "High", "Low", "Close"}
    if not required.issubset(weekly.columns):
        raise ValueError(f"weekly data must contain {sorted(required)}")
    out = pd.Series(False, index=weekly.index, dtype=bool)
    if market_cap_cr is None or market_cap_cr <= 1000:
        return out
    for i in range(9, len(weekly)):
        row, prev = weekly.iloc[i], weekly.iloc[i - 1]
        c, o, h, lo = (float(row[x]) for x in ("Close", "Open", "High", "Low"))
        prior_lows = [float(weekly.iloc[i-j]["Low"]) for j in range(1, 10)]
        span = h - lo
        if span <= 0:
            continue
        # close > open; close >= 99% of prior high; high & close >= prior high;
        # combined close/open strength; body/range >= 50%; sweep all 9 prior lows;
        # and prior-week lows rise monotonically from week -1 through week -5.
        out.iloc[i] = (
            c > o
            and c >= float(prev["High"]) * .99
            and h >= float(prev["High"])
            and c >= float(prev["High"])
            and c + float(prev["Close"]) > o + float(prev["Open"])
            and (c - o) / span >= .5
            and all(lo < x for x in prior_lows)
            and all(prior_lows[j] < prior_lows[j + 1] for j in range(4))
        )
    return out


def _normalize_daily(daily: pd.DataFrame) -> pd.DataFrame:
    needed = {"Open", "High", "Low", "Close"}
    if not needed.issubset(daily.columns):
        raise ValueError(f"daily data must contain {sorted(needed)}")
    d = daily.sort_index().copy()
    d.index = pd.to_datetime(d.index)
    if d.index.tz is not None:
        d.index = d.index.tz_convert("Asia/Kolkata").tz_localize(None)
    d.index = d.index.normalize()
    d = d[~d.index.duplicated(keep="last")]
    return d.dropna(subset=list(needed))


def backtest_entries(symbol: str, daily: pd.DataFrame,
                     market_cap_cr: Optional[float]) -> list[AakashReversalTrade]:
    """Run one-position-at-a-time entries and exits for one symbol.

    Entry: first daily close after a qualifying weekly candle is complete where
    close >= BOTH previous session close and high.
    Initial stop: weekly signal low less 0.2%; target: entry + 2 * initial risk.
    EMA15: exit at that day's close when close is below the causal EMA15 value.
    Intraday stop and target checks start the day after entry. When both are
    touched in one candle, stop wins. EMA is never used to backdate a stop to an
    earlier intraday low (which would introduce look-ahead).
    """
    if daily.empty or market_cap_cr is None or market_cap_cr <= 1000:
        return []
    d = _normalize_daily(daily)
    if d.empty:
        return []
    weekly = d.resample("W-FRI").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    ).dropna()
    eligible = weekly_setup_mask(weekly, market_cap_cr)
    ema15 = d["Close"].ewm(span=15, adjust=False, min_periods=15).mean()
    trades: list[AakashReversalTrade] = []
    available_from = d.index[0]

    for wi, flag in enumerate(eligible):
        if not flag:
            continue
        setup_date = pd.Timestamp(weekly.index[wi]).normalize()
        if setup_date < available_from:
            continue
        setup_bar = weekly.iloc[wi]
        setup_prev = weekly.iloc[wi - 1]
        setup_low = float(setup_bar["Low"])
        setup_high = float(setup_bar["High"])
        setup_open = float(setup_bar["Open"])
        setup_close = float(setup_bar["Close"])
        setup_span = setup_high - setup_low
        prior_week_lows = [float(weekly.iloc[wi-j]["Low"]) for j in range(1, 10)]
        entry_dates = d.index[d.index > max(setup_date, available_from)]
        entry_date = None
        prior = None
        for day in entry_dates:
            before = d.index[d.index < day]
            if not len(before):
                continue
            prev = d.loc[before[-1]]
            close = float(d.loc[day, "Close"])
            if close >= float(prev["Close"]) and close >= float(prev["High"]):
                entry_date, prior = day, prev
                break
        if entry_date is None:
            continue
        entry = float(d.loc[entry_date, "Close"])
        initial_stop = setup_low * (1.0 - 0.002)
        # An invalid risk geometry cannot produce a valid long trade.
        if initial_stop >= entry:
            continue
        risk = entry - initial_stop
        target = entry + 2.0 * risk
        trade = AakashReversalTrade(
            symbol=symbol,
            # TradingView/NSE weekly bars commonly label the week by its Sunday start;
            # W-FRI aggregation is labeled Friday, so export the matching Sunday.
            setup_week=(setup_date - pd.Timedelta(days=5)).date().isoformat(),
            entry_time=entry_date.date().isoformat(),
            previous_day_high=float(prior["High"]),
            entry_price=entry,
            market_cap_cr=float(market_cap_cr),
            setup_swing_low=setup_low,
            initial_stop=initial_stop,
            target_price=target,
            setup_body_range_pct=(setup_close - setup_open) / setup_span * 100,
            setup_close_position_pct=(setup_close - setup_low) / setup_span * 100,
            setup_close_vs_prev_high_pct=(setup_close / float(setup_prev["High"]) - 1) * 100,
            setup_sweep_below_prev_low_pct=(prior_week_lows[0] - setup_low) / prior_week_lows[0] * 100,
            prior_5w_low_descent_pct=(prior_week_lows[4] - prior_week_lows[0]) / prior_week_lows[4] * 100,
            entry_breakout_pct=(entry / float(prior["High"]) - 1) * 100,
            initial_risk_pct=(entry - initial_stop) / entry * 100,
        )

        for exit_day in d.index[d.index > entry_date]:
            bar = d.loc[exit_day]
            low, high = float(bar["Low"]), float(bar["High"])
            # With only daily OHLC, ordering of stop and target is unknowable;
            # choose the adverse (stop-first) path when both levels are crossed.
            if low <= initial_stop:
                trade.exit_time = exit_day.date().isoformat()
                trade.exit_price = initial_stop
                trade.exit_reason = "INITIAL_STOP"
                break
            if high >= target:
                trade.exit_time = exit_day.date().isoformat()
                trade.exit_price = target
                trade.exit_reason = "TARGET_2R"
                break
            ema = ema15.loc[exit_day]
            if pd.notna(ema) and float(bar["Close"]) < float(ema):
                trade.exit_time = exit_day.date().isoformat()
                trade.exit_price = float(bar["Close"])
                trade.exit_reason = "EMA15_CLOSE"
                break
        if not trade.exit_time:
            last = d.index[-1]
            trade.exit_time = last.date().isoformat()
            trade.exit_price = float(d.loc[last, "Close"])
            trade.exit_reason = "END_OF_DATA"
        trade.return_pct = (trade.exit_price / entry - 1.0) * 100.0
        trade.hold_sessions = int(((d.index > entry_date) & (d.index <= pd.Timestamp(trade.exit_time))).sum())
        trades.append(trade)
        # No overlapping positions per symbol. Resume searching only after exit.
        available_from = pd.Timestamp(trade.exit_time)
    return trades


def trades_to_frame(trades: list[AakashReversalTrade]) -> pd.DataFrame:
    return pd.DataFrame([asdict(t) for t in trades])
