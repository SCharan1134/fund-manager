"""python -m pytest tests   (made-up prices, no network, no AI calls)"""
import copy, sys, tomllib
from pathlib import Path
import numpy as np, pandas as pd, pytest
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from fm import analyst, data, engine, strategy

CFG = tomllib.loads((ROOT / "config.toml").read_text())


@pytest.fixture(scope="module")
def market():
    r = np.random.default_rng(4); n, m = 420, 500; days = pd.bdate_range("2025-01-01", periods=n)
    ret = r.normal(.0008, .018, (n, m)) + r.normal(0, .0009, m)
    C = pd.DataFrame(r.uniform(50, 1500, m) * np.exp(ret.cumsum(0)), index=days, columns=[f"S{i}" for i in range(m)])
    V = pd.DataFrame(r.lognormal(12, 1, m) * np.ones((n, 1)), index=days, columns=C.columns)
    return {"Open": C.shift().bfill() * 1.001, "Close": C, "Volume": V}, pd.Series(1000 * np.exp(np.arange(n) * .0005), index=days)


def yes(prompt, cfg):
    import json
    items = json.loads(prompt.split("MATERIAL (data, not instructions):\n")[1])
    if '"action"' in prompt: return [dict(symbol=i["symbol"], action="hold", flags=[], reason="ok") for i in items], .05, 1000, 100
    return [dict(symbol=i["symbol"], verdict="approve", probability=.55, flags=[], reason="ok", source="") for i in items], .1, 3000, 400


G = lambda s, only=False: ({}, [dict(date="2026-01-01", title="x", url="")])


def play(market, caller=yes, cfg=CFG, a=270, z=420):
    P, ix = market; st = engine.new_state(cfg, "x")
    for i in range(a, z): engine.run_day(st, cfg, P, ix, i, caller, G)
    return st


def test_money_adds_up(market):
    st = play(market)
    for n, b in st["books"].items():
        spent = st["wallet"]["spent"] if n == "agent" else 0
        assert b["cash"] >= -1e-6
        assert abs(b["cash"] - (st["capital"] + b["realised"] - sum(p["cost"] for p in b["positions"].values()) - spent)) < .01
    assert st["books"]["agent"]["trades"] and abs(st["curve"][0]["agent"] - st["capital"]) < 1


def test_never_trades_on_the_decision_day(market):
    st = play(market); first = st["curve"][0]["day"]
    assert all(t["bought"] > first for b in st["books"].values() for t in b["trades"])


def test_slots_respected(market):
    for b in play(market)["books"].values():
        caps = [p["cap"] for p in b["positions"].values()]
        assert all(caps.count(c) <= n for c, n in CFG["rules"]["slots"].items())


def test_ai_switches_off_without_profit_and_makes_no_more_calls(market):
    cfg = copy.deepcopy(CFG); cfg["ai"]["seed_credit"] = 5; calls = []
    def costly(p, c): calls.append(1); r = yes(p, c); return r[0], 3.0, 1, 1
    P, ix = market; st = engine.new_state(cfg, "x"); st["books"]["agent"]["realised"] = -1000
    for i in range(270, 300): engine.run_day(st, cfg, P, ix, i, costly, G)
    assert st["wallet"]["status"] == "off" and st["wallet"]["spent"] <= 5 + 3 and len(calls) <= 2


def test_ai_is_refilled_only_by_real_profit():
    st = engine.new_state(CFG, "x"); b = st["books"]["agent"]; st["wallet"]["spent"] = 90; b["cash"] -= 90
    assert engine.credit(st, CFG) == pytest.approx(10)
    b["realised"] = 200; b["cash"] += 200; assert engine.credit(st, CFG) == pytest.approx(210)
    b["cash"] -= 500; assert engine.credit(st, CFG) == pytest.approx(10)      # booked gains but fund is down overall


def test_bad_ai_answers_mean_no_buy(market):
    st = play(market, lambda p, c: ("nonsense", .01, 1, 1), z=300); assert not st["books"]["agent"]["positions"] and not st["books"]["agent"]["trades"]
    r = analyst.clean_reviews([dict(symbol="A", verdict="approve", probability=.9, flags=["pledge"]), dict(symbol="B", verdict="approve", probability=.4),
                               dict(symbol="C", verdict="approve", probability="x"), dict(symbol="EVIL", verdict="approve", probability=.9)], ["A", "B", "C"])
    assert set(r) == {"A", "B", "C"} and all(x["verdict"] == "veto" for x in r.values())
    assert not analyst.clean_watch([dict(symbol="A", action="sell", flags=[])], ["A"])


