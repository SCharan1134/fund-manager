"""Processes finished trading days, one at a time, and saves after each."""
import json
from datetime import datetime

from . import ai, data, news, screen, wallet
from .config import IST
from .simulate import Account, compare, run_day
from .storage import StopRun

OFF_WALLET = "AI credit is used up, so the AI is off and the AI fund does not trade."
OFF_HALT = "The AI fund has stopped for good after falling 20%."


class Sources:
    """Everything that touches the network, so tests can replace it."""
    bars = staticmethod(data.fetch_bars)
    info = staticmethod(data.yahoo_info)
    rss = staticmethod(news.google_rss)
    gemini = staticmethod(ai.call_gemini)


def finished_days(stocks, now, cfg):
    """Trading days that are over. A day needs opening prices for at least half the stocks."""
    counts = {}
    for bars in stocks.values():
        for d in {ts.date() for ts in bars.index if ts.time() in screen.OPENING}:
            counts[d] = counts.get(d, 0) + 1
    over = lambda d: d < now.date() or (d == now.date() and now.time() >= cfg["session"]["run_after"])
    return sorted(d for d, n in counts.items() if over(d) and n * 2 >= len(stocks))


def days_to_process(state, finished, cfg):
    """(to process, too old to catch up). The first run starts with the latest day only."""
    done = state["processed_days"]
    if not done:
        return finished[-1:], []
    new = [d for d in finished if d.isoformat() > done[-1]]
    n = cfg["limits"]["catch_up_days"]
    return new[-n:], new[:-n]


def _check_complete(stocks, day, cfg):
    late = cfg["session"]["close_all"]
    full = sum(bool(((b.index.date == day) & (b.index.time >= late)).any()) for b in stocks.values())
    if full * 2 < len(stocks):
        raise StopRun(f"Yahoo's prices for {day} stop before 3:10 pm for most stocks. "
                      "That day was not processed. Try again later.")


