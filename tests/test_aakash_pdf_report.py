import pandas as pd
from src.pdf_report_aakash import summarize, generate_aakash_pdf


def test_pdf_report_is_created_and_nets_costs(tmp_path):
    trades = pd.DataFrame([{"symbol":"TEST", "setup_week":"2024-01-07", "entry_time":"2024-01-08",
        "entry_price":100, "initial_stop":90, "target_price":120, "exit_time":"2024-01-10",
        "exit_price":120, "exit_reason":"TARGET_2R", "return_pct":20.0}])
    stats = summarize(trades, .25)
    assert stats["trades"] == 1
    assert stats["avg_net"] == 19.75
    path = generate_aakash_pdf(trades, tmp_path / "report.pdf", {"date_from":"2024-01-01", "date_to":"2024-12-31"})
    assert path.exists() and path.stat().st_size > 1000
