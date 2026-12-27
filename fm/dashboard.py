"""Writes docs/index.html: one self-contained page, no server needed."""
import json
from pathlib import Path
from . import engine, scan

ROOT = Path(__file__).resolve().parent.parent
WATCH_ROWS = 15


def news(st, cfg):
    day = st["last_day"]; good = {}
    for r in scan.watchlist(st) if day else []: good.setdefault((r["symbol"], r["kind"]), r)          # latest of each kind per stock
    slim = lambda r: {k: r.get(k) for k in ("symbol", "kind", "checked", "reason", "source", "filed", "day", "until")}
    stop = sorted(scan.blocked(st, cfg, day).values(), key=lambda r: r["day"], reverse=True) if day else []
    return dict(blocked=[slim(r) for r in stop], watch=[slim(r) for r in good.values()][:WATCH_ROWS], more=max(0, len(good) - WATCH_ROWS), last=(st.get("scan") or {}).get("last"))


def write(st, cfg):
    h = ROOT / "state" / "history.json"
    d = dict(news=news(st, cfg), started=st["started"], last_day=st["last_day"], capital=st["capital"], target=cfg["fund"]["target_annual"], curve=st["curve"], books=st["books"],
             predictions=st["predictions"], reviews=st["reviews"][-30:], log=st["log"][-12:][::-1], horizon=cfg["predictions"]["horizon_days"],
             wallet=dict(st["wallet"], credit=round(engine.credit(st, cfg), 2), seed=cfg["ai"]["seed_credit"]), history=json.loads(h.read_text()) if h.exists() else None)
    js = json.dumps(d, ensure_ascii=False).replace("<", "\\u003c")
    html = (ROOT / "fm" / "template.html").read_text(encoding="utf-8").replace("/*DATA*/null", js)
    (ROOT / "docs").mkdir(exist_ok=True); (ROOT / "docs" / "index.html").write_text(html, encoding="utf-8")
