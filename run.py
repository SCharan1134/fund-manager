"""Run once every trading day after 7 pm IST:   python run.py
Test the connections without running the fund:  python run.py --check"""
import argparse, sys, tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from fm import analyst, dashboard, data, engine, scan

ROOT = Path(__file__).resolve().parent


def check(cfg, today):
    """One small request to each service. Only the AI wallet is changed, and only if Gemini answered."""
    def yahoo():
        got = data._yahoo(["RELIANCE"]).get("RELIANCE")
        if got is None: raise RuntimeError("no price came back for RELIANCE")
        return f"RELIANCE has prices up to {got['Close'].dropna().index[-1].date()}"

    def google():
        n = len(data.news("RELIANCE", "Reliance Industries"))
        if not n: raise RuntimeError("no headlines came back")
        return f"{n} headlines"

    def nse():
        items = scan.fetch(); return f"{len(items)} filings today, {sum(1 for x in items if x['symbol'])} matched to an NSE symbol"

    def gemini():
        st = engine.load() or engine.new_state(cfg, today); before = st["wallet"]["spent"]; errors = []

        def caller(prompt, ai):
            try: return analyst.call_gemini(prompt, ai)
            except analyst.AIError as e: errors.append(str(e)); raise

        raw = engine.ask(st, cfg, today, 'Connection test. Return exactly this JSON: {"ok": true}', caller)
        if errors: raise RuntimeError(errors[0])
        if st["wallet"]["status"] == "off": raise RuntimeError("the AI wallet is empty, so no call was made")
        engine.save(st); cost = f"cost Rs {st['wallet']['spent'] - before:.4f}, charged to the AI wallet"
        if raw is None: raise RuntimeError(f"it answered, but not in the expected format ({cost})")
        return cost

    bad = 0
    for name, test in (("Yahoo prices", yahoo), ("Google News", google), ("NSE announcements", nse), ("Gemini AI", gemini)):
        try: print(f"{name}: working ({test()})")
        except Exception as e:
            bad += 1; print(f"{name}: NOT working ({str(e) if type(e) is RuntimeError else type(e).__name__})")
    return bad


def main():
    ap = argparse.ArgumentParser(description="AI paper fund. Paper money only."); ap.add_argument("--check", action="store_true", help="test Yahoo, Google News, NSE and Gemini, then stop")
    args = ap.parse_args()
    cfg = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
    if cfg["fund"]["mode"] != "paper": sys.exit("Only paper mode exists in this project.")
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    if args.check: sys.exit(1 if check(cfg, str(now.date())) else 0)
    try: P, index = data.prices(cfg["data"]["source"])
    except data.DataError as e: sys.exit(f"Stopped: {e} Nothing was changed.")
    if now.hour < 16 and str(P["Close"].index[-1].date()) == str(now.date()):          # today's candle is not finished
        P = {k: v.iloc[:-1] for k, v in P.items()}; index = index.iloc[:-1]
    st = engine.load() or engine.new_state(cfg, str(now.date()))
    days = [str(d.date()) for d in P["Close"].index]
    engine.split_fix(st, P["Close"], st["last_day"])
    todo = [i for i, d in enumerate(days) if (d > st["last_day"] if st["last_day"] else i == len(days) - 1)]
    names = {}

    def gather(sym, only_news=False):
        f = {} if only_news else data.fundamentals(sym); names[sym] = f.get("name") or names.get(sym)
        return f, data.news(sym, names[sym], cfg["ai"]["max_headlines"], 4 if only_news else 30)

    for i in todo:
        engine.run_day(st, cfg, P, index, i, analyst.call_gemini, gather, watch=(i == len(days) - 1), feed=scan.fetch)
    engine.save(st); dashboard.write(st, cfg)
    if todo: print(f"Processed {len(todo)} day(s), up to {st['last_day']}. AI is {st['wallet']['status']}. Open docs/index.html")
    else: print(f"No new trading day since {st['last_day']}, so there was nothing to process. Open docs/index.html")


if __name__ == "__main__":
    main()
