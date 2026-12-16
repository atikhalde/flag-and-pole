"""Configuration loader for settings.yaml and environment variables."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "settings.yaml"


def load_config(config_path: str | Path | None = None) -> Dict[str, Any]:
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    with open(path, "r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)

    # Resolve relative paths against repository root
    cfg["_repo_root"] = str(REPO_ROOT)
    cfg["universe"]["fallback_csv_abs"] = str(REPO_ROOT / cfg["universe"]["fallback_csv_path"])
    cfg["universe"]["custom_watchlist_abs"] = str(REPO_ROOT / cfg["universe"]["custom_watchlist_path"])

    # Runtime secrets from environment.
    # Supports primary Bot #1 (unsuffixed env vars) plus optional broadcast
    # bots #2..#N using the _2, _3, ... suffixes (Bot #3 included).
    bot1_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    bot1_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    bot2_token = os.environ.get("TELEGRAM_BOT_TOKEN_2", "").strip()
    bot2_chat = os.environ.get("TELEGRAM_CHAT_ID_2", "").strip()
    bot3_token = os.environ.get("TELEGRAM_BOT_TOKEN_3", "").strip()
    bot3_chat = os.environ.get("TELEGRAM_CHAT_ID_3", "").strip()

    extra_targets: list[tuple[str, str]] = []
    primary = (bot1_token, bot1_chat)
    # Scan numbered bot slots so a gap (e.g. Bot #3 set without Bot #2) still works.
    max_extra_bots = int(os.environ.get("TELEGRAM_MAX_BOTS", "10") or 10)
    for slot in range(2, max_extra_bots + 1):
        slot_token = os.environ.get(f"TELEGRAM_BOT_TOKEN_{slot}", "").strip()
        slot_chat = os.environ.get(f"TELEGRAM_CHAT_ID_{slot}", "").strip()
        if not slot_chat:
            continue
        # If a bot token is omitted, cleanly fall back to the primary bot token
        # so the extra chat still receives alerts.
        eff_token = slot_token or bot1_token
        if not eff_token:
            continue
        target = (eff_token, slot_chat)
        if target == primary or target in extra_targets:
            continue
        extra_targets.append(target)

    cfg["runtime"] = {
        "telegram_bot_token": bot1_token,
        "telegram_chat_id": bot1_chat,
        "telegram_bot_token_2": bot2_token,
        "telegram_chat_id_2": bot2_chat,
        "telegram_bot_token_3": bot3_token,
        "telegram_chat_id_3": bot3_chat,
        "telegram_extra_targets": extra_targets,
        "state_dir": str(REPO_ROOT / "state"),
        "charts_dir": str(REPO_ROOT / "output" / "charts"),
    }
    return cfg
