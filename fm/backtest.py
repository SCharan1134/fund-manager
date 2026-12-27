"""Runs the same rules over past prices. The AI is NOT included: a model already
knows what happened in past years, so an AI backtest would be cheating."""
import numpy as np
import pandas as pd
from . import costs, strategy


def run(P, index_close, cfg, start, end, capital, tax=False):
    C, O, V = P["Close"], P["Open"], P["Volume"]
    Cf = C.ffill(limit=10)
    days = C.index
    ix = index_close.reindex(days).ffill()
    sim = [i for i in range(len(days)) if pd.Timestamp(start) <= days[i] <= pd.Timestamp(end)]
    cash, pos, curve, trades = float(capital), {}, [], []
    fees = 0.0
    pend_sell, pend_buy = {}, []
    st_gain, carry, taxes = 0.0, 0.0, 0.0

    def sell(sym, px, i, why):
        nonlocal cash, fees, st_gain
        p = pos.pop(sym)
        f = costs.fill_price("SELL", px, p["cap"]); val = f * p["qty"]; ch = costs.charges("SELL", val)
        cash += val - ch; fees += ch
        pnl = val - ch - p["cost"]
        if (days[i] - p["date"]).days <= 365: st_gain += pnl
        trades.append(dict(symbol=sym, cap=p["cap"], bought=p["date"], sold=days[i], pnl=pnl, ret=pnl / p["cost"], why=why))

    for k, i in enumerate(sim):
        o = O.iloc[i]
        for sym, why in list(pend_sell.items()):
            if sym in pos and o.get(sym) > 0: sell(sym, o[sym], i, why); pend_sell.pop(sym)
        for sym, cap, budget in pend_buy:
            px = o.get(sym)
            if not px > 0: continue
            f = costs.fill_price("BUY", px, cap); q = int(min(budget, cash * .995) // f)
            if q < 1: continue
            val = q * f; ch = costs.charges("BUY", val)
            if val + ch > cash: continue
            cash -= val + ch; fees += ch
            pos[sym] = dict(qty=q, cost=val + ch, cap=cap, date=days[i], peak=px)
        pend_buy = []
        row = Cf.iloc[i]
        for sym in list(pos):                       # delisted / stopped trading
            if np.isnan(row[sym]):
                j = C[sym].iloc[:i].last_valid_index(); sell(sym, C.at[j, sym] * .8, i, "Stopped trading"); pend_sell.pop(sym, None)
        for sym, p in pos.items():
            px = row[sym]; p["peak"] = max(p["peak"], px)
            if cfg["trail_stop"] and px < p["peak"] * (1 - cfg["trail_stop"]): pend_sell[sym] = "Trailing stop"
        eq = cash + sum(p["qty"] * row[s] for s, p in pos.items())
        nxt = days[i + 1] if i + 1 < len(days) else None
        if nxt is not None and nxt.month == 4 and days[i].month == 3:   # Indian tax year end
            net = st_gain + carry
            t = max(0, net) * .20; carry = min(0, net); st_gain = 0; taxes += t
            if tax: cash -= t; eq -= t
        curve.append(eq)
        if nxt is None or nxt.month != days[i].month:                  # month-end review
            tab = strategy.rank_stocks(C.iloc[i - 259:i + 1], V.iloc[i - 259:i + 1], cfg)
            out = strategy.exits(pos, tab, cfg); pend_sell.update(out)
            if not cfg["market_filter"] or strategy.market_ok(ix.iloc[i - 220:i + 1]):
                slot = eq / sum(cfg["slots"].values())
                keep = {s: p["cap"] for s, p in pos.items() if s not in pend_sell}
                pend_buy = [(s, tab.at[s, "cap"], slot) for s in strategy.entries(keep, tab, slot, cfg, blocked=set(pend_sell))]
    s = pd.Series(curve, index=days[sim])
    return s, pd.DataFrame(trades), dict(fees=fees, taxes=taxes)


def stats(s):
    yrs = (s.index[-1] - s.index[0]).days / 365.25
    dd = s / s.cummax() - 1
    r = s.pct_change().dropna()
    return dict(cagr=(s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1, maxdd=dd.min(), vol=r.std() * 252 ** .5,
                end=s.iloc[-1], years=yrs)
