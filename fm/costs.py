"""Real charges for delivery (buy-and-hold) trades on NSE, zero-brokerage broker."""
STT = 0.001            # both sides
TXN = 0.0000307        # NSE transaction charge, both sides
SEBI = 0.000001        # both sides
STAMP = 0.00015        # buy side only
GST = 0.18             # on transaction + SEBI charges
DP = 15.34             # flat, per company, per day you sell
SLIPPAGE = {"large": 0.001, "mid": 0.002, "small": 0.004}   # assumed, not a published fee


def charges(side: str, value: float) -> float:
    c = value * (STT + (TXN + SEBI) * (1 + GST))
    return c + (value * STAMP if side == "BUY" else DP)


def fill_price(side: str, price: float, cap: str) -> float:
    s = SLIPPAGE.get(cap, 0.004)
    return price * (1 + s if side == "BUY" else 1 - s)
