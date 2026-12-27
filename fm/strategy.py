"""The rule-based part. The AI can only veto what this file proposes.

Score = 12-month and 6-month price strength (skipping the latest month), divided by
volatility. The same idea NSE uses for its momentum indices.
Cap groups are by rank of traded value, because that can be worked out for any past date.
They are close to, but not the same as, the official large/mid/small-cap lists.
"""
import numpy as np
import pandas as pd

NEED = 260  # trading days of history needed


def rank_stocks(close: pd.DataFrame, volume: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """close/volume: rows = days (oldest first), columns = symbols, last row = today."""
    c = close.iloc[-NEED:]
    v = volume.iloc[-63:]
    ok = c.iloc[-1].notna() & (c.notna().sum() >= 250)
    c = c.loc[:, ok].ffill()
    v = v.loc[:, ok]
    turnover = (c.iloc[-63:] * v).median()
    liq = turnover.rank(ascending=False)
    size = cfg["universe_size"]
    keep = liq[liq <= size].index
    c, liq, turnover = c[keep], liq[keep], turnover[keep]
    last, m1, m6, m12 = c.iloc[-1], c.iloc[-22], c.iloc[-127], c.iloc[-253]
    vol = np.log(c.iloc[-253:]).diff().std() * np.sqrt(252)
    z = lambda s: ((s - s.mean()) / s.std()).clip(-3, 3)
    score = (z((m1 / m12 - 1) / vol) + z((m1 / m6 - 1) / vol)) / 2
    cap = pd.cut(liq, [0, 100, 250, size], labels=["large", "mid", "small"]).astype(str)
    out = pd.DataFrame({
        "price": last, "score": score, "cap": cap, "ret_12m": last / m12 - 1,
        "ret_6m": last / m6 - 1, "ret_1m": last / m1 - 1, "vol": vol,
        "dma200": c.iloc[-200:].mean(), "turnover_cr": turnover / 1e7,
    })
    out["above_dma"] = out.price > out.dma200
    out["pct"] = out.score.rank(pct=True)
    return out.sort_values("score", ascending=False)


def market_ok(index_close: pd.Series) -> bool:
    """True when the Nifty 500 is above its own 200-day average."""
    s = index_close.dropna()
    return bool(s.iloc[-1] > s.iloc[-200:].mean())


def exits(held: dict, table: pd.DataFrame, cfg: dict, no_price=()) -> dict:
    """Monthly review: which holdings to sell, and why. A stock in `no_price` has no price today: that is missing data, not a reason to sell."""
    out = {}
    for sym in held:
        if sym in no_price: continue
        if sym not in table.index:
            out[sym] = "No longer liquid enough to hold"
        elif not table.at[sym, "above_dma"]:
            out[sym] = "Fell below its 200-day average price"
        elif table.at[sym, "pct"] < cfg["keep_percentile"]:
            out[sym] = "Price strength dropped out of the top group"
    return out


def entries(held_caps: dict, table: pd.DataFrame, slot_value: float, cfg: dict, blocked=()) -> list:
    """Best new names, filling the large/mid/small slots that are empty."""
    picks = []
    good = table[table.above_dma & (table.price <= slot_value) & (table.pct >= cfg["buy_percentile"])]
    for cap, slots in cfg["slots"].items():
        free = slots - sum(1 for c in held_caps.values() if c == cap)
        pool = [s for s in good.index[good.cap == cap] if s not in held_caps and s not in blocked]
        picks += pool[:max(0, free)]
    return picks
