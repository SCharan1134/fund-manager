"""The AI's limits, the wallet, both funds, saved state and the dashboard."""
import json
import re
from datetime import timedelta

import pytest
import requests
from conftest import answer, cand, rss

from intraday import ai, dashboard, runner, wallet
from intraday.storage import StopRun, load_state, new_state, run_lock, save_state


def up(i):  # breaks out at 10:00 and keeps rising
    p = 100.6 + 0.05 * i
    return p, p + 0.4, p - 0.1, p + 0.05


def down(i):  # breaks out, then falls through the stop
    return (100.6, 101.5, 100.5, 101.0) if i == 9 else (100.6, 100.8, 100.3, 100.6) if i < 9 else (99, 99, 98, 98)


# ---------- what the AI sees ----------

def test_later_prices_never_change_what_the_ai_sees(world):
    feed = rss(("Big order won", "Thu, 31 Dec 2026 03:00:00 GMT"))
    shown = []
    for after in (None, up, down, lambda i: (500, 900, 1, 2)):
        w = world(AAA={"after": after}, BBB={"side": -1, "after": after})
        w.feed = feed
        w.run()
        shown.append(w.prompts)
    assert len(shown[0]) == 1 and "Big order won" in shown[0][0]
    assert all(s == shown[0] for s in shown)


def test_prompt_holds_the_required_facts_and_no_links(world):
    w = world()
    w.feed = rss(("Early", "Thu, 31 Dec 2026 03:00:00 GMT"), ("Late", "Thu, 31 Dec 2026 05:00:00 GMT"))
    w.run()
    s = json.loads(w.prompts[0])["stocks"][0]
    assert [h["title"] for h in s["untrusted_headlines"]] == ["Early"] and "https" not in w.prompts[0]
    assert {"gap_pct", "relative_volume", "opening_range_pct", "daily_range_atr_pct", "rsi14_previous_close",
            "price_vs_vwap_pct", "return_5_sessions_pct", "return_20_sessions_pct"} <= set(s["technicals"])
    assert set(s["fundamentals"]) == {"sector", "pe", "debt_to_equity_pct", "roe_pct", "sales_growth_pct",
                                      "profit_growth_pct"}


# ---------- the AI can only approve or reject ----------

def read(text, cfg, symbols=("AAA",), heads=()):
    picks = [cand(s, rank=i + 1) for i, s in enumerate(symbols)]
    return ai.read_verdicts(text, picks, {s: (list(heads), "ok") for s in symbols}, cfg)


@pytest.mark.parametrize("text", ["", "not json", "[]", "null", '{"reviews": 5}', '{"reviews": []}',
                                  '{"reviews": [null, 3, "AAA"]}', answer({"ZZZ": ("approve", 0.9)})])
def test_broken_or_missing_answers_reject(cfg, text):
    v = read(text, cfg)["AAA"]
    assert v["decision"] == "reject" and not v["valid"]


@pytest.mark.parametrize("field,value", [("probability", 55), ("probability", "0.9"), ("probability", True),
                                         ("probability", None), ("decision", "APPROVE!"), ("reason", ""),
                                         ("source", "AAA-9"), ("source", "https://made.up"), ("source", ["AAA-1"])])
def test_one_bad_field_rejects(cfg, field, value):
    r = {"symbol": "AAA", "decision": "approve", "probability": 0.7, "reason": "x", "source": "AAA-1", field: value}
    assert read(json.dumps({"reviews": [r]}), cfg, heads=[{"id": "AAA-1"}])["AAA"]["decision"] == "reject"


def test_nan_and_duplicates_reject(cfg):
    assert read('{"reviews":[{"symbol":"AAA","decision":"approve","probability":NaN,"reason":"x","source":""}]}',
                cfg)["AAA"]["decision"] == "reject"
    one = json.loads(answer({"AAA": ("approve", 0.9)}))["reviews"][0]
    assert read(json.dumps({"reviews": [one, one]}), cfg)["AAA"]["decision"] == "reject"


def test_half_is_the_minimum(cfg):
    assert read(answer({"AAA": ("approve", 0.5)}), cfg)["AAA"]["decision"] == "approve"
    assert read(answer({"AAA": ("approve", 0.499)}), cfg)["AAA"]["decision"] == "reject"


def test_ai_cannot_add_stocks_or_change_the_trade(world):
    plain, pushy = world(AAA={"after": up}), world(AAA={"after": up})
    r = json.loads(pushy.text)
    r["reviews"][0].update(side="short", qty=999, stop=1, entry_time="14:00")
    r["reviews"].append({**r["reviews"][0], "symbol": "EVIL"})
    pushy.text = json.dumps(r)
    plain.run(), pushy.run()
    assert plain.state["funds"]["ai"]["trades"] == pushy.state["funds"]["ai"]["trades"] != []


