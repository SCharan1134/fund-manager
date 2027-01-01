"""Entries, stops, exits, charges and limits."""
import pytest
from conftest import cand, day_bars

from intraday.costs import charges
from intraday.simulate import Account, compare, run_day

S = 0.0005


def go(cfg, specs, c=None, cash=15000.0, **acc):
    c = c or cand()
    return run_day([c], {c.symbol: day_bars(specs)}, Account(cash, acc.pop("day_start", cash), 15000.0, **acc), cfg)


def test_breakout_entry_and_310_exit(cfg):
    a = go(cfg, {"10:00": (100.5, 101.5, 100.4, 101.2), "15:10": (104, 105, 90, 91)})
    t = a.trades[0]
    assert (t["entry_time"], t["exit_time"], t["exit_reason"]) == ("10:00", "15:10", "3:10 close")
    assert t["entry"] == pytest.approx(101 * (1 + S)) and t["exit"] == pytest.approx(104 * (1 - S))
    assert not a.open


def test_touching_the_level_is_not_a_break(cfg):
    assert go(cfg, {"10:00": (100, 101.0, 99.5, 100)}).trades == []


def test_open_beyond_level_fills_at_worse_price(cfg):
    t = go(cfg, {"09:30": (102, 103, 101.8, 102.5)}).trades[0]
    assert t["entry"] == pytest.approx(102 * (1 + S))


def test_stop(cfg):
    t = go(cfg, {"10:00": (100.5, 101.5, 100.4, 101), "10:30": (100, 100.2, 98.5, 99.8)}).trades[0]
    assert t["exit_reason"] == "stop" and t["exit"] == pytest.approx(99 * (1 - S)) and t["net"] < 0


def test_entry_and_stop_in_same_bar_is_a_loss(cfg):
    t = go(cfg, {"10:00": (100, 104, 98.9, 103.9)}).trades[0]
    assert t["entry_time"] == t["exit_time"] == "10:00"
    assert t["exit"] == pytest.approx(99 * (1 - S)) and t["net"] < 0


def test_gap_past_stop_fills_at_worse_price(cfg):
    t = go(cfg, {"10:00": (100.5, 101.5, 100.4, 101), "10:05": (97, 103, 96, 102)}).trades[0]
    assert t["exit_reason"] == "gap past stop" and t["exit"] == pytest.approx(97 * (1 - S))


def test_short_profit_stop_and_gaps(cfg):
    c = cand(side=-1)
    win = go(cfg, {"10:00": (99.5, 99.6, 98.5, 98.8), "15:10": (95, 96, 94, 95)}, c).trades[0]
    assert win["side"] == "short" and win["net"] > 0
    assert win["entry"] == pytest.approx(99 * (1 - S)) and win["exit"] == pytest.approx(95 * (1 + S))
    lose = go(cfg, {"10:00": (98, 98.2, 97.5, 98), "10:05": (103, 104, 102, 103)}, c).trades[0]
    assert lose["entry"] == pytest.approx(98 * (1 - S)) and lose["exit"] == pytest.approx(103 * (1 + S))
    tie = go(cfg, {"10:00": (100, 101.2, 98, 98.1)}, c).trades[0]
    assert tie["exit"] == pytest.approx(101 * (1 + S)) and tie["net"] < 0


@pytest.mark.parametrize("when,count", [("11:25", 1), ("11:30", 0), ("14:00", 0)])
def test_1130_cutoff(cfg, when, count):
    assert len(go(cfg, {when: (100.5, 102, 100.4, 101.5)}).trades) == count


def test_missing_310_bar_uses_last_price_before_it(cfg):
    bars = day_bars({"10:00": (100.5, 101.5, 100.4, 101.2), "15:05": (102, 102.2, 101.9, 102.1)})
    bars = bars[bars.index.strftime("%H:%M") != "15:10"]
    t = run_day([cand()], {"AAA": bars}, Account(15000.0, 15000.0, 15000.0), cfg).trades[0]
    assert t["exit"] == pytest.approx(102.1 * (1 - S))