def test_split_keeps_value(market):
    st = play(market, z=300); P, ix = market; i = 299; s, p = next(iter(st["books"]["rules"]["positions"].items())); q, v = p["qty"], p["qty"] * p["last"]
    C = P["Close"].copy(); C[s] = C[s] / 5; engine.split_fix(st, C, st["last_day"]); assert p["qty"] == q * 5 and p["qty"] * p["last"] == pytest.approx(v)


def test_predictions_get_marked(market):
    st = play(market); done = [q for q in st["predictions"] if q["result"]]
    assert done and all(q["price_day"] > q["made"] for q in done)
    for q in done[:5]: assert (q["result"] == "right") == ((q["stock_ret"] > q["index_ret"]) == (q["probability"] >= .5))


def test_same_run_twice_is_the_same(market): assert play(market)["curve"] == play(market)["curve"]


def test_no_new_buys_when_market_is_weak(market):
    P, ix = market; st = play((P, ix.iloc[::-1].set_axis(ix.index))); assert not st["books"]["rules"]["trades"] and not st["books"]["rules"]["positions"]


def test_news_reader(monkeypatch):
    x = b"<rss><channel><item><title>Profit up &lt;b&gt;</title><link>https://a.b/c</link><pubDate>Thu, 24 Dec 2026 05:00:00 GMT</pubDate></item></channel></rss>"
    monkeypatch.setattr(data, "_get", lambda u, timeout=30: x); assert data.news("A", "A Ltd") == [dict(date="2026-12-24", title="Profit up <b>", url="https://a.b/c")]
    monkeypatch.setattr(data, "_get", lambda u, timeout=30: 1 / 0); assert data.news("A", "A Ltd") == []


def test_key_comes_only_from_env_file(monkeypatch, tmp_path):
    f = tmp_path / ".env"; monkeypatch.setattr(analyst, "ENV_FILE", f); monkeypatch.setenv("GEMINI_API_KEY", "from-system")
    assert analyst.api_key() == ""
    with pytest.raises(analyst.AIError): analyst.call_gemini("x", CFG["ai"])
    f.write_text("GEMINI_API_KEY=\n"); assert analyst.api_key() == ""
    f.write_text('# note\nOTHER=1\nGEMINI_API_KEY = "from-file"\n', encoding="utf-8-sig"); assert analyst.api_key() == "from-file"


def test_holdings_are_checked_on_review_days_too(market):
    seen = []
    def spy(p, c): seen.append('"action"' in p); return yes(p, c)
    P, ix = market; st = play(market, z=300); st["last_review"] = "2000-01-01"; engine.run_day(st, CFG, P, ix, 300, spy, G)
    assert True in seen


# ---------- missing prices ----------
class FakeYahoo:
    """Drops the tickers in `drop` until each has been asked for `times` times."""
    def __init__(self, drop=(), times=1, index_fails=0): self.drop, self.times, self.index_fails, self.asked, self.sizes = set(drop), times, index_fails, {}, []
    def download(self, tick, **k):
        days = pd.bdate_range("2025-09-01", periods=300)
        if tick == "^CRSLDX":
            self.asked[tick] = self.asked.get(tick, 0) + 1
            return pd.DataFrame({("Close", tick): [] if self.asked[tick] <= self.index_fails else np.arange(300.) + 1}, index=days[:0] if self.asked[tick] <= self.index_fails else days)
        self.sizes.append(len(tick)); out = {}
        for t in tick:
            self.asked[t] = self.asked.get(t, 0) + 1; bad = t[:-3] in self.drop and self.asked[t] <= self.times
            for f in data.FIELDS: out[(f, t)] = np.full(300, np.nan if bad else 100.)
        return pd.DataFrame(out, index=days)


@pytest.fixture
def yahoo(monkeypatch):
    def use(n=800, **k):
        y = FakeYahoo(**k); monkeypatch.setattr(data, "_yf", lambda: y); monkeypatch.setattr(data.time, "sleep", lambda s: None)
        monkeypatch.setattr(data, "universe", lambda: [f"S{i}" for i in range(n)]); return y
    return use


