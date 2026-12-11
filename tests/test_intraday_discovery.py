import json
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from src.alert_ledger import ledger_from_config
from src.config_loader import load_config
from src.market_hours import IST
from src.run_intraday_discovery import discovery_due
from src.live_triggers import evaluate_live_daily_triggers
from test_detector import _make_nifty_df, _make_synthetic_flag_df


def dt(hour, minute=0):
    return datetime(2026, 11, 20, hour, minute, tzinfo=IST)


def test_discovery_schedule_and_session_guard(tmp_path):
    path = tmp_path / 'intraday_candidates.json'
    assert not discovery_due(path, dt(8))
    assert not discovery_due(path, dt(15, 31))
    assert discovery_due(path, dt(10))
    path.write_text(json.dumps({'updated_at_ist': '2026-11-20 10:00:00 IST'}))
    assert not discovery_due(path, dt(10, 29))
    assert discovery_due(path, dt(10, 30))
    assert discovery_due(path, dt(10) + timedelta(days=3))


def test_stage_ledgers_do_not_suppress_each_other(tmp_path):
    cfg = load_config()
    eod = ledger_from_config(cfg, tmp_path)
    eod.mark_sent('XYZ', 'EOD', 'PRE_BREAKOUT', 100, '2026-11-20 10:00 IST')
    discovery = ledger_from_config(cfg, tmp_path, 'intraday_sent_alerts.json')
    live = ledger_from_config(cfg, tmp_path, 'live_sent_alerts.json')
    assert not eod.is_eligible('XYZ', now=dt(11))
    assert discovery.is_eligible('XYZ', now=dt(11))
    assert live.is_eligible('XYZ', now=dt(11))
    discovery.mark_sent('XYZ', 'INTRADAY', 'PRE_BREAKOUT', 100, '2026-11-20 11:00 IST')
    assert not discovery.is_eligible('XYZ', now=dt(12))
    assert live.is_eligible('XYZ', now=dt(12))


def test_live_trigger_rejects_previous_session():
    df = pd.DataFrame({'Open': [100, 101], 'High': [102, 103], 'Low': [99, 100],
                       'Close': [101, 102], 'Volume': [1000, 1000]},
                      index=pd.to_datetime(['2026-11-18', '2026-11-19']))
    assert evaluate_live_daily_triggers({}, df, load_config(), as_of_dt=dt(10)) == []


def test_intraday_scan_sends_forming_setup_without_overwriting_eod(tmp_path, monkeypatch):
    import src.run_eod_scan as eod
    df = _make_synthetic_flag_df(base_days=6, pole_days=2)
    df.index = pd.bdate_range(end='2026-11-20', periods=len(df))
    nifty = _make_nifty_df(df.index, ret20_pct=2.0, ret63_pct=6.0)
    cfg = load_config()
    cfg['runtime']['state_dir'] = str(tmp_path)
    cfg['runtime']['charts_dir'] = str(tmp_path / 'charts')
    cfg['fetcher']['repair_nan_today_with_15m'] = False
    cfg['regime']['min_nifty_20d_return_pct'] = -99
    cfg['regime']['enable_breadth_guard'] = False
    cfg['telegram']['send_charts'] = False
    original = '{"existing": true}'
    (tmp_path / 'coiled_candidates.json').write_text(original)
    monkeypatch.setattr(eod, 'now_ist', lambda: dt(10))
    monkeypatch.setattr(eod, 'fetch_nifty_benchmark', lambda **kw: nifty)
    monkeypatch.setattr(eod, 'fetch_nse_universe', lambda **kw: (['TEST'], {'TEST': 'TEST'}))
    monkeypatch.setattr(eod, 'fetch_daily_batch', lambda **kw: {'TEST': df})
    sent = []
    monkeypatch.setattr(eod.TelegramNotifier, 'send_message', lambda self, caption: sent.append(caption) or True)
    result = eod.run_eod_scan(cfg, intraday=True)
    assert result['newly_alerted'] == ['TEST']
    assert len(sent) == 1 and 'forming daily candle' in sent[0]
    assert (tmp_path / 'coiled_candidates.json').read_text() == original
    assert json.loads((tmp_path / 'intraday_candidates.json').read_text())['candidates'][0]['symbol'] == 'TEST'
    assert json.loads((tmp_path / 'intraday_sent_alerts.json').read_text())['alerted_symbols']['TEST']['stage'] == 'INTRADAY'
    assert eod.run_eod_scan(cfg, intraday=True)['newly_alerted'] == []


def test_intraday_scan_after_close_does_not_fetch(monkeypatch):
    import src.run_eod_scan as eod
    monkeypatch.setattr(eod, 'now_ist', lambda: dt(16))
    monkeypatch.setattr(eod, 'fetch_nifty_benchmark', lambda **kw: (_ for _ in ()).throw(AssertionError('fetch after close')))
    assert eod.run_eod_scan(load_config(), force=True, intraday=True)['reason'] == 'market_closed'


def test_intraday_abandons_results_if_market_closes(tmp_path, monkeypatch):
    import src.run_eod_scan as eod
    df = _make_synthetic_flag_df(base_days=6, pole_days=2)
    df.index = pd.bdate_range(end='2026-11-20', periods=len(df))
    cfg = load_config()
    cfg['runtime']['state_dir'] = str(tmp_path)
    cfg['runtime']['charts_dir'] = str(tmp_path / 'charts')
    cfg['fetcher']['repair_nan_today_with_15m'] = False
    cfg['regime']['min_nifty_20d_return_pct'] = -99
    cfg['regime']['enable_breadth_guard'] = False
    clock = iter([dt(15, 29), dt(15, 31)])
    monkeypatch.setattr(eod, 'now_ist', lambda: next(clock))
    monkeypatch.setattr(eod, 'fetch_nifty_benchmark', lambda **kw: _make_nifty_df(df.index, ret20_pct=2, ret63_pct=6))
    monkeypatch.setattr(eod, 'fetch_nse_universe', lambda **kw: (['TEST'], {'TEST': 'TEST'}))
    monkeypatch.setattr(eod, 'fetch_daily_batch', lambda **kw: {'TEST': df})
    monkeypatch.setattr(eod.TelegramNotifier, 'send_message', lambda *args: (_ for _ in ()).throw(AssertionError('sent after close')))
    assert eod.run_eod_scan(cfg, intraday=True)['reason'] == 'market_closed_during_scan'
    assert not (tmp_path / 'intraday_candidates.json').exists()