def process_day(state, stocks, bench, names, day, now, instructions, cfg, src, save):
    key = day.isoformat()
    if key in state["processed_days"] or (state["processed_days"] and key <= state["processed_days"][-1]):
        raise StopRun(f"{key} was already processed.")
    _check_complete(stocks, day, cfg)
    decided_at = screen.decision_time(day, cfg)
    picks = screen.shortlist(stocks, day, cfg)
    nifty = screen.nifty_opening(bench, day, cfg)
    fund_ai, fund_rules = state["funds"]["ai"], state["funds"]["rules"]
    started = {k: f["cash"] for k, f in state["funds"].items()}

    # 1. What was known at 9:30, and the AI's answer.
    off = OFF_HALT if fund_ai["halted"] else OFF_WALLET if wallet.credit_left(state, cfg) <= 0 else None
    feeds = {c.symbol: ([], "not checked") for c in picks}
    verdicts, ai_cost, ai_error = {}, 0.0, None
    if picks and not off:
        pending = state.get("pending_ai")
        if pending and pending["date"] == key:  # an earlier run was interrupted after paying
            call, started = pending["call"], pending["started"]
            feeds = {c.symbol: pending["news"].get(c.symbol, ([], "not checked")) for c in picks}
        else:
            if not ai.api_key():
                raise StopRun("GEMINI_API_KEY is not set. Nothing was processed.")
            feeds = {c.symbol: news.headlines(c.symbol, names[c.symbol], decided_at, cfg, src.rss)
                     for c in picks}
            companies = {c.symbol: {"name": names[c.symbol], "numbers": data.company_numbers(
                c.symbol, c.price, decided_at, now, src.info)} for c in picks}
            payload = ai.build_payload(day, picks, nifty, companies, feeds, cfg)
            call = src.gemini(instructions, json.dumps(payload, ensure_ascii=False), cfg)
            wallet.charge(state, cfg, key, "daily review", call)
            state["pending_ai"] = {"date": key, "call": call, "news": feeds,
                                   "started": started}
            save(state)
        ai_cost, ai_error = call["cost"], call["error"]
        verdicts = ai.read_verdicts(call["text"], picks, feeds, cfg)

    # 2. Replay the day for both funds.
    today = {c.symbol: stocks[c.symbol][[t.date() == day for t in stocks[c.symbol].index]] for c in picks}
    after = {s: b[b.index >= decided_at] for s, b in today.items()}
    start = cfg["funds"]["start_rupees"]
    results = {}
    for name, fund in state["funds"].items():
        chosen = picks if name == "rules" else [
            c for c in picks if verdicts.get(c.symbol, {}).get("decision") == "approve"]
        if name == "ai" and off:
            chosen = []
        acc = run_day(chosen, after, Account(fund["cash"], started[name], start, fund["halted"]), cfg)
        fund["cash"], fund["halted"] = acc.cash, acc.halted
        for t in acc.trades:
            fund["trades"].append({"date": key, **t})
        fund["curve"].append([key, round(acc.cash, 2)])
        results[name] = acc
    wallet.record_profit(state)

    # 3. Record every shortlisted stock, traded or not.
    reviews = []
    for c in picks:
        v = verdicts.get(c.symbol)
        links = {h["id"]: h for h in feeds[c.symbol][0]}
        source = links.get(v["source_id"]) if v else None
        alone = compare(c, after, cfg)
        reviews.append({
            "symbol": c.symbol, "name": names[c.symbol], "side": "buy" if c.side > 0 else "short",
            "relative_volume": round(c.relative_volume, 2),
            "decision": v["decision"] if v else "not reviewed", "valid": bool(v and v["valid"]),
            "probability": v["probability"] if v else None, "reason": v["reason"] if v else off,
            "source_title": source["title"] if source else "", "source_link": source["link"] if source else "",
            "news_status": feeds[c.symbol][1],
            "would_have_made": alone["net"] if alone else None,
            "would_have_exit": alone["exit_reason"] if alone else None,
            "not_traded": {k: a.skipped[c.symbol] for k, a in results.items() if c.symbol in a.skipped}})
    traded = {t["symbol"] for a in results.values() for t in a.trades}
    for old in state["days"]:
        old.pop("charts", None)  # price charts are kept for the last day only
    state["days"].append({
        "date": key, "nifty": nifty, "ai_cost": ai_cost, "ai_error": ai_error, "ai_off": off,
        "start": {k: round(v, 2) for k, v in started.items()},
        "end": {k: round(f["cash"], 2) for k, f in state["funds"].items()}, "reviews": reviews,
        "charts": {s: [[t.strftime("%H:%M"), *(round(float(x), 2) for x in (b.Open, b.High, b.Low, b.Close))]
                       for t, b in zip(today[s].index, today[s].itertuples())] for s in sorted(traded)}})
    state["diary"].append([key, diary_line(results, started, state, picks, verdicts, ai_cost, ai_error, off)])
    state["processed_days"].append(key)
    state["pending_ai"] = None
    save(state)
    return state["diary"][-1][1]


def diary_line(results, started, state, picks, verdicts, ai_cost, ai_error, off):
    if not picks:
        return "No stock passed the 9:30 checks. Neither fund traded."
    yes = sum(v["decision"] == "approve" for v in verdicts.values())
    parts = [f"{len(picks)} shortlisted."]
    parts.append(off if off else f"The AI approved {yes} and rejected {len(picks) - yes}, costing Rs {ai_cost:.2f}.")
    if ai_error:
        parts.append(f"AI problem: {ai_error}.")
    for key, label in (("ai", "AI fund"), ("rules", "Rules only")):
        n, change = len(results[key].trades), state["funds"][key]["cash"] - started[key]
        sign = "+" if change >= 0.005 else "-" if change <= -0.005 else ""
        parts.append(f"{label}: {n} trade{'' if n == 1 else 's'}, {sign}Rs {abs(change):.2f}.")
        if results[key].halted and not any("stopped for good" in p for p in parts):
            parts.append(f"{label} has stopped for good: {results[key].halted}.")
    return " ".join(parts)


def run(state, names, instructions, cfg, save, src=Sources, now=None, say=print):
    """Processes what is due. Returns the days processed."""
    now = now or datetime.now(IST)
    stocks, bench = src.bars(list(names), cfg)
    todo, skipped = days_to_process(state, finished_days(stocks, now, cfg), cfg)
    if not todo:
        say("Nothing to do: every finished trading day is already processed.")
        return []
    for d in skipped:
        if d.isoformat() not in state["skipped_days"]:
            state["skipped_days"].append(d.isoformat())
            state["diary"].append([d.isoformat(), "Missed: too old to catch up, so it was skipped."])
    for day in todo:
        say(f"{day}: {process_day(state, stocks, bench, names, day, now, instructions, cfg, src, save)}")
    return todo
