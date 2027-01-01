"""Yahoo prices and company numbers, and the NSE stock list."""
import csv
import io
import logging
import math
import re
import time as clock
from datetime import datetime, time

import pandas as pd
import requests

from .config import IST
from .storage import StopRun, write_text_safely

logging.getLogger("yfinance").setLevel(logging.CRITICAL)
COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
NSE_FO = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
NSE_NAMES = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"


# ---------- universe ----------

def parse_nse_lists(fo_text, names_text):
    """F&O stocks (not indices) with company names, from NSE's two official files."""
    names = {}
    for row in csv.reader(io.StringIO(names_text)):
        if len(row) > 2:
            names[row[0].strip()] = row[1].strip()
    stocks = []
    for row in csv.reader(io.StringIO(fo_text)):
        symbol = row[1].strip() if len(row) > 1 else ""
        if symbol in names and symbol != "SYMBOL" and symbol not in stocks:
            stocks.append(symbol)
    return [(s, re.sub(r"\s+(Limited|Ltd\.?)$", "", names[s], flags=re.I)) for s in sorted(stocks)]


def load_universe(path):
    """Returns {symbol: company name}. Builds the file from NSE's list if it is missing."""
    if not path.exists():
        texts = []
        for url in (NSE_FO, NSE_NAMES):
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            r.raise_for_status()
            texts.append(r.text)
        stocks = parse_nse_lists(*texts)
        if len(stocks) < 100:
            raise StopRun("NSE's stock list looks incomplete; universe.csv was not created.")
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(["symbol", "name"])
        w.writerows(stocks)
        write_text_safely(path, out.getvalue())
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["symbol"].strip(): (r.get("name") or r["symbol"]).strip()
                for r in csv.DictReader(f) if r.get("symbol", "").strip()}


# ---------- 5-minute bars ----------

def yahoo_download(tickers):
    import yfinance as yf
    return yf.download(tickers, period="1mo", interval="5m", auto_adjust=False,
                       group_by="ticker", progress=False, threads=8, timeout=20)


def clean_bars(frame):
    """One ticker's bars in India time, regular session only, without empty rows."""
    if frame.index.tz is None:
        raise StopRun("Yahoo sent prices without a time zone, so they cannot be trusted.")
    bars = frame[COLUMNS].dropna(subset=COLUMNS[:4]).copy()
    bars.index = bars.index.tz_convert(IST)
    bars = bars[~bars.index.duplicated(keep="last")].sort_index()
    times = bars.index.time
    bars = bars[(times >= time(9, 15)) & (times < time(15, 30))]
    bars["Volume"] = bars["Volume"].fillna(0)
    return bars[(bars[COLUMNS[:4]] > 0).all(axis=1)].astype(float)


def _split(raw, tickers):
    found = {}
    if raw is None or raw.empty:
        return found
    for t in tickers:
        if isinstance(raw.columns, pd.MultiIndex):
            if t not in raw.columns.get_level_values(0):
                continue
            part = raw[t]
        elif len(tickers) == 1:
            part = raw
        else:
            continue
        if not set(COLUMNS) <= set(part.columns):
            continue
        bars = clean_bars(part)
        if not bars.empty:
            found[t] = bars
    return found


def fetch_bars(symbols, cfg, download=yahoo_download, sleep=clock.sleep):
    """{symbol: bars} plus the benchmark. Only dropped tickers are asked for again."""
    d = cfg["data"]
    bench = d["benchmark"]
    wanted = [bench] + [f"{s}.NS" for s in symbols]
    got = {}
    for round_no, size in enumerate([d["first_batch"], *d["retry_batches"]]):
        missing = [t for t in wanted if t not in got]
        if not missing:
            break
        if round_no:
            sleep(d["retry_pause_seconds"])
        for i in range(0, len(missing), size):
            batch = missing[i:i + size]
            try:
                got.update(_split(download(batch), batch))
            except StopRun:
                raise
            except Exception:  # a failed batch is the same as dropped tickers
                continue
    stocks = {t[:-3]: b for t, b in got.items() if t != bench}
    if len(stocks) < d["min_share"] * len(symbols):
        raise StopRun(f"Yahoo returned only {len(stocks)} of {len(symbols)} stocks. "
                      "Nothing was processed and the saved state is unchanged. Try again later.")
    return stocks, got.get(bench)


# ---------- company numbers ----------

def yahoo_info(symbol):
    import yfinance as yf
    return yf.Ticker(f"{symbol}.NS").info or {}


def _num(value, scale=1.0, digits=1):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "unknown"
    return round(value * scale, digits)


def company_numbers(symbol, price, decided_at, now, fetch=yahoo_info):
    """Company numbers as of the decision.

    Yahoo only serves today's figures, so P/E is worked out from the 9:30 price, and if results
    came out between the decision and now, every result-based number becomes "unknown".
    """
    try:
        info = fetch(symbol)
    except Exception:
        info = {}
    out = {"sector": info.get("sector") or "unknown", "pe": "unknown",
           "debt_to_equity_pct": "unknown", "roe_pct": "unknown",
           "sales_growth_pct": "unknown", "profit_growth_pct": "unknown"}
    for key in ("earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd"):
        ts = info.get(key)
        if isinstance(ts, (int, float)) and decided_at <= datetime.fromtimestamp(ts, IST) <= now:
            return out
    eps = _num(info.get("trailingEps"), digits=4)
    if eps != "unknown" and eps != 0:
        out["pe"] = round(price / eps, 1) if eps > 0 else "loss-making"
    out["debt_to_equity_pct"] = _num(info.get("debtToEquity"))
    out["roe_pct"] = _num(info.get("returnOnEquity"), 100)
    out["sales_growth_pct"] = _num(info.get("revenueGrowth"), 100)
    out["profit_growth_pct"] = _num(info.get("earningsGrowth"), 100)
    return out
