"""Loads settings.toml and defines the project's paths."""
import tomllib
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "intraday"
STATE_FILE = PKG / "state.json"
LOCK_FILE = PKG / "run.lock"
UNIVERSE_FILE = PKG / "universe.csv"
HISTORY_FILE = PKG / "history.json"
MANDATE_FILE = ROOT / "MANDATE.md"
DASHBOARD_FILE = ROOT / "docs" / "intraday.html"
IST = ZoneInfo("Asia/Kolkata")


def load_settings(path=PKG / "settings.toml"):
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    cfg["session"] = {k: time.fromisoformat(v) for k, v in cfg["session"].items()}
    return cfg
