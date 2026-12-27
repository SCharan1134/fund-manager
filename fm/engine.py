"""Paper fund. Two books run side by side: 'agent' (rules + AI) and 'rules' (no AI).
Comparing them shows whether the AI is worth paying for."""
import json, os
from pathlib import Path
import pandas as pd
from . import analyst, costs, scan, strategy

STATE = Path(__file__).resolve().parent.parent / "state" / "state.json"
MIN_COVER = 0.90          # a monthly review needs prices for at least this share of stocks


def new_state(cfg, today):
    cap = float(cfg["fund"]["capital"])
    book = lambda: dict(cash=cap, positions={}, orders=[], trades=[], realised=0.0, fees=0.0)
    return dict(started=today, last_day=None, last_review=None, capital=cap, index_start=None, books=dict(agent=book(), rules=book()),
                curve=[], predictions=[], reviews=[], log=[], scan=dict(items=[], last=None), wallet=dict(spent=0.0, calls=0, tokens=0, status="on"))


def load():
    if not STATE.exists(): return None
    st = json.loads(STATE.read_text(encoding="utf-8")); st.setdefault("scan", dict(items=[], last=None))          # files from before the news scan
    return st


def save(st):
    tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8"); os.replace(tmp, STATE)


def log(st, day, text): st["log"] = (st["log"] + [dict(day=day, text=text)])[-300:]


def value(book, px): return book["cash"] + sum(p["qty"] * px.get(s, p["last"]) for s, p in book["positions"].items())


# ---------- AI wallet: tokens are paid for from profit ----------
def credit(st, cfg):
    b, w = st["books"]["agent"], st["wallet"]
    total = value(b, {}) + w["spent"] - st["capital"]            # profit before AI cost
    return cfg["ai"]["seed_credit"] + max(0.0, min(b["realised"], total)) - w["spent"]


def ask(st, cfg, day, prompt, caller):
    """Returns parsed JSON or None. Switches the AI off when it cannot pay."""
    w = st["wallet"]
    if credit(st, cfg) < analyst.estimate(prompt, cfg["ai"]):
        if w["status"] == "on": log(st, day, "AI switched off: credit used up and no profit to refill it. Stops still protect the holdings.")
        w["status"] = "off"; return None
    if w["status"] == "off": log(st, day, "AI switched back on: realised profit refilled its credit.")
    w["status"] = "on"
    try: raw, cost, tin, tout = caller(prompt, cfg["ai"])
    except analyst.AIError as e:
        log(st, day, f"AI not available today ({e}). No AI decisions were made."); return None
    w["spent"] += cost; w["calls"] += 1; w["tokens"] += tin + tout; st["books"]["agent"]["cash"] -= cost
    return raw


# ---------- orders, fills, stops ----------
def order(book, side, sym, day, why, cap=None, budget=None):
    if any(o["symbol"] == sym and o["side"] == side for o in book["orders"]): return
    book["orders"].append(dict(side=side, symbol=sym, created=day, why=why, cap=cap, budget=budget))


