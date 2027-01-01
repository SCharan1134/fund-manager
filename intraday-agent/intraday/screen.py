"""Everything known at 9:30: the shortlist and the technical numbers shown to the AI.

Each function first cuts the bars at 9:30, so later prices cannot reach a decision.
"""
from dataclasses import dataclass
from datetime import datetime, time

from .config import IST

OPENING = (time(9, 15), time(9, 20), time(9, 25))


@dataclass(frozen=True)
class Candidate:
    symbol: str
    rank: int
    side: int            # +1 buy, -1 short
    price: float         # at 9:30
    high: float          # 9:15-9:30 range
    low: float
    relative_volume: float
    technicals: dict

    @property
    def level(self):
        return self.high if self.side > 0 else self.low

    @property
    def stop(self):
        return self.low if self.side > 0 else self.high


def decision_time(day, cfg):
    return datetime.combine(day, cfg["session"]["decide"], IST)


def known_at_decision(bars, day, cfg):
    """Bars that had finished by 9:30 on `day`. A bar stamped 9:25 finishes at 9:30."""
    return bars[bars.index < decision_time(day, cfg)]


def _opening(day_bars):
    part = day_bars[[t in OPENING for t in day_bars.index.time]]
    return part if len(part) == len(OPENING) else None


def _rsi(closes, n=14):
    if len(closes) < n + 1:
        return "unknown"
    moves = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(m, 0) for m in moves[:n]) / n
    loss = sum(max(-m, 0) for m in moves[:n]) / n
    for m in moves[n:]:
        gain = (gain * (n - 1) + max(m, 0)) / n
        loss = (loss * (n - 1) + max(-m, 0)) / n
    if gain + loss == 0:
        return 50.0
    return round(100 * gain / (gain + loss), 1)


def _pct(new, old):
    return round(float(new / old - 1) * 100, 2)


def _analyse(symbol, bars, day, cfg):
    known = known_at_decision(bars, day, cfg)
    by_day = {d: g for d, g in known.groupby(known.index.date)}
    today = _opening(by_day.pop(day)) if day in by_day else None
    if today is None:
        return None
    n = cfg["screen"]["volume_days"]
    past = [(d, g, _opening(g)) for d, g in sorted(by_day.items())]
    full = [(g, o) for _, g, o in past if o is not None][-n:]
    if len(full) < n:
        return None

    # Yahoo blanks the 9:15 bar's volume to zero on past days but not on the current day.
    # Counting it only for today would inflate relative volume, so a bar counts only if it has
    # volume on the decision day and on all previous days being compared.
    slots = [i for i in range(len(OPENING))
             if today.Volume.iloc[i] > 0 and all(o.Volume.iloc[i] > 0 for _, o in full)]
    if not slots:
        return None
    normal = sum(o.Volume.iloc[slots].sum() for _, o in full) / n
    turnover = sum((o.Volume * o.Close).iloc[slots].sum() for _, o in full) / n
    rel = today.Volume.iloc[slots].sum() / normal

    price, first = today.Close.iloc[-1], today.Open.iloc[0]
    high, low = today.High.max(), today.Low.min()
    s = cfg["screen"]
    if (rel < s["min_relative_volume"] or price > s["max_price"]
            or turnover < s["min_normal_turnover"] or price == first or high <= low):
        return None

    closes = [float(g.Close.iloc[-1]) for _, g, _ in past]
    ranges = []
    for i, (_, g, o) in enumerate(past):
        if o is None:
            continue
        hi, lo = g.High.max(), g.Low.min()
        if i:
            hi, lo = max(hi, closes[i - 1]), min(lo, closes[i - 1])
        ranges.append(hi - lo)
    vol = today.Volume.iloc[slots]
    typical = ((today.High + today.Low + today.Close) / 3).iloc[slots]
    vwap = (typical * vol).sum() / vol.sum()
    technicals = {
        "price_at_0930": round(float(price), 2),
        "gap_pct": _pct(first, closes[-1]),
        "move_since_open_pct": _pct(price, first),
        "relative_volume": round(float(rel), 2),
        "opening_range_high": round(float(high), 2),
        "opening_range_low": round(float(low), 2),
        "opening_range_pct": round(float((high - low) / price * 100), 2),
        "daily_range_atr_pct": round(float(sum(ranges[-14:]) / len(ranges[-14:]) / closes[-1] * 100), 2),
        "rsi14_previous_close": _rsi(closes),
        "price_vs_vwap_pct": _pct(price, vwap),
        "return_5_sessions_pct": _pct(price, closes[-5]) if len(closes) >= 5 else "unknown",
        "return_20_sessions_pct": _pct(price, closes[-20]) if len(closes) >= 20 else "unknown",
    }
    return float(rel), 1 if price > first else -1, float(price), float(high), float(low), technicals


def shortlist(stocks, day, cfg):
    found = []
    for symbol, bars in stocks.items():
        a = _analyse(symbol, bars, day, cfg)
        if a:
            found.append((symbol, a))
    found.sort(key=lambda x: (-x[1][0], x[0]))
    return [Candidate(sym, i + 1, side, price, high, low, rel, tech)
            for i, (sym, (rel, side, price, high, low, tech))
            in enumerate(found[:cfg["screen"]["shortlist"]])]


def nifty_opening(bench, day, cfg):
    unknown = {"gap_pct": "unknown", "move_since_open_pct": "unknown"}
    if bench is None:
        return unknown
    known = known_at_decision(bench, day, cfg)
    today = known[known.index.date == day]
    before = known[known.index.date < day]
    if today.empty or today.index[0].time() != OPENING[0]:
        return unknown
    return {"gap_pct": _pct(today.Open.iloc[0], before.Close.iloc[-1]) if len(before) else "unknown",
            "move_since_open_pct": _pct(today.Close.iloc[-1], today.Open.iloc[0])}
