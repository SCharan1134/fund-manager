"""Charges for one intraday round trip."""


def charges(buy_value, sell_value, cfg):
    c = cfg["costs"]
    both = buy_value + sell_value
    brokerage = sum(min(v * c["brokerage_rate"], c["brokerage_cap"]) for v in (buy_value, sell_value))
    exchange, sebi = both * c["exchange"], both * c["sebi"]
    return (brokerage + exchange + sebi + c["gst"] * (brokerage + exchange + sebi)
            + sell_value * c["stt_sell"] + buy_value * c["stamp_buy"])


def round_trip(side, qty, entry, exit_, cfg):
    """(gross, charges, net) in rupees, from prices that already include slippage."""
    buy, sell = (entry, exit_) if side > 0 else (exit_, entry)
    gross = (sell - buy) * qty
    fee = charges(buy * qty, sell * qty, cfg)
    return round(gross, 2), round(fee, 2), round(round(gross, 2) - round(fee, 2), 2)


def slipped(price, buying, cfg):
    s = cfg["costs"]["slippage"]
    return price * (1 + s) if buying else price * (1 - s)