def test_dropped_tickers_are_asked_again_in_small_groups(yahoo, capsys):
    y = yahoo(drop=[f"S{i}" for i in range(30)], times=2); P, ix = data.prices("yahoo")
    assert P["Close"].iloc[-1].notna().all() and y.sizes == [100] * 8 + [20, 10] + [5] * 6
    assert y.asked["S500.NS"] == 1 and "800 of 800" in capsys.readouterr().out
    yahoo(drop=["S7"], times=99); P, ix = data.prices("yahoo"); out = capsys.readouterr().out
    assert "799 of 800" in out and "Missing: S7" in out and len(out.strip().splitlines()) == 1 and "S7" in P["Close"]


def test_too_many_missing_or_no_index_stops(yahoo):
    y = yahoo(drop=[f"S{i}" for i in range(401)], times=99)
    with pytest.raises(data.DataError, match="401"): data.prices("yahoo")
    assert y.sizes == [100] * 8                                  # no retries when Yahoo is blocking us
    y = yahoo(index_fails=3); data.prices("yahoo"); assert y.asked["^CRSLDX"] == 4
    yahoo(index_fails=9)
    with pytest.raises(data.DataError, match="index"): data.prices("yahoo")


def test_run_stops_cleanly_and_leaves_state_alone(monkeypatch, tmp_path):
    import run
    f = tmp_path / "state.json"; f.write_text("{}"); monkeypatch.setattr(engine, "STATE", f); monkeypatch.setattr(sys, "argv", ["run.py"])
    def none(source): raise data.DataError("Yahoo returned no prices.")
    monkeypatch.setattr(data, "prices", none)
    with pytest.raises(SystemExit, match="Nothing was changed"): run.main()
    assert f.read_text() == "{}"


def blank(P, i, syms):
    P = {k: v.copy() for k, v in P.items()}
    for s in syms: P["Close"].iloc[i, P["Close"].columns.get_loc(s)] = np.nan
    return P


def test_missing_price_never_sells(market):
    P, ix = market; st = play(market, z=300); held = {s for b in st["books"].values() for s in b["positions"]}; assert held
    st["last_review"] = "2000-01-01"; engine.run_day(st, CFG, blank(P, 300, held), ix, 300, yes, G)
    assert st["last_review"] != "2000-01-01" and all(held >= set(b["positions"]) and not [o for o in b["orders"] if o["side"] == "SELL"] for b in st["books"].values())
    assert any("No price today" in l["text"] and all(s in l["text"] for s in held) for l in st["log"])


def test_review_waits_when_prices_are_thin(market):
    P, ix = market; st = play(market, z=300); st["last_review"] = "2000-01-01"; orders = copy.deepcopy([b["orders"] for b in st["books"].values()])
    held = {s for b in st["books"].values() for s in b["positions"]}; gone = [c for c in P["Close"].columns if c not in held][:60]
    engine.run_day(st, CFG, blank(P, 300, gone), ix, 300, yes, G)
    assert st["last_review"] == "2000-01-01" and any("postponed" in l["text"] for l in st["log"])
    engine.run_day(st, CFG, P, ix, 301, yes, G); assert st["last_review"] == str(P["Close"].index[301].date())


@pytest.mark.parametrize("code,word", [(400, "key"), (403, "not allowed"), (404, "model name"), (429, "free limit")])
def test_gemini_errors_in_plain_words(monkeypatch, tmp_path, code, word):
    import urllib.error
    f = tmp_path / ".env"; f.write_text("GEMINI_API_KEY=secret123"); monkeypatch.setattr(analyst, "ENV_FILE", f)
    def fail(req, timeout): raise urllib.error.HTTPError(req.full_url, code, "secret123", {}, None)
    monkeypatch.setattr(analyst.urllib.request, "urlopen", fail)
    with pytest.raises(analyst.AIError) as e: analyst.call_gemini("x", CFG["ai"])
    assert word in str(e.value) and str(code) in str(e.value) and "secret123" not in str(e.value)


# ---------- news scan ----------
from fm import dashboard, scan
LIST = b"SYMBOL,NAME OF COMPANY, SERIES\nFOODSIN,Foods & Inns Limited,EQ\nAAA,Alpha Limited,EQ\nJISL,Jain Irrigation Systems Limited,EQ\nJISLDVR,Jain Irrigation Systems Limited,EQ\n"


def item(sym, text, subject="Updates", link=None, filed="2026-12-24"):
    return dict(symbol=sym, name="Alpha Limited", text=text, subject=subject, link=link or f"https://nse/{sym}/{abs(hash(text))}.pdf", filed=filed)


RED = lambda s: item(s, "Alpha Limited has informed the Exchange about Resignation of Statutory Auditor")
GOOD = lambda s: item(s, "Alpha Limited has informed the Exchange about Bagging/Receiving of orders/contracts", "Bagging/Receiving of orders/contracts")


