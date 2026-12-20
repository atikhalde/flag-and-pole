import pandas as pd
from src.pdf_report_aakash import summarize, build_factor_analysis, generate_aakash_pdf
from src.aakash_reversal_research import candidate_screens


def sample_trades():
    return pd.DataFrame([
        {"symbol":"A", "setup_week":"2024-01-07", "entry_time":"2024-01-08", "entry_price":100,
         "initial_stop":90, "target_price":120, "exit_time":"2024-01-10", "exit_price":120,
         "exit_reason":"TARGET_2R", "return_pct":20., "market_cap_cr":3000,
         "initial_risk_pct":10., "setup_body_range_pct":65., "setup_close_position_pct":90.,
         "setup_sweep_below_prev_low_pct":3., "prior_5w_low_descent_pct":8., "entry_breakout_pct":1.2},
        {"symbol":"B", "setup_week":"2024-01-14", "entry_time":"2024-01-15", "entry_price":100,
         "initial_stop":95, "target_price":110, "exit_time":"2024-01-17", "exit_price":95,
         "exit_reason":"INITIAL_STOP", "return_pct":-5., "market_cap_cr":25000,
         "initial_risk_pct":5., "setup_body_range_pct":55., "setup_close_position_pct":75.,
         "setup_sweep_below_prev_low_pct":1., "prior_5w_low_descent_pct":3., "entry_breakout_pct":4.2},
    ])


def test_report_stats_factor_segments_and_pdf(tmp_path):
    trades = sample_trades()
    stats = summarize(trades, .25)
    assert stats["trades"] == 2
    assert stats["avg_net"] == 7.25
    factors = build_factor_analysis(trades)
    assert {"factor", "segment", "n", "net_pf"}.issubset(factors.columns)
    assert "market_cap_band" in set(factors.factor)
    screens = candidate_screens(trades)
    assert "Baseline (all trades)" in set(screens.candidate)
    assert "Recent (2025 onward; already observed)" in set(screens["sample"])
    path = generate_aakash_pdf(trades, tmp_path / "report.pdf", {"date_from":"2024-01-01", "date_to":"2024-12-31"})
    assert path.exists() and path.stat().st_size > 1000