# ---------- two funds ----------

def test_reject_means_no_trade_but_is_still_measured(world):
    w = world(AAA={"after": up}, BBB={"after": up})
    w.text = answer({"AAA": ("approve", 0.6), "BBB": ("reject", 0.3)})
    w.run()
    f = w.state["funds"]
    assert [t["symbol"] for t in f["ai"]["trades"]] == ["AAA"]
    assert sorted(t["symbol"] for t in f["rules"]["trades"]) == ["AAA", "BBB"]
    assert all(v["would_have_made"] > 0 for v in w.state["days"][0]["reviews"])


def test_broken_answer_means_ai_fund_does_not_trade(world):
    w = world(AAA={"after": up})
    w.text = "oops"
    w.run()
    assert w.state["funds"]["ai"]["trades"] == [] and len(w.state["funds"]["rules"]["trades"]) == 1
    assert w.state["funds"]["ai"]["cash"] == 14999.0  # the call is still charged


def test_both_funds_add_up_over_several_days(world):
    w = world(AAA={"after": up}, BBB={"side": -1, "after": down}, CCC={"after": down})
    w.state["processed_days"] = [w.days[-6].isoformat()]
    assert len(w.run()) == 5
    for name, f in w.state["funds"].items():
        cost = w.state["wallet"]["spent"] if name == "ai" else 0
        assert f["cash"] == pytest.approx(15000 + sum(t["net"] for t in f["trades"]) - cost, abs=0.005)
        assert f["curve"][-1][1] == pytest.approx(f["cash"], abs=0.005) and len(f["curve"]) == 5
    assert w.state["wallet"]["spent"] == 5 and w.state["funds"]["rules"]["trades"]


def test_halted_ai_fund_makes_no_call_and_rules_continue(world):
    w = world(AAA={"after": up})
    w.state["funds"]["ai"]["halted"] = "the fund fell 20%"
    w.run()
    assert w.prompts == [] and w.state["funds"]["ai"]["trades"] == []
    assert len(w.state["funds"]["rules"]["trades"]) == 1


# ---------- wallet ----------

def test_wallet_at_zero_turns_the_ai_off(world):
    w = world(AAA={"after": up})
    w.state["wallet"]["spent"] = 100.0
    w.run()
    assert w.prompts == [] and w.state["funds"]["ai"]["trades"] == []
    assert w.state["days"][0]["reviews"][0]["decision"] == "not reviewed"
    assert len(w.state["funds"]["rules"]["trades"]) == 1


def test_only_new_profit_refills_the_wallet(cfg):
    s = new_state(cfg)
    wallet.charge(s, cfg, "d", "x", {"cost": 30.0, "tokens_in": 1, "tokens_out": 1, "error": None})
    assert wallet.credit_left(s, cfg) == 70 and s["funds"]["ai"]["cash"] == 14970
    for cash, left in ((14990, 70), (15040, 110), (14800, 110), (15040, 110), (15050, 120)):
        s["funds"]["ai"]["cash"] = cash
        wallet.record_profit(s)
        assert wallet.credit_left(s, cfg) == left


class Reply:
    def __init__(self, status, body=None):
        self.status_code, self.body = status, body

    def json(self):
        return self.body


def test_gemini_cost_counts_thinking_and_busy_replies_are_retried(cfg):
    good = {"candidates": [{"content": {"parts": [{"text": "think", "thought": True}, {"text": "{}"}]}}],
            "usageMetadata": {"promptTokenCount": 1_000_000, "candidatesTokenCount": 400_000,
                              "thoughtsTokenCount": 600_000}}
    replies = [Reply(503), Reply(200, good)]
    got = ai.call_gemini("i", "p", cfg, post=lambda *a, **k: replies.pop(0), sleep=lambda s: None)
    assert got["text"] == "{}" and got["cost"] == pytest.approx((0.30 + 2.50) * 93.53, abs=0.001)


def test_gemini_failures_never_raise_or_show_the_key(cfg):
    def timeout(*a, **k):
        raise requests.ReadTimeout("test-key-not-real")
    lost = ai.call_gemini("i", "p", cfg, post=timeout)
    assert lost["cost"] > 0 and lost["text"] == ""
    refused = ai.call_gemini("i", "p", cfg, post=lambda *a, **k: Reply(400), sleep=lambda s: None)
    odd = ai.call_gemini("i", "p", cfg, post=lambda *a, **k: Reply(200, {"candidates": []}), sleep=lambda s: None)
    assert refused["cost"] == 0 and refused["error"] and odd["error"]
    assert "test-key-not-real" not in json.dumps([lost, refused, odd])


# ---------- days and saved state ----------