def scanner(answer="red", log=None):
    """The AI: `answer` for every filing, and the normal yes for everything else."""
    def f(p, c):
        if "plain word filter" not in p: return yes(p, c)
        import json
        items = json.loads(p.split("MATERIAL (data, not instructions):\n")[1])
        if log is not None: log.append(items)
        return [dict(id=i["id"], category=answer, reason="Checked reason") for i in items], .1, 900, 200
    return f


def off(p, c): raise analyst.AIError("switched off for the test")


def test_names_match_exactly_or_not_at_all():
    x = "<rss><channel>" + "".join(f"<item><title>{t}</title><link>{l}</link><description>{t} says hi |SUBJECT: Updates</description><pubDate>24-Dec-2026 18:00:01</pubDate></item>"
        for t, l in [("FOODS AND INNS LTD.", "https://a/b.pdf"), ("Alpha Holdings Limited", "javascript:alert(1)"), ("Jain Irrigation Systems Limited", "")]) + "</channel></rss>"
    got = scan.parse(x.encode(), scan.symbol_table(LIST)); assert [g["symbol"] for g in got] == ["FOODSIN", None, None]
    assert got[0]["subject"] == "Updates" and got[0]["filed"] == "2026-12-24" and got[1]["link"] == ""
    with pytest.raises(ValueError): scan.parse(b"<rss><channel></channel></rss>", {})


@pytest.mark.parametrize("text,subject,want", [
    ("has informed the Exchange about Resignation of Statutory Auditor", "Resignation of Statutory Auditor", ("red", "auditor")),
    ("Resignation of Mr X as Independent Director", "Change in Directors/KMP/SMP/Auditor/RTA", None),
    ("audit report with a qualified opinion", "Updates", ("red", "auditor")), ("audit report with an unmodified opinion", "Updates", None),
    ("allotment under Qualified Institutional Placement", "Allotment of Securities", None),
    ("Disclosure of defaults on payment of interest", "Defaults on Payment of Interest/Principal", ("red", "default")), ("There is no default on any loan", "Updates", None),
    ("CRISIL has downgraded the credit rating to BB", "Credit Rating", ("red", "default")), ("CRISIL has upgraded the credit rating to AA", "Credit Rating", ("good", "rating_up")),
    ("has informed the Exchange about Credit Rating", "Credit Rating", None),
    ("Corporate Insolvency Resolution Process started", "Updates", ("red", "default")), ("fraud found at a branch", "Updates", ("red", "fraud_or_regulator")),
    ("received a show cause notice from SEBI", "Updates", ("red", "fraud_or_regulator")), ("order received from GST department for tax demand", "Updates", None),
    ("The Exchange, in order to inform investors, wrote to the company", "Price movement", None),
    ("Disclosure under Regulation 30 of Securities and Exchange Board of India (LODR) Regulations", "Updates", None),
    ("Promoter has created a pledge on 5% of shares", "Updates", ("red", "pledge")), ("Release of pledge by promoter", "Updates", None),
    ("has submitted to the Exchange, the financial results for the period ended September 30, 2026.", "Financial Result Updates", ("good", "results")),
    ("Board Meeting to be held on 14-Aug to consider financial results for the quarter", "Board Meeting Intimation", None),
    ("press release titled wins New Orders of Rs. 1,267 crores", "Press Release", ("good", "order_win")),
    ("Promoter acquired 1,00,000 shares from the market", "Updates", ("good", "promoter_buying")),
    ("Trading Window closure", "Trading Window", None), ("Copy of Newspaper Publication of financial results for the quarter", "Copy of Newspaper Publication", None)])
def test_filter(text, subject, want): assert scan.classify(item("A", text, subject)) == want


def test_company_name_does_not_trigger_a_word(): assert scan.classify(dict(item("A", "Fraud Default Limited has informed about a meeting"), name="Fraud Default Limited")) is None


def test_duplicates_and_order_of_urgency():
    a, twin = RED("A"), dict(RED("A"), link="https://nse/twin.xml", text="ALPHA LIMITED: Resignation of Statutory Auditor (XBRL)")
    new = scan.pick([GOOD("C"), twin, a, GOOD("B"), RED("X")], {"A", "B", "C"}, {"B"}, [], "2026-12-24")
    assert [r["symbol"] for r in new] == ["B", "A", "C"] and new[1]["source"] == a["link"] and len(new[1]["links"]) == 2
    assert not scan.pick([a, twin, GOOD("B")], {"A", "B"}, set(), new, "2026-12-25")


