import pandas as pd
from src.aakash_reversal_backtester import weekly_setup_mask, backtest_entries


def qualifying_weekly_frame():
    rows = []
    # Prior weekly lows satisfy low[-1] < low[-2] < ... < low[-5].
    for i in range(10):
        low = 95 if i == 9 else 120 - i
        rows.append(dict(Open=110, High=118, Low=low, Close=117))
    rows[-1] = dict(Open=110, High=125, Low=95, Close=125)
    return pd.DataFrame(rows, index=pd.date_range("2024-01-05", periods=10, freq="W-FRI"))


def test_weekly_rules_and_strict_market_cap_threshold():
    weekly = qualifying_weekly_frame()
    assert weekly_setup_mask(weekly, 1001).iloc[-1]
    assert not weekly_setup_mask(weekly, 1000).any()
    broken = weekly.copy()
    broken.iloc[-1, broken.columns.get_loc("Low")] = 114
    assert not weekly_setup_mask(broken, 1001).iloc[-1]


def test_daily_entry_and_exit_levels_are_reported():
    idx = pd.bdate_range("2024-01-01", periods=55)
    daily = pd.DataFrame({"Open":110., "High":118., "Low":100., "Close":115.}, index=idx)
    # Force prior weekly lows to rise as we move back from the setup week.
    for week_no in range(10):
        week_dates = idx[(idx.isocalendar().week == idx[week_no*5].isocalendar().week)]
        daily.loc[week_dates, "Low"] = 110 - week_no
    # Signal week's aggregated candle: strong green with a deep low sweep.
    setup = idx[45:50]
    daily.loc[setup, ["Open", "High", "Low", "Close"]] = [110., 125., 95., 125.]
    # Entry after weekly close: close above prior day's high and close.
    daily.loc[idx[50], ["Open", "High", "Low", "Close"]] = [124., 130., 120., 126.]
    # Trigger the 2R target the following day.
    daily.loc[idx[51], ["Open", "High", "Low", "Close"]] = [127., 190., 126., 180.]
    trades = backtest_entries("TEST", daily, 2000)
    assert trades
    trade = trades[0]
    assert trade.entry_time == idx[50].date().isoformat()
    assert trade.exit_reason == "TARGET_2R"
    assert trade.initial_stop < trade.setup_swing_low
    assert trade.target_price == trade.entry_price + 2 * (trade.entry_price - trade.initial_stop)
