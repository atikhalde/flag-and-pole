"""Rate-limited full-universe discovery using the current, incomplete daily bar."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from src.config_loader import load_config
from src.market_hours import IST, is_nse_market_open, now_ist
from src.run_eod_scan import run_eod_scan


def discovery_due(path: Path, now: datetime, interval_minutes: int = 30) -> bool:
    if not is_nse_market_open(now, buffer_after_close_min=0):
        return False
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        last = datetime.strptime(state["updated_at_ist"], "%Y-%m-%d %H:%M:%S IST").replace(tzinfo=IST)
        age = (now - last).total_seconds()
        return last.date() != now.date() or age < 0 or age >= interval_minutes * 60
    except (OSError, ValueError, KeyError, TypeError):
        return True


def main() -> None:
    cfg = load_config()
    path = Path(cfg["runtime"]["state_dir"]) / "intraday_candidates.json"
    interval = int(cfg.get("intraday_discovery", {}).get("interval_minutes", 30))
    if not discovery_due(path, now_ist(), interval):
        print("Intraday discovery not due or market closed.")
        return
    summary = run_eod_scan(cfg, intraday=True)
    print(json.dumps(summary, indent=2))
    if summary.get("aborted"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
