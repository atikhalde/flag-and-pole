import json
from datetime import date

import pytest

from src.alert_ledger import AlertLedger
from src.session_alert_ledger import SessionAlertLedger


def test_once_per_day_setup_and_type_shared_between_scanners(tmp_path):
    path = tmp_path / 'daily_alerts.json'
    d = date(2026, 11, 20)
    live = SessionAlertLedger(path)
    live.mark_sent(d, 'abc', '2026-11-03', 'PRE_BREAKOUT')
    eod = SessionAlertLedger(path)
    assert not eod.is_eligible(d, 'ABC', '2026-11-03', 'pre_breakout')
    assert eod.is_eligible(date(2026, 11, 21), 'ABC', '2026-11-03', 'PRE_BREAKOUT')
    assert eod.is_eligible(d, 'ABC', '2026-11-04', 'PRE_BREAKOUT')
    assert eod.is_eligible(d, 'ABC', '2026-11-03', 'BREAKOUT_TRIGGER')
    assert eod.is_eligible(d, 'OTHER', '2026-11-03', 'PRE_BREAKOUT')


def test_missing_setup_date_fails_safe(tmp_path):
    ledger = SessionAlertLedger(tmp_path / 'daily.json')
    d = date(2026, 11, 20)
    ledger.mark_sent(d, 'ABC', None, 'BREAKOUT')
    assert not ledger.is_eligible(d, 'ABC', '2026-11-02', 'BREAKOUT')
    ledger.mark_sent(d, 'XYZ', '2026-11-02', 'BREAKOUT')
    assert not ledger.is_eligible(d, 'XYZ', None, 'BREAKOUT')


def test_migration_and_union_merge(tmp_path):
    old = AlertLedger(tmp_path / 'intraday_sent_alerts.json')
    old.mark_sent('ABC', 'INTRADAY', 'PRE_BREAKOUT', 10, '2026-11-20 10:00 IST',
                  extra={'pole_start_date': '2026-11-03'})
    target = SessionAlertLedger(tmp_path / 'daily_alerts.json')
    assert not target.is_eligible(date(2026, 11, 20), 'ABC', '2026-11-03', 'PRE_BREAKOUT')
    other = SessionAlertLedger(tmp_path / 'other.json', migrate_legacy=False)
    other.mark_sent(date(2026, 11, 20), 'DEF', '2026-11-04', 'SPRING')
    target.merge_from(other.path)
    target.save()
    saved = SessionAlertLedger(target.path, migrate_legacy=False)
    assert not saved.is_eligible(date(2026, 11, 20), 'ABC', '2026-11-03', 'PRE_BREAKOUT')
    assert not saved.is_eligible(date(2026, 11, 20), 'DEF', '2026-11-04', 'SPRING')


def test_corrupt_history_fails_closed(tmp_path):
    path = tmp_path / 'daily.json'
    for value in ('{broken', json.dumps({'alerts': {}}), json.dumps({'alerts': [['x']]})):
        path.write_text(value)
        with pytest.raises(ValueError):
            SessionAlertLedger(path)