def fill(st, name, day, opens):
    b = st["books"][name]; left = []
    for o in sorted(b["orders"], key=lambda o: o["side"] == "BUY"):          # sells first, to free cash
        px = opens.get(o["symbol"])
        if o["created"] >= day or not px or px != px: left.append(o); continue
        if o["side"] == "SELL":
            p = b["positions"].pop(o["symbol"], None)
            if not p: continue
            f = costs.fill_price("SELL", px, p["cap"]); val = f * p["qty"]; ch = costs.charges("SELL", val); pnl = val - ch - p["cost"]
            b["cash"] += val - ch; b["fees"] += ch; b["realised"] += pnl
            b["trades"].append(dict(symbol=o["symbol"], cap=p["cap"], bought=p["date"], sold=day, qty=p["qty"], cost=round(p["cost"], 2), got=round(val - ch, 2), pnl=round(pnl, 2), why=o["why"]))
        else:
            if (pd.Timestamp(day) - pd.Timestamp(o["created"])).days > 7: log(st, day, f"{name}: buy order for {o['symbol']} expired"); continue
            f = costs.fill_price("BUY", px, o["cap"]); q = int(min(o["budget"], b["cash"] * .995) // f)
            if q < 1: log(st, day, f"{name}: could not afford one share of {o['symbol']} at ₹{f:,.0f}"); continue
            val = q * f; ch = costs.charges("BUY", val)
            if val + ch > b["cash"]: q -= 1; val = q * f; ch = costs.charges("BUY", val)
            if q < 1: continue
            b["cash"] -= val + ch; b["fees"] += ch
            b["positions"][o["symbol"]] = dict(qty=q, cost=val + ch, cap=o["cap"], date=day, peak=px, last=px, why=o["why"])
    b["orders"] = left


def split_fix(st, closes, prev_day):
    """If a stock split since the last run, the data source rewrites its old prices. Match our records to it."""
    if prev_day is None: return
    ts = pd.Timestamp(prev_day)
    if ts not in closes.index: return
    row = closes.loc[ts]
    for b in st["books"].values():
        for s, p in b["positions"].items():
            new = row.get(s)
            if not new or new != new or not p["last"]: continue
            f = float(new) / p["last"]
            if abs(f - 1) > .03: p["qty"] = round(p["qty"] / f); p["peak"] *= f; p["last"] = float(new); log(st, prev_day, f"{s}: share count adjusted for a split or bonus")
    for q in st["predictions"]:
        if q["result"] is None and q.get("price_day") and pd.Timestamp(q["price_day"]) in closes.index:
            new = closes.at[pd.Timestamp(q["price_day"]), q["symbol"]] if q["symbol"] in closes else None
            if new and new == new: q["price"] = float(new)


def stops(st, name, day, px, cfg):
    b = st["books"][name]
    for s, p in b["positions"].items():
        c = px.get(s)
        if not c or c != c: continue
        p["last"] = c; p["peak"] = max(p["peak"], c)
        if c < p["peak"] * (1 - cfg["rules"]["trail_stop"]): order(b, "SELL", s, day, f"Fell {cfg['rules']['trail_stop']:.0%} from its high")


# ---------- predictions ----------
def add_prediction(st, sym, prob, day):
    """Measured from the close of the NEXT trading day, so nothing already known counts."""
    if prob is None or any(q["symbol"] == sym and q["result"] is None for q in st["predictions"]): return
    st["predictions"].append(dict(symbol=sym, probability=prob, made=day, price_day=None, price=None, index=None, result=None))


def score_predictions(st, closes, index, cfg):
    h = cfg["predictions"]["horizon_days"]; days = closes.index
    for q in st["predictions"]:
        if q["result"] is not None or q["symbol"] not in closes: continue
        if q["price_day"] is None:
            c = closes[q["symbol"]].iloc[-1]
            if str(days[-1].date()) > q["made"] and c == c: q.update(price_day=str(days[-1].date()), price=float(c), index=float(index.iloc[-1]))
            continue
        if pd.Timestamp(q["price_day"]) not in days: continue
        j = days.get_loc(pd.Timestamp(q["price_day"])) + h
        if j >= len(days): continue
        c = closes[q["symbol"]].iloc[:j + 1].ffill().iloc[-1]
        r, m = float(c) / q["price"] - 1, float(index.iloc[j]) / q["index"] - 1
        beat = r > m
        q.update(result="right" if beat == (q["probability"] >= .5) else "wrong", stock_ret=round(r, 4), index_ret=round(m, 4), scored=str(days[j].date()))


# ---------- monthly review ----------
def review(st, cfg, day, closes, volumes, index, caller, gather, reviews=None):
    """reviews: ready-made AI answers (used once, for the first review)."""
    rules = cfg["rules"]; table = strategy.rank_stocks(closes, volumes, rules); ok = (not rules["market_filter"]) or strategy.market_ok(index)
    today = closes.iloc[-1]; no_price = {s for b in st["books"].values() for s in b["positions"] if pd.isna(today.get(s))}
    if no_price: log(st, day, f"No price today for {', '.join(sorted(no_price))}. Kept, and checked again at the next review.")
    since = st["last_review"]; plan = {}
    for name, b in st["books"].items():
        for s, why in strategy.exits(b["positions"], table, rules, no_price).items(): order(b, "SELL", s, day, why)
        selling = {o["symbol"] for o in b["orders"] if o["side"] == "SELL"}
        plan[name] = ({s: p["cap"] for s, p in b["positions"].items() if s not in selling}, selling, value(b, {}) / sum(rules["slots"].values()))
    st["last_review"] = day
    if not ok: log(st, day, "Monthly review: the market is below its 200-day average, so no new buys."); return table
    held, selling, slot = plan["rules"]
    for s in strategy.entries(held, table, slot, rules, selling): order(st["books"]["rules"], "BUY", s, day, "Rules only", table.at[s, "cap"], slot)

    held, selling, slot = plan["agent"]
    wide = dict(rules, slots={c: (rules["shortlist_per_cap"] + sum(1 for x in held.values() if x == c)) if sum(1 for x in held.values() if x == c) < n else 0 for c, n in rules["slots"].items()})
    names = strategy.entries(held, table, slot, wide, selling)
    if not names: log(st, day, "Monthly review: all slots are full, nothing to buy."); return table
    stop = scan.blocked(st, cfg, day); barred = [s for s in names if s in stop]; names = [s for s in names if s not in stop]          # a block only removes names: nobody moves up
    if barred: log(st, day, f"Monthly review: skipped {', '.join(barred)} because of recent red-flag news.")
    if not names: return table
    if reviews is None:
        items = []
        for s in names:
            f, h = gather(s); t = table.loc[s]
            items.append(dict(symbol=s, cap_group=t.cap, price=round(float(t.price), 2), return_12m=round(float(t.ret_12m), 2), return_1m=round(float(t.ret_1m), 2),
                              yearly_volatility=round(float(t.vol), 2), fundamentals=f or "unknown", headlines=h or "none found"))
            good = [dict(filed=r["filed"], news=r["reason"]) for r in scan.watchlist(st, since) if r["symbol"] == s][:5]
            if good: items[-1]["exchange_filings"] = good
        raw = ask(st, cfg, day, analyst.review_prompt(items, day), caller)
        if raw is None: return table
        reviews = analyst.clean_reviews(raw, names)
    good = []
    for s in names:
        r = reviews.get(s)
        if not r: continue
        t = table.loc[s]; st["reviews"].append(dict(day=day, symbol=s, cap=str(t.cap), price=round(float(t.price), 2), score=round(float(t.score), 2), ret_12m=round(float(t.ret_12m), 3), **r))
        add_prediction(st, s, r["probability"], day)
        if r["verdict"] == "approve": good.append(s)
    st["reviews"] = st["reviews"][-200:]
    for cap, n in rules["slots"].items():
        free = n - sum(1 for c in held.values() if c == cap)
        for s in [x for x in good if table.at[x, "cap"] == cap][:max(0, free)]: order(st["books"]["agent"], "BUY", s, day, reviews[s]["reason"], cap, slot)
    log(st, day, f"Monthly review: AI checked {len(names)} stocks, approved {len(good)}.")
    return table


# ---------- daily news scan ----------
def red_flag_sell(st, sym, day, why):
    order(st["books"]["agent"], "SELL", sym, day, "AI red flag: " + why); log(st, day, f"AI asked to sell {sym}: {why}")


def scan_news(st, cfg, C, V, caller, feed):
    """Exchange filings on the ranked stocks. Red blocks buys in the 'agent' book. Good is only noted. The 'rules' book never sees any of it."""
    c = cfg["scan"]; day = str(C.index[-1].date()); mem = st["scan"]; b = st["books"]["agent"]
    oldest = scan.add_days(day, -max(scan.KEEP_DAYS, c["block_days"])); mem["items"] = [r for r in mem["items"] if r["day"] >= oldest]
    try:
        filings = feed()
        ranked = strategy.rank_stocks(C.iloc[-strategy.NEED:].ffill(limit=5), V.iloc[-strategy.NEED:], cfg["rules"]).index          # a missing price today must not hide a stock
        new = scan.pick(filings, set(ranked) | set(b["positions"]), b["positions"], mem["items"], day)
    except Exception as e:
        mem["last"] = dict(day=day, ok=False); log(st, day, f"NSE announcements could not be read today ({type(e).__name__}). The rest of the run went on as normal."); return
    top = new[:c["max_ai_items"]]
    if top: scan.apply(ask(st, cfg, day, scan.prompt(top, day), caller), top)
    mem["items"] += new; mem["last"] = dict(day=day, ok=True, read=len(filings), picked=len(new))
    red = [r for r in new if r["category"] == "red"]
    if red: log(st, day, f"News scan: no new buys for {c['block_days']} days in {', '.join(sorted({r['symbol'] for r in red}))}.")
    stop = scan.blocked(st, cfg, day)
    for o in [o for o in b["orders"] if o["side"] == "BUY" and o["symbol"] in stop]:
        b["orders"].remove(o); log(st, day, f"Waiting buy order for {o['symbol']} cancelled because of red-flag news.")
    for r in red:          # a sale needs both: the plain filter said red AND the AI confirmed it
        if r["found"] == "red" and r["checked"] and r["symbol"] in b["positions"]: red_flag_sell(st, r["symbol"], day, r["reason"])


# ---------- one run ----------
def run_day(st, cfg, P, index, i, caller, gather, watch=True, reviews=None, feed=None):
    """Process trading day number i. Decisions use that day's close and are filled at the NEXT open."""
    C, O, V = P["Close"].iloc[:i + 1], P["Open"].iloc[i], P["Volume"].iloc[:i + 1]
    ix = index.iloc[:i + 1]; day = str(C.index[-1].date()); px = {k: float(v) for k, v in C.iloc[-1].dropna().items()}
    opens = {k: float(v) for k, v in O.dropna().items()}
    for n in st["books"]: fill(st, n, day, opens); stops(st, n, day, px, cfg)
    score_predictions(st, C, ix, cfg)
    if st["index_start"] is None: st["index_start"] = float(ix.iloc[-1] if st["last_day"] is None else ix.iloc[-2])
    if feed and watch and cfg.get("scan", {}).get("enabled"): scan_news(st, cfg, C, V, caller, feed)          # before the review, so today's red flags count
    due = reviews is not None or st["last_review"] is None or st["last_review"][:7] != day[:7]; cover = C.iloc[-1].notna().mean()
    if due and cover < MIN_COVER: log(st, day, f"Monthly review postponed to the next run: only {cover:.0%} of stocks have a price today.")
    elif due:
        review(st, cfg, day, C.iloc[-strategy.NEED:], V.iloc[-strategy.NEED:], ix, caller, gather, reviews)
    if watch and st["books"]["agent"]["positions"]:
        syms = list(st["books"]["agent"]["positions"]); items = [dict(symbol=s, headlines=gather(s, True)[1] or "none found") for s in syms]
        if any(x["headlines"] != "none found" for x in items):
            for s, why in analyst.clean_watch(ask(st, cfg, day, analyst.watch_prompt(items, day), caller), syms).items():
                red_flag_sell(st, s, day, why)
    st["curve"].append(dict(day=day, agent=round(value(st["books"]["agent"], px), 2), rules=round(value(st["books"]["rules"], px), 2),
                            index=round(st["capital"] * float(ix.iloc[-1]) / st["index_start"], 2)))
    st["last_day"] = day
