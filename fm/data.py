"""Free market data. Prices here are adjusted for splits and bonuses, not for dividends."""
import csv, io, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ("Open", "Close", "Volume")
MAX_MISSING = 400          # more than this after the first pass means Yahoo is blocking us
UA = {"User-Agent": "Mozilla/5.0 (paper-fund research, personal use)"}
EOD2 = "https://raw.githubusercontent.com/BennyThadikaran/eod2_data/main/daily/"


def universe() -> list:
    with open(ROOT / "universe.csv", encoding="utf-8") as f:
        return [r["symbol"] for r in csv.DictReader(f)]


def _get(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


class DataError(RuntimeError):
    """No usable market data. The run stops before anything is saved."""


def _yf():
    import logging, yfinance as yf
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)          # its "possibly delisted" warnings are often wrong
    return yf


def _yahoo(symbols):
    """One request. Returns {symbol: daily table} for the stocks that came back with any price."""
    try: d = _yf().download([s + ".NS" for s in symbols], period="15mo", interval="1d", auto_adjust=False, group_by="column", progress=False, threads=4)
    except Exception: return {}
    if d is None or not len(d): return {}
    d.index = pd.to_datetime(d.index).tz_localize(None).normalize(); d = d[~d.index.duplicated(keep="last")]; out = {}
    for s in symbols:
        try: x = pd.DataFrame({f: d[f][s + ".NS"] for f in FIELDS})
        except KeyError: continue
        if x["Close"].notna().any(): out[s] = x
    return out


def _yahoo_index(day):
    """The Nifty 500: one try and up to 3 retries. Also retried when it is behind the stock prices."""
    best = None
    for n in range(4):
        if n: time.sleep(3)
        try:
            ix = _yf().download("^CRSLDX", period="15mo", interval="1d", auto_adjust=False, progress=False)["Close"]
            ix = (ix.iloc[:, 0] if hasattr(ix, "columns") else ix).dropna(); ix.index = pd.to_datetime(ix.index).tz_localize(None).normalize()
        except Exception: continue
        if len(ix) and (best is None or ix.index[-1] >= best.index[-1]): best = ix
        if best is not None and best.index[-1] >= day: break
    if best is None: raise DataError("Yahoo did not send the Nifty 500 index (^CRSLDX).")
    return best


def from_yahoo(symbols):
    got = {}
    for k in range(0, len(symbols), 100): got.update(_yahoo(symbols[k:k + 100])); time.sleep(1)
    if not got: raise DataError("Yahoo returned no prices.")
    count = pd.DataFrame({s: x["Close"] for s, x in got.items()}).notna().sum(axis=1)
    day = count.index[count >= len(got) / 2].max()          # the latest day most stocks have
    priced = lambda x: day in x.index and x.at[day, "Close"] == x.at[day, "Close"]
    missing = lambda: [s for s in symbols if s not in got or not priced(got[s])]
    if len(missing()) > MAX_MISSING: raise DataError(f"Yahoo left out {len(missing())} of {len(symbols)} stocks. It is probably limiting requests, so try again later.")
    for size in (20, 5):          # Yahoo drops random tickers, and smaller requests usually bring them back
        todo = missing()
        for k in range(0, len(todo), size):
            time.sleep(2)
            for s, x in _yahoo(todo[k:k + size]).items():
                if s not in got or priced(x): got[s] = x
    P = {f: pd.DataFrame({s: got[s][f] for s in symbols if s in got}).sort_index() for f in FIELDS}
    return P, _yahoo_index(day)


def _eod2(name):
    try:
        d = pd.read_csv(io.BytesIO(_get(EOD2 + urllib.parse.quote(name.lower() + ".csv"))), usecols=["Date", "Open", "Close", "Volume"], index_col="Date")
        d.index = pd.to_datetime(d.index.astype(str).str[:10]); return d[~d.index.duplicated(keep="last")].iloc[-320:]
    except Exception:
        return None


def from_github(symbols):
    with ThreadPoolExecutor(8) as ex: got = dict(zip(symbols, ex.map(_eod2, symbols)))
    got = {s: d for s, d in got.items() if d is not None}
    ix = _eod2("nifty 500")
    if not got or ix is None: raise DataError("GitHub returned no " + ("Nifty 500 index." if got else "prices."))
    return {f: pd.DataFrame({s: d[f] for s, d in got.items()}).sort_index() for f in FIELDS}, ix["Close"].dropna()


def prices(source):
    syms = universe()
    P, ix = (from_yahoo if source == "yahoo" else from_github)(syms)
    days = ix.index.intersection(P["Close"].index[P["Close"].notna().sum(axis=1) > len(syms) * .5])
    if len(days) < 260: raise DataError(f"Only {len(days)} days of data came back; need 260.")
    P = {k: v.reindex(index=days, columns=syms) for k, v in P.items()}          # a stock with no data stays in, as blanks
    gone = [s for s in syms if pd.isna(P["Close"].at[days[-1], s])]
    print(f"Prices for {days[-1].date()}: {len(syms) - len(gone)} of {len(syms)} stocks. Missing: {', '.join(gone) or 'none'}")
    return P, ix.reindex(days)


def news(symbol, name, limit=8, days=30):
    """Google News RSS headlines. Returns [] on any failure, and the AI then treats it as 'unknown'."""
    q = urllib.parse.quote(f'"{name or symbol}" share when:{days}d')
    try:
        root = ET.fromstring(_get(f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"))
    except Exception:
        return []
    out = []
    for it in root.iter("item"):
        try: d = parsedate_to_datetime(it.findtext("pubDate")).date().isoformat()
        except Exception: d = ""
        out.append({"date": d, "title": (it.findtext("title") or "")[:200], "url": it.findtext("link") or ""})
    return sorted(out, key=lambda x: x["date"], reverse=True)[:limit]


def fundamentals(symbol):
    """A few company numbers from Yahoo. Missing values are left out, never guessed."""
    try:
        i = _yf().Ticker(symbol + ".NS").info
    except Exception:
        return {}
    keys = {"longName": "name", "sector": "sector", "trailingPE": "pe", "debtToEquity": "debt_to_equity_pct", "returnOnEquity": "roe",
            "profitMargins": "profit_margin", "revenueGrowth": "sales_growth_yoy", "earningsGrowth": "profit_growth_yoy", "heldPercentInsiders": "insider_holding"}
    return {v: i[k] for k, v in keys.items() if i.get(k) is not None}