def test_intraday_then_eod_then_next_day_same_setup(tmp_path, monkeypatch):
    from datetime import datetime
    import pandas as pd
    import src.run_eod_scan as scanner
    from src.config_loader import load_config
    from src.market_hours import IST
    from test_detector import _make_nifty_df, _make_synthetic_flag_df

    frame = _make_synthetic_flag_df(base_days=6, pole_days=2)
    frame.index = pd.bdate_range(end='2026-11-20', periods=len(frame))
    frames = [frame]
    cfg = load_config()
    cfg['runtime']['state_dir'] = str(tmp_path)
    cfg['runtime']['charts_dir'] = str(tmp_path / 'charts')
    cfg['fetcher']['repair_nan_today_with_15m'] = False
    cfg['regime']['min_nifty_20d_return_pct'] = -99
    cfg['regime']['enable_breadth_guard'] = False
    cfg['telegram']['send_charts'] = False
    current = [datetime(2026, 11, 20, 10, tzinfo=IST)]
    monkeypatch.setattr(scanner, 'now_ist', lambda: current[0])
    monkeypatch.setattr(scanner, 'fetch_nifty_benchmark', lambda **kw: _make_nifty_df(frames[0].index, ret20_pct=2, ret63_pct=6))
    monkeypatch.setattr(scanner, 'fetch_nse_universe', lambda **kw: (['TEST'], {'TEST': 'TEST'}))
    monkeypatch.setattr(scanner, 'fetch_daily_batch', lambda **kw: {'TEST': frames[0]})
    sent = []
    monkeypatch.setattr(scanner.TelegramNotifier, 'send_message', lambda self, caption: sent.append(caption) or True)
    assert scanner.run_eod_scan(cfg, intraday=True)['newly_alerted'] == ['TEST']
    current[0] = datetime(2026, 11, 20, 16, tzinfo=IST)
    assert scanner.run_eod_scan(cfg)['newly_alerted'] == []
    assert len(sent) == 1
    # A later IST day is eligible even though the old 20-day ledger is present.
    current[0] = datetime(2026, 11, 23, 10, tzinfo=IST)
    next_frame = frame.copy()
    next_frame.index = pd.DatetimeIndex([*frame.index[:-1], pd.Timestamp('2026-11-23')])
    frames[0] = next_frame
    assert scanner.run_eod_scan(cfg, intraday=True)['newly_alerted'] == ['TEST']
    assert len(sent) == 2


def test_live_scanner_suppresses_repeat_but_allows_next_day(tmp_path, monkeypatch):
    from datetime import datetime
    import pandas as pd
    from types import SimpleNamespace
    import src.run_live_scan as scanner
    from src.config_loader import load_config
    from src.market_hours import IST

    cfg = load_config()
    cfg['runtime']['state_dir'] = str(tmp_path)
    cfg['runtime']['charts_dir'] = str(tmp_path / 'charts')
    cfg['telegram']['send_charts'] = False
    cfg['regime']['enable_breadth_guard'] = False
    (tmp_path / 'coiled_candidates.json').write_text(json.dumps({'candidates': [
        {'symbol': 'TEST', 'sl_mode': 'daily_close', 'above_150sma': True, 'pole_start_date': '2026-11-03'}
    ]}))
    now = [datetime(2026, 11, 20, 10, tzinfo=IST)]
    monkeypatch.setattr(scanner, 'now_ist', lambda: now[0])
    monkeypatch.setattr(scanner, 'fetch_nifty_benchmark', lambda **kw: None)
    monkeypatch.setattr(scanner, 'evaluate_nifty_regime', lambda *a, **kw: {'regime_ok': True})
    monkeypatch.setattr(scanner, 'load_custom_watchlist', lambda *a: [])
    monkeypatch.setattr(scanner, 'fetch_daily_batch', lambda **kw: {'TEST': pd.DataFrame({'Close': [1] * 5})})
    class Event:
        trigger_type = 'BREAKOUT_TRIGGER'
        live_price = 100
        projected_rvol_vs_base = 2
        @property
        def timestamp_ist(self):
            return now[0].strftime('%Y-%m-%d %H:%M IST')
        @property
        def session_date(self):
            return now[0].date().isoformat()
        def to_dict(self):
            return {'symbol': 'TEST', 'trigger_type': self.trigger_type, 'session_date': self.session_date,
                    'live_price': self.live_price}
    monkeypatch.setattr(scanner, 'evaluate_live_daily_triggers', lambda *a, **kw: [Event()])
    monkeypatch.setattr(scanner.TelegramNotifier, 'format_live_trigger_caption', lambda *a: 'TEST breakout')
    sent = []
    monkeypatch.setattr(scanner.TelegramNotifier, 'send_message', lambda self, caption: sent.append(caption) or True)
    assert scanner.run_live_scan(cfg)['triggers_fired'] == 1
    assert scanner.run_live_scan(cfg)['triggers_fired'] == 0
    now[0] = datetime(2026, 11, 23, 10, tzinfo=IST)
    assert scanner.run_live_scan(cfg)['triggers_fired'] == 1
    assert len(sent) == 2
