import copy
import json
import socket
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from intraday import config, runner
from intraday.screen import Candidate
from intraday.storage import new_state

IST = config.IST
TIMES = [(datetime(2026, 1, 1, 9, 15) + timedelta(minutes=5 * i)).time() for i in range(75)]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*a, **k):
        raise AssertionError("a test tried to use the network")
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")


@pytest.fixture
def cfg():
    return copy.deepcopy(config.load_settings())


def weekdays(n, last=date(2026, 12, 31)):
    days, d = [], last
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    return days[::-1]


def frame(rows):
    """rows: (datetime, open, high, low, close, volume)"""
    return pd.DataFrame([r[1:] for r in rows], columns=["Open", "High", "Low", "Close", "Volume"],
                        index=pd.DatetimeIndex([r[0] for r in rows])).astype(float)


def day_bars(specs, day=date(2026, 12, 31)):
    """Bars from {"09:30": (o, h, l, c)}; other bars from 9:30 to 15:25 stay quiet at 100."""
    rows = []
    for t in TIMES[3:]:
        o, h, l, c = specs.get(t.strftime("%H:%M"), (100, 100.5, 99.5, 100))
        rows.append((datetime.combine(day, t, IST), o, h, l, c, 1000))
    return frame(rows)


def cand(symbol="AAA", side=1, high=101.0, low=99.0, rank=1):
    return Candidate(symbol, rank, side, 100.0, high, low, 2.0, {})


def history_bars(days, base=100.0, volume=300000, surge=3.0, side=1, after=None):
    """Quiet past days, then busy openings on the last five days. `after` changes later bars."""
    rows = []
    for n, d in enumerate(days):
        busy = n >= len(days) - 5
        for i, t in enumerate(TIMES):
            o = base + (side * 0.2 * i if i < 3 else side * 0.6)
            c = o + side * 0.2 if i < 3 else o
            h, l = max(o, c) + 0.3, min(o, c) - 0.3
            v = volume * (surge if busy and i < 3 else 1)
            if after and i >= 3 and d == days[-1]:
                o, h, l, c = after(i)
            rows.append((datetime.combine(d, t, IST), o, h, l, c, v))
    return frame(rows)


def answer(decisions):
    """Gemini-style text from {symbol: (decision, probability)}."""
    return json.dumps({"reviews": [{"symbol": s, "decision": d, "probability": p, "reason": "Because.",
                                    "source": ""} for s, (d, p) in decisions.items()]})


def rss(*items):
    body = "".join(f"<item><title>{t}</title><link>https://news.example/{i}</link><pubDate>{p}</pubDate></item>"
                   for i, (t, p) in enumerate(items))
    return f"<rss><channel>{body}</channel></rss>".encode()


class World:
    """A whole fake market. Records what the AI was shown."""
    def __init__(self, cfg, days=22, **stocks):
        self.cfg, self.days, self.prompts = cfg, weekdays(days), []
        self.stocks = {s: history_bars(self.days, **kw) for s, kw in (stocks or {"AAA": {}}).items()}
        self.text = answer({s: ("approve", 0.6) for s in self.stocks})
        self.cost, self.error, self.feed, self.saved = 1.0, None, rss(), []
        self.state = new_state(cfg)
        self.now = datetime.combine(self.days[-1], time(17, 0), IST)

    def save(self, state):
        self.saved.append(json.loads(json.dumps(state, allow_nan=False)))

    def gemini(self, instructions, prompt, cfg):
        self.prompts.append(prompt)
        return {"text": self.text, "tokens_in": 10, "tokens_out": 5, "cost": self.cost, "error": self.error}

    def run(self):
        src = SimpleNamespace(bars=lambda names, cfg: (self.stocks, None), gemini=self.gemini,
                              info=lambda s: {"sector": "Energy", "trailingEps": 5.0},
                              rss=lambda q: self.feed)
        return runner.run(self.state, {s: f"{s} Company" for s in self.stocks}, "mandate", self.cfg,
                          self.save, src=src, now=self.now, say=lambda *_: None)


@pytest.fixture
def world(cfg):
    return lambda **kw: World(cfg, **kw)
