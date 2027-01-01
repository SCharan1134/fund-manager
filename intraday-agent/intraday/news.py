"""Google News headlines that were already public at the decision time."""
import re
import time as clock
import unicodedata
import xml.etree.ElementTree as ET
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urlsplit

import requests

from .config import IST

URL = "https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"


def google_rss(query):
    r = requests.get(URL.format(q=quote_plus(query)), headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    r.raise_for_status()
    return r.content


def clean_text(text, limit):
    """Plain single-line text: no control, hidden or direction-changing characters."""
    text = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in str(text or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def safe_link(url):
    """Only ordinary web links may reach the dashboard."""
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return ""
    return str(url) if parts.scheme in ("http", "https") and parts.netloc else ""


def parse_headlines(xml, symbol, decided_at, cfg):
    """Newest first. An item without a clear publish time is dropped."""
    raw = xml if isinstance(xml, bytes) else xml.encode("utf-8")
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("unexpected document type in feed")
    oldest = decided_at - timedelta(days=cfg["news"]["max_age_days"])
    items, seen = [], set()
    for item in ET.fromstring(raw).iter("item"):
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
        except (ValueError, TypeError):
            continue
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        title = clean_text(item.findtext("title"), 200)
        if not title or title.lower() in seen or not oldest <= published < decided_at:
            continue
        seen.add(title.lower())
        items.append((published, title, safe_link(item.findtext("link") or "")))
    items.sort(key=lambda x: x[0], reverse=True)
    return [{"id": f"{symbol}-{i}", "published": p.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
             "title": t, "link": link}
            for i, (p, t, link) in enumerate(items[:cfg["news"]["per_stock"]], 1)]


def headlines(symbol, name, decided_at, cfg, fetch=google_rss, sleep=clock.sleep):
    """(headlines, status). The dates in the query only narrow the search; the filter decides."""
    day = decided_at.date()
    start = day - timedelta(days=cfg["news"]["max_age_days"] + 1)
    query = f'"{name}" after:{start} before:{day + timedelta(days=1)}'
    try:
        try:
            feed = fetch(query)
        except Exception:  # Google drops a request now and then, so ask once more
            sleep(2)
            feed = fetch(query)
        found = parse_headlines(feed, symbol, decided_at, cfg)
    except Exception:
        return [], "news service unavailable"
    return found, "ok" if found else "no recent headlines found"
