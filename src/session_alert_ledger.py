"""Deduplicate each setup and alert type within an IST calendar day.

The Actions workflows serialize and commit this shared ledger between runs.
A missing setup date is treated as a wildcard, conservatively suppressing an
ambiguous repeat of the same symbol and trigger for that day.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from src.alert_ledger import AlertLedger, normalize_trigger


class SessionAlertLedger:
    def __init__(self, path: str | Path, migrate_legacy: bool = True) -> None:
        self.path = Path(path)
        self.alerts: set[tuple[str, str, str, str]] = set()
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding='utf-8'))
                rows = raw['alerts']
                if not isinstance(rows, list):
                    raise ValueError('alerts must be a list')
                for row in rows:
                    if not isinstance(row, list) or len(row) != 4 or not all(isinstance(v, str) and v for v in row):
                        raise ValueError('invalid alert entry')
                    self.alerts.add(tuple(row))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise ValueError(f'Invalid daily alert ledger {self.path}; refusing to send duplicates') from exc
        # Seed from existing ledgers so a rollout during a session does not
        # resend an alert already delivered before this ledger was introduced.
        if migrate_legacy:
            for filename in ('sent_alerts.json', 'intraday_sent_alerts.json', 'live_sent_alerts.json'):
                legacy = AlertLedger(self.path.parent / filename)
                for symbol, meta in legacy.alerted_symbols.items():
                    timestamp = AlertLedger._parse_timestamp(meta)
                    if timestamp and meta.get('alert_type'):
                        self.alerts.add(self._key(timestamp.date(), symbol, meta.get('pole_start_date'), meta['alert_type']))

    @staticmethod
    def _key(day: date, symbol: str, setup: str | None, trigger: str) -> tuple[str, str, str, str]:
        return (day.isoformat(), symbol.strip().upper(), str(setup or '').strip() or '*', normalize_trigger(trigger))

    def is_eligible(self, day: date, symbol: str, setup: str | None, trigger: str) -> bool:
        d, sym, pole, trig = self._key(day, symbol, setup, trigger)
        return not any(d == a and sym == b and trig == t and (pole == '*' or p == '*' or pole == p)
                       for a, b, p, t in self.alerts)

    def mark_sent(self, day: date, symbol: str, setup: str | None, trigger: str) -> None:
        self.alerts.add(self._key(day, symbol, setup, trigger))
        self.save()

    def merge_from(self, path: str | Path) -> None:
        self.alerts.update(SessionAlertLedger(path, migrate_legacy=False).alerts)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({'alerts': [list(row) for row in sorted(self.alerts)]}, indent=2), encoding='utf-8')


def main() -> None:
    parser = argparse.ArgumentParser(description='Merge daily alert histories')
    parser.add_argument('--merge-into', required=True)
    parser.add_argument('--from', dest='source', required=True)
    args = parser.parse_args()
    ledger = SessionAlertLedger(args.merge_into, migrate_legacy=False)
    ledger.merge_from(args.source)
    ledger.save()


if __name__ == '__main__':
    main()
