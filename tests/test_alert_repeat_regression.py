import json
import subprocess
import sys
from datetime import datetime

import pandas as pd
import pytest

from src.alert_ledger import AlertLedger
from src.config_loader import load_config
from src.market_hours import IST
from test_detector import _make_nifty_df, _make_synthetic_flag_df


def test_merge_persists_new_cooldown_to_file(tmp_path):
    remote = tmp_path / 'remote.json'
    incoming = tmp_path / 'incoming.json'
    AlertLedger(remote).mark_sent('ABC', 'LIVE', 'BREAKOUT', 100, '2026-01-01 10:00 IST')
    local = AlertLedger(incoming)
    local.mark_sent('ABC', 'LIVE', 'BREAKOUT', 110, '2026-02-01 10:00 IST')
    subprocess.run([sys.executable, '-m', 'src.alert_ledger', '--merge-into', str(remote), '--from', str(incoming)], check=True)
    saved = AlertLedger(remote)
    assert not saved.is_eligible('ABC', 'BREAKOUT', datetime(2026, 2, 2, tzinfo=IST))
    assert saved.alerted_symbols['ABC']['timestamp_ist'] == '2026-02-01 10:00 IST'
    assert saved.is_eligible('ABC', 'BREAKOUT', datetime(2026, 2, 22, tzinfo=IST))


def test_per_trigger_remembers_all_triggers_and_merges(tmp_path):
    a = AlertLedger(tmp_path / 'a', strict_never_repeat_symbol=False)
    b = AlertLedger(tmp_path / 'b', strict_never_repeat_symbol=False)
    a.mark_sent('ABC', 'LIVE', 'BREAKOUT', 100, '2026-01-01 10:00 IST')
    a.mark_sent('ABC', 'LIVE', 'SPRING', 100, '2026-01-02 10:00 IST')
    b.mark_sent('ABC', 'LIVE', 'COIL', 100, '2026-01-03 10:00 IST')
    a.merge_from(b.path)
    a.save()
    reloaded = AlertLedger(a.path, strict_never_repeat_symbol=False)
    for trigger in ('BREAKOUT', 'SPRING', 'COIL'):
        assert not reloaded.is_eligible('abc', trigger)
    assert reloaded.is_eligible('abc', 'GAP')


def test_corrupt_ledger_fails_closed(tmp_path):
    path = tmp_path / 'bad.json'
    for raw in ('{broken', '{}', '{"alerted_symbols": []}'):
        path.write_text(raw)
        with pytest.raises(ValueError, match='refusing'):
            AlertLedger(path)


def test_eod_failed_chart_is_retried_then_not_repeated(tmp_path, monkeypatch):
    import src.run_eod_scan as eod
    df = _make_synthetic_flag_df(base_days=6, pole_days=2)
    df.index = pd.bdate_range(end='2026-11-20', periods=len(df))
    cfg = load_config()
    cfg['runtime']['state_dir'] = str(tmp_path)
    cfg['runtime']['charts_dir'] = str(tmp_path / 'charts')
    cfg['fetcher']['repair_nan_today_with_15m'] = False
    cfg['regime']['min_nifty_20d_return_pct'] = -99
    cfg['regime']['enable_breadth_guard'] = False
    cfg['telegram']['send_charts'] = True
    monkeypatch.setattr(eod, 'now_ist', lambda: datetime(2026, 11, 20, 16, 0, tzinfo=IST))
    monkeypatch.setattr(eod, 'fetch_nifty_benchmark', lambda **kw: _make_nifty_df(df.index, ret20_pct=2, ret63_pct=6))
    monkeypatch.setattr(eod, 'fetch_nse_universe', lambda **kw: (['TEST'], {'TEST': 'TEST'}))
    monkeypatch.setattr(eod, 'fetch_daily_batch', lambda **kw: {'TEST': df})
    monkeypatch.setattr(eod, 'generate_pattern_chart', lambda **kw: None)
    sent = []
    monkeypatch.setattr(eod.TelegramNotifier, 'send_message', lambda self, caption: sent.append(caption) or True)
    monkeypatch.setattr(eod.TelegramNotifier, 'send_photo', lambda *args: False)
    assert eod.run_eod_scan(cfg)['newly_alerted'] == []
    monkeypatch.setattr(eod.TelegramNotifier, 'send_photo', lambda *args: sent.append('photo') or True)
    assert eod.run_eod_scan(cfg)['newly_alerted'] == ['TEST']
    assert eod.run_eod_scan(cfg)['newly_alerted'] == []
    assert sent == ['photo']
    assert json.loads((tmp_path / 'sent_alerts.json').read_text())['alerted_symbols']['TEST']['alert_count'] == 1
