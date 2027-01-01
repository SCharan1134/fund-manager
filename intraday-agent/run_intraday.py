"""AI intraday PAPER-trading agent.

python run_intraday.py           process finished trading days (run after 4 pm India time)
python run_intraday.py --check   one small test request each to Yahoo, Google News and Gemini
"""
import argparse
import json
import sys
from datetime import datetime

from intraday import ai, config, dashboard, data, news, runner, wallet
from intraday.storage import StopRun, load_state, run_lock, save_state, write_text_safely


def write_dashboard(state, cfg):
    write_text_safely(config.DASHBOARD_FILE, dashboard.build(state, cfg, config.HISTORY_FILE))


def daily(cfg):
    with run_lock(config.LOCK_FILE):
        state = load_state(config.STATE_FILE, cfg)
        instructions = config.MANDATE_FILE.read_text(encoding="utf-8")
        names = data.load_universe(config.UNIVERSE_FILE)
        runner.run(state, names, instructions, cfg, lambda s: save_state(config.STATE_FILE, s))
        write_dashboard(state, cfg)
    print(f"Dashboard: {config.DASHBOARD_FILE}")


def check_yahoo(cfg):
    bars = data._split(data.yahoo_download(["SBIN.NS"]), ["SBIN.NS"]).get("SBIN.NS")
    if bars is None:
        raise StopRun("no prices came back for the test stock")
    return f"{len(bars)} five-minute bars for SBIN, latest {bars.index[-1]:%d %b %Y %H:%M} India time"


def check_news(cfg):
    found = news.parse_headlines(news.google_rss('"State Bank of India" when:3d'), "SBIN",
                                 datetime.now(config.IST), cfg)
    if not found:
        raise StopRun("the feed answered but had no recent headlines")
    return f"{len(found)} recent headlines read for State Bank of India"


def check_gemini(cfg):
    if not ai.api_key():
        raise StopRun("GEMINI_API_KEY is not set in the environment")
    schema = {"type": "OBJECT", "properties": {"ok": {"type": "BOOLEAN"}}, "required": ["ok"]}
    call = ai.call_gemini(None, 'Reply with {"ok": true}', cfg, schema=schema, max_tokens=1024)
    with run_lock(config.LOCK_FILE):  # every call is charged, including this one
        state = load_state(config.STATE_FILE, cfg)
        wallet.charge(state, cfg, datetime.now(config.IST).date().isoformat(), "connection test", call)
        save_state(config.STATE_FILE, state)
        write_dashboard(state, cfg)
    if call["error"]:
        raise StopRun(call["error"])
    if json.loads(call["text"]).get("ok") is not True:
        raise StopRun("the answer was not the expected JSON")
    return (f"{cfg['ai']['model']} answered in JSON; cost Rs {call['cost']:.4f}, charged to the AI wallet "
            f"(Rs {wallet.credit_left(state, cfg):.2f} left)")


def check(cfg):
    ok = True
    for name, test in (("Yahoo", check_yahoo), ("Google News", check_news), ("Gemini", check_gemini)):
        try:
            print(f"OK    {name}: {test(cfg)}")
        except StopRun as e:
            ok = False
            print(f"FAIL  {name}: {e}")
        except Exception as e:  # the type only: messages can hold request details
            ok = False
            print(f"FAIL  {name}: {type(e).__name__}")
    return 0 if ok else 1


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="AI intraday paper trading for NSE stocks")
    p.add_argument("--check", action="store_true", help="test Yahoo, Google News and Gemini once each")
    args = p.parse_args(argv)
    cfg = config.load_settings()
    try:
        if args.check:
            return check(cfg)
        daily(cfg)
        return 0
    except StopRun as e:
        print(f"Stopped: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
