"""Safe UTF-8 file writing and the saved state."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


class StopRun(Exception):
    """A clear, expected reason to stop. The saved state is left as it was."""


def write_text_safely(path, text):
    """Write a temporary file next to the target, then replace the target in one step."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: a browser, editor or antivirus has it open
            if attempt == 5:
                raise
            time.sleep(0.3)


def new_state(cfg):
    start = cfg["funds"]["start_rupees"]
    fund = lambda: {"cash": start, "halted": None, "trades": [], "curve": []}
    return {
        "version": 1,
        "processed_days": [],
        "skipped_days": [],
        "funds": {"ai": fund(), "rules": fund()},
        "wallet": {"spent": 0.0, "peak_value": start, "calls": []},
        "days": [],
        "diary": [],
        "pending_ai": None,
    }


def load_state(path, cfg):
    path = Path(path)
    if not path.exists():
        return new_state(cfg)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["version"] != 1 or not isinstance(state["processed_days"], list):
            raise ValueError("unexpected contents")
        return state
    except (ValueError, KeyError, TypeError) as e:
        raise StopRun(f"{path.name} cannot be read ({type(e).__name__}). It was not changed; "
                      "restore it from a backup or git before running again.") from None


def save_state(path, state):
    write_text_safely(path, json.dumps(state, ensure_ascii=False, indent=1, allow_nan=False))


@contextmanager
def run_lock(path, stale_seconds=3600):
    """Stops two runs from working on the same day at the same time."""
    path = Path(path)
    if path.exists() and time.time() - path.stat().st_mtime > stale_seconds:
        path.unlink(missing_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise StopRun(f"Another run seems to be in progress. If not, delete {path} and try again.") from None
    os.close(fd)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)
