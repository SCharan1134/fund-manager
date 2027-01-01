"""Replays one day's bars in order, with the fixed trading rules.

Within a bar the order is: gaps past a stop at the open, then new entries, then stops touched
inside the bar. An entry decision uses only what was known when its bar began.
"""
from dataclasses import dataclass, field
from math import floor

from .costs import round_trip, slipped


@dataclass
class Position:
    c: object            # Candidate
    qty: float
    entry: float         # fill, slippage included
    entry_time: str
    last: float


@dataclass
class Account:
    cash: float
    day_start: float
    fund_start: float
    halted: str | None = None
    open: list = field(default_factory=list)
    trades: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)

    def value(self):
        """Cash plus open profit or loss at the last finished bar."""
        return self.cash + sum((p.last - p.entry) * p.qty * p.c.side for p in self.open)


def entry_price(c, bar):
    """Raw fill if this bar breaks the level, else None. Opening beyond it gives the worse price."""
    if c.side > 0:
        return max(c.level, bar.Open) if bar.High > c.level else None
    return min(c.level, bar.Open) if bar.Low < c.level else None


def _past_stop(c, price):
    return price <= c.stop if c.side > 0 else price >= c.stop


def size_for(c, entry, account, free_cash, value, cfg):
    """Whole shares allowed by the risk, one-third and no-borrowing limits."""
    lim = cfg["limits"]
    stop = slipped(c.stop, c.side < 0, cfg)
    qty = floor(min(value * lim["max_fund_share"], free_cash) / entry)
    while qty > 0:
        _, fee, net = round_trip(c.side, qty, entry, stop, cfg)
        if -net <= value * lim["risk_per_trade"] and qty * entry + fee <= free_cash:
            return qty
        qty -= 1
    return 0


def _close(account, p, raw, when, reason, cfg):
    fill = slipped(raw, p.c.side < 0, cfg)
    gross, fee, net = round_trip(p.c.side, p.qty, p.entry, fill, cfg)
    account.cash = round(account.cash + net, 4)
    account.open.remove(p)
    account.trades.append({
        "symbol": p.c.symbol, "side": "buy" if p.c.side > 0 else "short", "qty": p.qty,
        "entry_time": p.entry_time, "entry": round(p.entry, 4), "stop": round(p.c.stop, 4),
        "exit_time": when, "exit": round(fill, 4), "exit_reason": reason,
        "gross": gross, "charges": fee, "net": net})


def run_day(candidates, day_bars, account, cfg, fixed_rupees=None):
    """Trades `candidates` through the day. `fixed_rupees` ignores fund limits (comparison only)."""
    ses, lim = cfg["session"], cfg["limits"]
    bars = {c.symbol: {ts.time(): b for ts, b in zip(day_bars[c.symbol].index,
                                                     day_bars[c.symbol].itertuples(index=False))}
            for c in candidates}
    times = sorted({t for b in bars.values() for t in b if ses["decide"] <= t <= ses["close_all"]})
    waiting = sorted(candidates, key=lambda c: c.rank)
    floor_value = account.fund_start * (1 - lim["fund_loss_stop"])

    for t in times:
        if t >= ses["close_all"]:
            break
        when = t.strftime("%H:%M")
        now = {s: b[t] for s, b in bars.items() if t in b}

        for p in list(account.open):
            bar = now.get(p.c.symbol)
            if bar and _past_stop(p.c, bar.Open):
                reason = "stop" if bar.Open == p.c.stop else "gap past stop"
                _close(account, p, bar.Open, when, reason, cfg)

        if t < ses["last_entry"]:
            for c in list(waiting):
                bar = now.get(c.symbol)
                raw = entry_price(c, bar) if bar else None
                if raw is None:
                    continue
                waiting.remove(c)  # only the first breakout counts
                fill = slipped(raw, c.side > 0, cfg)
                if fixed_rupees:
                    qty = fixed_rupees / fill
                else:
                    value = account.value()
                    free = account.cash - sum(p.qty * p.entry for p in account.open)
                    if account.halted:
                        account.skipped[c.symbol] = "fund has stopped for good"
                        continue
                    if len(account.trades) + len(account.open) >= lim["max_trades_per_day"]:
                        account.skipped[c.symbol] = "daily trade limit reached"
                        continue
                    if value <= account.day_start * (1 - lim["day_loss_stop"]):
                        account.skipped[c.symbol] = "daily loss limit reached"
                        continue
                    qty = size_for(c, fill, account, free, value, cfg)
                    if qty < 1:
                        account.skipped[c.symbol] = "one share would break the size or risk limit"
                        continue
                account.open.append(Position(c, qty, fill, when, fill))

        for p in list(account.open):
            bar = now.get(p.c.symbol)
            if not bar:
                continue
            if _past_stop(p.c, bar.Low if p.c.side > 0 else bar.High):
                same = p.entry_time == when
                _close(account, p, p.c.stop, when, "stop in entry bar" if same else "stop", cfg)
            else:
                p.last = bar.Close

        if not fixed_rupees and not account.halted and account.value() <= floor_value:
            account.halted = "the fund fell 20%"

    for p in list(account.open):
        bar = bars[p.c.symbol].get(ses["close_all"])
        raw = bar.Open if bar else p.last  # no 3:10 bar: use the last price seen before it
        _close(account, p, raw, ses["close_all"].strftime("%H:%M"), "3:10 close", cfg)
    if not fixed_rupees and not account.halted and account.cash <= floor_value:
        account.halted = "the fund fell 20%"
    return account


def compare(c, day_bars, cfg):
    """What a fixed amount in this one stock would have made, or None if it never broke out."""
    a = run_day([c], day_bars, Account(0.0, 0.0, 0.0), cfg, cfg["funds"]["compare_rupees"])
    return a.trades[0] if a.trades else None