def test_charges_by_hand_and_brokerage_cap(cfg):
    brokerage, exchange, sebi = 1.5 + 1.53, 10100 * 0.0000307, 10100 * 0.000001
    expected = (brokerage + exchange + sebi) * 1.18 + 5100 * 0.00025 + 5000 * 0.00003
    assert charges(5000, 5100, cfg) == pytest.approx(expected)
    big = charges(1e6, 1e6, cfg)
    assert big == pytest.approx((40 + 2e6 * 0.0000317) * 1.18 + 250 + 30)


def test_size_keeps_risk_third_and_whole_shares(cfg):
    for high, low in ((101, 99), (110, 90), (100.2, 99.9)):
        c = cand(high=high, low=low)
        a = go(cfg, {"10:00": (100, high + 1, low - 1, 100)}, c)
        t = a.trades[0]
        assert isinstance(t["qty"], int) and t["qty"] >= 1
        assert t["qty"] * t["entry"] <= 5000 and -t["net"] <= 75


def test_share_too_expensive_is_skipped(cfg):
    c = cand(high=5200, low=5190)
    a = go(cfg, {"10:00": (5195, 5210, 5194, 5205)}, c)
    assert a.trades == [] and "one share" in a.skipped["AAA"]


def many(n):
    picks = [cand(f"S{i}", rank=i + 1) for i in range(n)]
    return picks, {c.symbol: day_bars({"10:00": (100.5, 101.5, 100.4, 101.2)}) for c in picks}


def test_three_trades_best_ranked_first_and_no_borrowing(cfg):
    picks, bars = many(5)
    a = run_day(picks[::-1], bars, Account(15000.0, 15000.0, 15000.0), cfg)
    assert sorted(t["symbol"] for t in a.trades) == ["S0", "S1", "S2"]
    assert sum(t["qty"] * t["entry"] for t in a.trades) <= 15000
    assert a.skipped == {"S3": "daily trade limit reached", "S4": "daily trade limit reached"}


def test_closed_trades_still_count_towards_three(cfg):
    picks, bars = many(3)
    bars = {s: day_bars({"10:00": (100.5, 101.5, 98, 99)}) for s in bars}
    late = cand("LATE", rank=9)
    bars["LATE"] = day_bars({"11:00": (100.5, 101.5, 100.4, 101)})
    a = run_day(picks + [late], bars, Account(15000.0, 15000.0, 15000.0), cfg)
    assert len(a.trades) == 3 and "LATE" in a.skipped


def test_daily_loss_limit_blocks_new_trades(cfg):
    move = {"10:00": (100.5, 102, 100.4, 101)}
    assert go(cfg, move, cash=14775.0, day_start=15000.0).skipped["AAA"] == "daily loss limit reached"
    assert len(go(cfg, move, cash=14776.0, day_start=15000.0).trades) == 1


def test_twenty_percent_stop_is_for_good(cfg):
    a = go(cfg, {}, cash=12000.0)
    assert a.halted
    b = go(cfg, {"10:00": (100.5, 102, 100.4, 101)}, cash=14000.0, halted=a.halted)
    assert b.trades == [] and b.halted


def test_cash_equals_start_plus_net(cfg):
    a = go(cfg, {"10:00": (100.5, 101.5, 100.4, 101.2), "15:10": (104, 105, 90, 91)})
    assert a.cash == pytest.approx(15000 + a.trades[0]["net"])
    assert a.trades[0]["net"] == pytest.approx(a.trades[0]["gross"] - a.trades[0]["charges"])


def test_compare_uses_5000_rupees_and_no_limits(cfg):
    bars = {"AAA": day_bars({"10:00": (100.5, 101.5, 100.4, 101.2), "15:10": (104, 105, 90, 91)})}
    t = compare(cand(), bars, cfg)
    assert t["qty"] * t["entry"] == pytest.approx(5000, abs=0.01)
    assert compare(cand(high=200), bars, cfg) is None
