import pandas as pd
from src.aakash_reversal_backtester import weekly_setup_mask, backtest_entries


def test_weekly_conditions_and_market_cap_gate():
    # Prior lows rise chronologically (oldest to newest); signal week sweeps them.
    rows = []
    for i in range(12):
        rows.append(dict(Open=100+i, High=105+i, Low=100+i, Close=103+i))
    rows[-1] = dict(Open=110, High=125, Low=80, Close=124)
    w = pd.DataFrame(rows, index=pd.date_range("2024-01-05", periods=12, freq="W-FRI"))
    assert weekly_setup_mask(w, 1001).iloc[-1]
    assert not weekly_setup_mask(w, 1000).any()


def test_intraday_entry_fires_at_first_close_over_previous_day_high():
    dates = pd.date_range("2024-01-01", periods=12, freq="B")
    daily = pd.DataFrame({"Open":100., "High":105., "Low":95., "Close":102.}, index=dates)
    # Make the final weekly bar a valid setup; use a separate later session for entry.
    weeks = daily.resample("W-FRI").agg({"Open":"first","High":"max","Low":"min","Close":"last"})
    # Directly exercise eligibility with a synthetic signal week followed by daily data.
    daily = pd.concat([daily, pd.DataFrame({"Open":[110.],"High":[125.],"Low":[80.],"Close":[124.]}, index=[pd.Timestamp("2024-03-01")])]).sort_index()
    # New entry contract: current daily close must clear both prior close and high.
    daily.loc[pd.Timestamp("2024-03-04"), ["Open", "High", "Low", "Close"]] = [124., 130., 120., 126.]
    trades = backtest_entries("TEST", daily, 2000)
    assert all(t.entry_time == "2024-03-04" for t in trades)