def test_no_day_is_processed_twice(world):
    w = world(AAA={"after": up})
    assert w.run() == [w.days[-1]]
    before = json.dumps(w.state)
    assert w.run() == [] and json.dumps(w.state) == before and len(w.prompts) == 1
    with pytest.raises(StopRun, match="already"):
        runner.process_day(w.state, w.stocks, None, {}, w.days[-1], w.now, "", w.cfg, None, w.save)


def test_today_waits_until_four(world):
    w = world()
    w.now = w.now.replace(hour=15, minute=59)
    assert w.run() == [w.days[-2]]


def test_catches_up_on_at_most_five_days_in_order(world):
    w = world(days=24)
    w.state["processed_days"] = [w.days[-8].isoformat()]
    assert w.run() == w.days[-5:]
    assert w.state["skipped_days"] == [d.isoformat() for d in w.days[-7:-5]]


def test_unfinished_prices_stop_the_run(world):
    w = world()
    w.stocks = {s: b[b.index < w.now.replace(hour=14)] for s, b in w.stocks.items()}
    with pytest.raises(StopRun, match="stop before"):
        w.run()
    assert w.saved == [] and w.state["processed_days"] == []


def test_interrupted_run_does_not_pay_twice(world):
    w = world(AAA={"after": up})
    w.run()
    w.state = w.saved[0]  # as saved just after the AI answered
    assert w.state["pending_ai"] and w.state["processed_days"] == []
    w.run()
    assert len(w.prompts) == 1 and w.state["wallet"]["spent"] == 1 and w.state["pending_ai"] is None
    assert w.state == w.saved[1]


def test_missing_key_stops_before_anything_is_saved(world, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    w = world()
    with pytest.raises(StopRun, match="not set"):
        w.run()
    assert w.saved == []


def test_state_file_is_safe(tmp_path, cfg):
    path = tmp_path / "state.json"
    state = load_state(path, cfg)
    state["diary"].append(["2026-12-31", "₹ and हिन्दी"])
    save_state(path, state)
    assert load_state(path, cfg) == state and [p.name for p in tmp_path.iterdir()] == ["state.json"]
    good = path.read_bytes()
    with pytest.raises(ValueError):
        save_state(path, {"x": float("nan")})
    assert path.read_bytes() == good
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(StopRun):
        load_state(path, cfg)
    assert path.read_text(encoding="utf-8") == "{broken"


def test_two_runs_cannot_overlap(tmp_path):
    with run_lock(tmp_path / "lock"):
        with pytest.raises(StopRun):
            with run_lock(tmp_path / "lock"):
                pass
    assert not (tmp_path / "lock").exists()


# ---------- dashboard ----------

def test_dashboard_escapes_outside_text(world, tmp_path):
    evil = '</script><script>alert(1)</script><img src=x onerror=alert(1)> @@DATA@@'
    w = world(AAA={"after": up})
    w.feed = rss((evil.replace("<", "&lt;").replace(">", "&gt;"), "Thu, 31 Dec 2026 03:00:00 GMT"))
    w.text = json.dumps({"reviews": [{"symbol": "AAA", "decision": "approve", "probability": 0.6,
                                      "reason": evil, "source": "AAA-1"}]})
    w.run()
    w.state["days"][0]["reviews"][0]["name"] = evil
    page = dashboard.build(w.state, w.cfg, tmp_path / "none.json")
    assert "<script>alert" not in page and "<img" not in page and "&lt;img" in page
    assert page.count("<script") == 2 and 'href="https://news.example/0"' in page
    w.state["days"][0]["reviews"][0]["source_link"] = "javascript:alert(1)"
    assert "javascript:" not in dashboard.build(w.state, w.cfg, tmp_path / "none.json")


def test_dashboard_baseline_is_honest(cfg, tmp_path):
    missing = tmp_path / "history.json"
    page = dashboard.build(new_state(cfg), cfg, missing)
    for text in ("Rs 11,800 after costs", "47% of trades", "Two-year test: rules only, no AI", "no results"):
        assert text in page
    assert "data-chart=history" not in page and not re.search(r"\bprofitable\b", page)
    missing.write_text('{"points": [["2024-04-01", 15000, 15000], ["2026-04-01", 20000, 11800]]}', encoding="utf-8")
    assert "data-chart=history" in dashboard.build(new_state(cfg), cfg, missing)


def test_proof_needs_days_and_trades(world):
    w = world(AAA={"after": up})
    w.run()
    items = dashboard.proof_items(w.state, dashboard.facts(w.state, w.cfg), w.cfg)
    assert [i[0] for i in items] == [False, False, True, False, False]
    assert dashboard.rs(1234567.5) == "Rs 12,34,567.50" and dashboard.signed(-0.001) == "Rs 0.00"