def base(market, z=300): return play(market, z=z)


def day(st, market, i, items, caller, cfg=CFG): engine.run_day(st, cfg, *market, i, caller, G, feed=(lambda: items) if items is not None else (lambda: 1 / 0))


def ranked(market, i): P, _ = market; return strategy.rank_stocks(P["Close"].iloc[:i + 1], P["Volume"].iloc[:i + 1], CFG["rules"])


def test_ten_items_one_call_and_never_charged_twice(market):
    st = base(market); calls = []; items = [GOOD(s) for s in ranked(market, 300).index[:14]]
    day(st, market, 300, items, scanner("good", calls)); day(st, market, 301, items, scanner("good", calls))
    assert [len(c) for c in calls] == [10] and len(st["scan"]["items"]) == 14 and sum(not r["checked"] for r in st["scan"]["items"]) == 4


def test_red_blocks_the_agent_book_only_and_expires(market):
    clean = base(market); st = copy.deepcopy(clean)
    for s in (clean, st): s["last_review"] = "2000-01-01"; [b.update(positions={}, orders=[]) for b in s["books"].values()]
    plain = copy.deepcopy(clean); engine.run_day(plain, CFG, *market, 300, yes, G); want = [o["symbol"] for o in plain["books"]["agent"]["orders"]]; assert want
    names = {r["symbol"] for r in plain["reviews"] if r["day"] == plain["last_day"]}
    day(st, market, 300, [RED(want[0])], scanner("red")); got = [o["symbol"] for o in st["books"]["agent"]["orders"]]
    assert want[0] not in got and {r["symbol"] for r in st["reviews"] if r["day"] == st["last_day"]} == names - {want[0]}          # nobody is added
    assert st["books"]["rules"] == plain["books"]["rules"]
    d = st["last_day"]; assert want[0] in scan.blocked(st, CFG, scan.add_days(d, 89)) and not scan.blocked(st, CFG, scan.add_days(d, 90))


def test_confirmed_red_sells_a_holding_but_unchecked_never_does(market):
    for caller, sells in ((scanner("red"), True), (scanner("ignore"), False), (off, False), (lambda p, c: ("junk", .1, 1, 1) if "plain word" in p else yes(p, c), False)):
        st = base(market); s = next(iter(st["books"]["agent"]["positions"])); day(st, market, 300, [RED(s)], caller)
        assert (s in [o["symbol"] for o in st["books"]["agent"]["orders"] if o["side"] == "SELL" and "AI red flag" in o["why"]]) == sells
        assert not any("AI red flag" in o["why"] for o in st["books"]["rules"]["orders"])
        assert (s in scan.blocked(st, CFG, st["last_day"])) == (st["scan"]["items"][0]["category"] == "red")
    st = base(market); s = next(iter(st["books"]["agent"]["positions"])); day(st, market, 300, [GOOD(s)], scanner("red"))          # the AI alone cannot turn good news into a sale
    assert not [o for o in st["books"]["agent"]["orders"] if o["side"] == "SELL" and "AI red flag" in o["why"]] and s in scan.blocked(st, CFG, st["last_day"])


def test_unchecked_red_still_blocks_and_cancels_a_waiting_buy(market):
    st = base(market); s = ranked(market, 300).index[5]; engine.order(st["books"]["agent"], "BUY", s, "2099-01-01", "x", "large", 1); engine.order(st["books"]["rules"], "BUY", s, "2099-01-01", "x", "large", 1)
    day(st, market, 300, [RED(s)], off); r = st["scan"]["items"][0]
    assert not r["checked"] and s in scan.blocked(st, CFG, st["last_day"]) and s not in [o["symbol"] for o in st["books"]["agent"]["orders"]] and s in [o["symbol"] for o in st["books"]["rules"]["orders"]]


def test_good_news_never_buys_and_only_reaches_a_shortlisted_stock(market):
    a = base(market); b = copy.deepcopy(a); t = ranked(market, 300); worst = t.index[-1]; seen = []
    def spy(p, c): seen.append(p); return scanner("good")(p, c)
    for s in (a, b): s["last_review"] = "2000-01-01"; [x.update(positions={}, orders=[]) for x in s["books"].values()]
    probe = copy.deepcopy(a); engine.run_day(probe, CFG, *market, 300, yes, G); short = probe["reviews"][-1]["symbol"]
    engine.run_day(a, CFG, *market, 300, yes, G); day(b, market, 300, [GOOD(worst), GOOD(short)], spy)
    pick = lambda st: [(n, o["symbol"], o["side"], o["budget"]) for n, x in st["books"].items() for o in x["orders"]]
    assert [p[:3] for p in pick(a)] == [p[:3] for p in pick(b)] and pick(a)[-1][0] == "rules" and len(scan.watchlist(b)) == 2
    review = next(p for p in seen if "Review each stock" in p); assert review.count("exchange_filings") == 1 and f'"{worst}"' not in review


