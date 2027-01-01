"""Yahoo, NSE list, company numbers, news and the 9:30 screen."""
from datetime import datetime, time, timedelta

import pandas as pd
import pytest
from conftest import IST, TIMES, history_bars, rss, weekdays

from intraday import data, news, screen
from intraday.storage import StopRun

AT = datetime(2026, 12, 31, 9, 30, tzinfo=IST)


def yahoo_frame(tickers, tz="UTC"):
    bars = history_bars(weekdays(2)).tz_convert(tz)
    return pd.concat({t: bars for t in tickers}, axis=1)


def test_only_dropped_tickers_are_retried_in_smaller_batches(cfg):
    calls = []

    def download(batch):
        calls.append(list(batch))
        if len(calls) == 1:
            return yahoo_frame([t for t in batch if t not in ("S1.NS", "S2.NS")])
        if len(calls) == 2:
            raise TimeoutError
        return yahoo_frame(batch)

    stocks, bench = data.fetch_bars([f"S{i}" for i in range(6)], cfg, download, sleep=lambda s: None)
    assert len(stocks) == 6 and bench is not None
    assert len(calls[0]) == 7 and calls[1] == calls[2] == ["S1.NS", "S2.NS"]


def test_under_half_stops(cfg):
    with pytest.raises(StopRun, match="only 2 of 6"):
        data.fetch_bars([f"S{i}" for i in range(6)], cfg,
                        lambda b: yahoo_frame([t for t in b if t in ("^NSEI", "S0.NS", "S1.NS")] or ["X"]),
                        sleep=lambda s: None)


def test_times_become_india_time():
    bars = data.clean_bars(history_bars(weekdays(2)).tz_convert("UTC"))
    assert bars.index[0].time() == time(9, 15) and bars.index[0].utcoffset() == timedelta(hours=5.5)
    assert len(bars) == 150


def test_prices_without_time_zone_are_refused():
    with pytest.raises(StopRun, match="time zone"):
        data.clean_bars(history_bars(weekdays(1)).tz_localize(None))


def test_empty_rows_duplicates_and_odd_hours_are_dropped():
    b = history_bars(weekdays(1))
    extra = b.iloc[[0]].copy()
    extra.index = [b.index[0] - timedelta(minutes=15)]
    b.iloc[5] = float("nan")
    assert len(data.clean_bars(pd.concat([b, b.iloc[[3]], extra]))) == 74


def test_nse_list_skips_indices_and_cleans_names():
    fo = "UNDERLYING,SYMBOL ,JAN-27\nNIFTY 50,NIFTY ,65\nDerivatives on,Symbol ,JAN\nX,M&M ,200\nY,TCS ,175\n"
    names = "SYMBOL,NAME OF COMPANY, SERIES\nTCS,Tata Consultancy Services Limited,EQ\nM&M,Mahindra & Mahindra Limited,EQ\n"
    assert data.parse_nse_lists(fo, names) == [("M&M", "Mahindra & Mahindra"), ("TCS", "Tata Consultancy Services")]


def test_company_numbers_missing_and_pe_from_930_price():
    got = data.company_numbers("A", 200.0, AT, AT + timedelta(hours=8),
                               lambda s: {"trailingEps": 10, "trailingPE": 99, "returnOnEquity": 0.15})
    assert got["pe"] == 20 and got["roe_pct"] == 15
    assert got["sector"] == got["debt_to_equity_pct"] == got["sales_growth_pct"] == "unknown"

    def down(s):
        raise OSError
    assert set(data.company_numbers("A", 200.0, AT, AT, down).values()) == {"unknown"}


def test_results_published_after_930_hide_company_numbers():
    info = {"sector": "Energy", "trailingEps": 10, "revenueGrowth": 0.5,
            "earningsTimestamp": (AT + timedelta(hours=4)).timestamp()}
    got = data.company_numbers("A", 200.0, AT, AT + timedelta(hours=8), lambda s: info)
    assert got["sector"] == "Energy" and got["pe"] == got["sales_growth_pct"] == "unknown"


def test_news_after_930_old_or_undated_is_ignored(cfg):
    feed = rss(("Just before", "Thu, 31 Dec 2026 03:59:59 GMT"), ("At 9:30", "Thu, 31 Dec 2026 04:00:00 GMT"),
               ("Afternoon", "Thu, 31 Dec 2026 09:00:00 GMT"), ("Too old", "Mon, 28 Dec 2026 03:59:00 GMT"),
               ("Old but fine", "Mon, 28 Dec 2026 04:01:00 GMT"), ("No date", ""))
    got, status = news.headlines("AAA", "A", AT, cfg, lambda q: feed)
    assert [h["title"] for h in got] == ["Just before", "Old but fine"] and status == "ok"
    assert got[0]["id"] == "AAA-1" and got[0]["published"] == "2026-12-31 09:29"


def test_news_failures_and_bad_links(cfg):
    def down(q):
        raise OSError
    assert news.headlines("A", "A", AT, cfg, down, sleep=lambda s: None) == ([], "news service unavailable")
    replies = [down, lambda q: rss(("Fine", "Thu, 31 Dec 2026 03:00:00 GMT"))]
    assert news.headlines("A", "A", AT, cfg, lambda q: replies.pop(0)(q), sleep=lambda s: None)[1] == "ok"
    bomb = b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>'
    assert news.headlines("A", "A", AT, cfg, lambda q: bomb)[0] == []
    assert news.safe_link("javascript:alert(1)") == "" and news.safe_link("https://a.in/x") == "https://a.in/x"
    assert news.clean_text("a\u202eb\x00\n c", 9) == "a b c"


def test_shortlist_rules(cfg):
    days = weekdays(20)
    stocks = {"UP": history_bars(days), "DOWN": history_bars(days, side=-1, surge=4),
              "QUIET": history_bars(days, surge=1.0), "DEAR": history_bars(days, base=5001),
              "THIN": history_bars(days, volume=3000)}
    got = screen.shortlist(stocks, days[-5], cfg)
    assert [(c.symbol, c.side, c.rank) for c in got] == [("DOWN", -1, 1), ("UP", 1, 2)]
    assert got[1].relative_volume == pytest.approx(3) and got[1].high == pytest.approx(100.9)
    assert got[1].level == got[1].high and got[1].stop == got[1].low
    many = {f"S{i}": history_bars(days, surge=2 + i) for i in range(10)}
    assert [c.symbol for c in screen.shortlist(many, days[-5], cfg)] == [f"S{i}" for i in range(9, 1, -1)]


def test_needs_fourteen_previous_days(cfg):
    days = weekdays(15)
    assert len(screen.shortlist({"A": history_bars(days)}, days[-1], cfg)) == 1
    assert screen.shortlist({"A": history_bars(days[1:])}, days[-1], cfg) == []


def test_yahoo_blank_915_volume_does_not_inflate_relative_volume(cfg):
    days = weekdays(20)
    full = history_bars(days)
    first = full.index.time == TIMES[0]
    blank = full.copy()
    blank.loc[first & (full.index.date < days[-1]), "Volume"] = 0
    blank.loc[first & (full.index.date == days[-1]), "Volume"] = 1e9
    later = blank.copy()
    later.loc[first, "Volume"] = 0
    a = screen.shortlist({"A": blank}, days[-1], cfg)[0]
    assert a.relative_volume < 4
    assert a == screen.shortlist({"A": later}, days[-1], cfg)[0]