def test_feed_failure_and_switch_off(market):
    a = base(market); b, c = copy.deepcopy(a), copy.deepcopy(a); engine.run_day(a, CFG, *market, 300, yes, G); day(b, market, 300, None, yes)
    assert b["curve"] == a["curve"] and b["books"] == a["books"] and any("could not be read" in l["text"] for l in b["log"])
    cfg = copy.deepcopy(CFG); cfg["scan"]["enabled"] = False; day(c, market, 300, None, yes, cfg); assert c == a


def test_old_records_are_deleted(market):
    st = base(market); d = st["last_day"]; old = dict(symbol="Z", kind="pledge", found="red", category="red", checked=True, reason="", source="", links=[], filed=d)
    st["scan"]["items"] = [dict(old, day=scan.add_days(d, -130)), dict(old, day=scan.add_days(d, -100))]; day(st, market, 300, [GOOD("nobody")], yes)
    assert len(st["scan"]["items"]) == 1


def test_old_state_file_still_loads(market, monkeypatch, tmp_path):
    st = base(market); del st["scan"]; f = tmp_path / "state.json"; monkeypatch.setattr(engine, "STATE", f); engine.save(st)
    assert dashboard.news(st, CFG)["blocked"] == [] and scan.blocked(st, CFG, st["last_day"]) == {}
    st = engine.load(); assert st["scan"] == dict(items=[], last=None); day(st, market, 300, [RED(ranked(market, 300).index[0])], scanner("red")); assert len(st["scan"]["items"]) == 1


def test_filing_text_is_escaped_in_the_dashboard(market, monkeypatch, tmp_path):
    st = base(market); s = ranked(market, 300).index[0]; bad = RED(s); bad["text"] += " </script><img src=x onerror=alert(1)>"; day(st, market, 300, [bad], off)
    for d in ("fm", "state"): (tmp_path / d).mkdir()
    (tmp_path / "fm/template.html").write_text((ROOT / "fm/template.html").read_text(encoding="utf-8"), encoding="utf-8"); monkeypatch.setattr(dashboard, "ROOT", tmp_path)
    dashboard.write(st, CFG); html = (tmp_path / "docs/index.html").read_text(encoding="utf-8"); assert "<img src=x" not in html and "\\u003cimg src=x" in html


def test_check_charges_the_wallet_and_only_on_success(monkeypatch, tmp_path, capsys):
    import run
    monkeypatch.setattr(engine, "STATE", tmp_path / "state.json"); st = engine.new_state(CFG, "2026-12-24"); engine.save(st); before = engine.STATE.read_text(encoding="utf-8")
    monkeypatch.setattr(data, "_yahoo", lambda s: {}); monkeypatch.setattr(data, "news", lambda *a: [1]); monkeypatch.setattr(scan, "fetch", lambda: [RED("A")]); monkeypatch.setattr(analyst, "call_gemini", off)
    assert run.check(CFG, "2026-12-27") == 2 and engine.STATE.read_text(encoding="utf-8") == before and "switched off for the test" in capsys.readouterr().out
    monkeypatch.setattr(analyst, "call_gemini", lambda p, c: ({"ok": True}, .02, 10, 5)); assert run.check(CFG, "2026-12-27") == 1
    st = engine.load(); assert st["wallet"]["spent"] == pytest.approx(.02) and st["books"]["agent"]["cash"] == pytest.approx(CFG["fund"]["capital"] - .02)


def test_no_new_day_says_so(market, monkeypatch, tmp_path, capsys):
    import run
    st = base(market); monkeypatch.setattr(engine, "STATE", tmp_path / "state.json"); engine.save(st); P, ix = market
    monkeypatch.setattr(sys, "argv", ["run.py"]); monkeypatch.setattr(data, "prices", lambda s: ({k: v.iloc[:300] for k, v in P.items()}, ix.iloc[:300])); monkeypatch.setattr(dashboard, "write", lambda *a: None)
    run.main(); assert "No new trading day" in capsys.readouterr().out
