"""Builds docs/intraday.html from the saved state. All outside text is escaped here."""
import base64
import hashlib
import json
from datetime import date
from html import escape

from .config import PKG
from .news import safe_link
from .wallet import credit_left


def esc(x):
    return escape(str(x), quote=True)


def rs(x, digits=2):
    """Indian digit grouping: 1,23,456.00"""
    whole, _, frac = f"{abs(x):.{digits}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail, head = head[-2:] + "," + tail, head[:-2]
    minus = "-" if x < 0 and float(f"{x:.{digits}f}") else ""
    return f"{minus}Rs {tail}{'.' + frac if frac else ''}"


def signed(x):
    x = round(x, 2)
    return ("+" if x > 0 else "") + rs(x)


def money(x):
    x = round(x, 2)
    return f'<span class="num {"up" if x > 0 else "down" if x < 0 else ""}">{signed(x)}</span>'


def nice_day(iso):
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b %Y}"


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def won(trades):
    return f"{100 * sum(t['net'] > 0 for t in trades) / len(trades):.0f}%" if trades else "None yet"


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def facts(state, cfg):
    """Numbers used in more than one section."""
    a, r = state["funds"]["ai"], state["funds"]["rules"]
    judged = [v for d in state["days"] for v in d["reviews"] if v["valid"] and v["would_have_made"] is not None]
    pick = lambda what: [v["would_have_made"] for v in judged if v["decision"] == what]
    return {"ai": a, "rules": r, "days": len(state["processed_days"]), "start": cfg["funds"]["start_rupees"],
            "approved": pick("approve"), "rejected": pick("reject"), "credit": credit_left(state, cfg)}


def standing(f, cfg):
    change = round(f["ai"]["cash"] - f["start"], 2)
    if not f["days"]:
        return "No trading day has been processed yet, so there are no results."
    word = "up" if change > 0 else "down" if change < 0 else "level"
    text = f"After {plural(f['days'], 'trading day')}, the AI fund is {word}"
    text += f" {rs(abs(change))} after charges and AI costs." if change else "."
    if f["days"] < cfg["proof"]["days"]:
        text += f" It takes {cfg['proof']['days']} days before this means much."
    return text


def last_day(state, charts):
    if not state["days"]:
        return ("<h2>Last day</h2><div class=card><p>Nothing yet. Run <b>python run_intraday.py</b> after "
                "4 pm on a trading day.</p></div>")
    d = state["days"][-1]
    change = {k: d["end"][k] - d["start"][k] for k in d["end"]}
    out = [f"<h2>Result for {nice_day(d['date'])}</h2><div class=results>",
           f"<div>AI fund<div class=hero>{money(change['ai'])}</div>"
           f"<span class='soft small'>after charges and {rs(d['ai_cost'])} for the AI</span></div>",
           f"<div>Rules only<div class=hero>{money(change['rules'])}</div>"
           "<span class='soft small'>after charges, no AI</span></div></div>"]
    if d["ai_off"]:
        out.append(f"<p><b>{esc(d['ai_off'])}</b></p>")
    if d["ai_error"]:
        out.append(f"<p><b>AI problem: {esc(d['ai_error'])}. Every stock without a proper answer was rejected.</b></p>")
    by_symbol = {}
    for key, label in (("ai", "AI fund"), ("rules", "Rules only")):
        for t in state["funds"][key]["trades"]:
            if t["date"] == d["date"]:
                by_symbol.setdefault(t["symbol"], []).append((label, t))
    if not by_symbol:
        out.append("<div class=card><p>Neither fund traded.</p></div>")
        return "".join(out)
    out.append("<div class=grid>")
    for i, (symbol, rows) in enumerate(by_symbol.items()):
        t, bars = rows[0][1], d.get("charts", {}).get(symbol, [])
        out.append(f"<article class=card><h3>{esc(symbol)}: "
                   f"{'bought' if t['side'] == 'buy' else 'shorted'} at {esc(t['entry_time'])}</h3>")
        if bars:
            times = [b[0] for b in bars]
            at = lambda when: max((j for j, x in enumerate(times) if x <= when), default=0)
            charts[f"t{i}"] = {
                "title": f"{symbol} price through the day with entry, stop and exit", "labels": times,
                "series": [{"name": "Price", "color": "s1", "values": [b[4] for b in bars]}],
                "lines": [{"name": "Stop", "value": t["stop"]}],
                "marks": [{"kind": "entry", "at": at(t["entry_time"]), "value": t["entry"]},
                          {"kind": "exit", "at": at(t["exit_time"]), "value": t["exit"]}]}
            out.append("<div class=legend><span><i class='key k1'></i>Price</span><span>&#9650; Entry</span>"
                       "<span>&#9632; Exit</span><span><i class='key kd'></i>Stop</span></div>"
                       f"<div class='chart mini' data-chart=t{i}></div>")
        out.append(f"<p class=small>Entry {rs(t['entry'])}, stop {rs(t['stop'])}, exit {rs(t['exit'])} "
                   f"at {esc(t['exit_time'])} ({esc(t['exit_reason'])}).</p>")
        for label, x in rows:
            out.append(f"<p class=small>{label}: {plural(x['qty'], 'share')}, {money(x['net'])} "
                       f"after {rs(x['charges'])} charges</p>")
        out.append("</article>")
    return "".join(out) + "</div>"


def tiles(f, state):
    items = [("AI fund value", rs(f["ai"]["cash"]), f"started at {rs(f['start'], 0)}"),
             ("Rules-only value", rs(f["rules"]["cash"]), f"started at {rs(f['start'], 0)}"),
             ("AI trades won", won(f["ai"]["trades"]),
              f"of {plural(len(f['ai']['trades']), 'trade')}; rules only {won(f['rules']['trades']).lower()}"),
             ("AI credit left", rs(f["credit"]), f"spent {rs(state['wallet']['spent'])} so far")]
    stops = [f"<p><b>{n} has stopped for good: {esc(x['halted'])}.</b></p>"
             for n, x in (("The AI fund", f["ai"]), ("The rules-only fund", f["rules"])) if x["halted"]]
    return "<h2>Where the money stands</h2><div class=tiles>" + "".join(
        f"<div class='card tile'><span class=small>{a}</span><b>{b}</b><span class='soft small'>{c}</span></div>"
        for a, b, c in items) + "</div>" + "".join(stops)


def review_table(day):
    rows = []
    for v in day["reviews"]:
        link = safe_link(v["source_link"])
        source = (f'<a href="{esc(link)}" target=_blank rel="noopener noreferrer nofollow">{esc(v["source_title"])}</a>'
                  if link else "None used" if v["valid"] else "None")
        chance = f"{v['probability']:.0%}" if v["probability"] is not None else "Not given"
        made = (money(v["would_have_made"]) if v["would_have_made"] is not None
                else "No trade: never broke the range")
        decision = {"approve": "Approved", "reject": "Rejected"}.get(v["decision"], "Not reviewed")
        why = esc(v["reason"] or "") + "".join(
            f"<br><span class=soft>{'AI fund' if k == 'ai' else 'Rules only'} did not take it: {esc(x)}.</span>"
            for k, x in v["not_traded"].items())
        rows.append(f"<tr><td data-label=Stock><span><b>{esc(v['symbol'])}</b><br>"
                    f"<span class=soft>{esc(v['side'])}</span></span></td>"
                    f"<td data-label=Decision>{decision}</td><td data-label='Chance of profit' class=num>{chance}</td>"
                    f"<td data-label=Reason class=why><span>{why}</span></td>"
                    f"<td data-label=Source><span>{source}</span></td>"
                    f"<td data-label='Rs 5,000 made'><span>{made}</span></td></tr>")
    if not rows:
        return "<p>No stock passed the 9:30 checks.</p>"
    return ("<table class=stack><thead><tr><th>Stock<th>Decision<th>Chance of profit<th>Reason<th>Source"
            "<th>Rs 5,000 would have made</tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def reviews(state, f):
    out = ["<h2>What the AI decided and why</h2>",
           "<p>The last column shows what Rs 5,000 in that stock would have made after charges, traded or not. "
           "Reasons are the AI's own words.</p>"]
    if not state["days"]:
        return "".join(out) + "<div class=card><p>No stocks reviewed yet.</p></div>"
    a, r = _mean(f["approved"]), _mean(f["rejected"])
    if a is not None or r is not None:
        one = lambda m, xs: f"{money(m)} across {len(xs)}" if xs else "none yet"
        out.append(f"<p>Average so far: approved {one(a, f['approved'])}, rejected {one(r, f['rejected'])}.</p>")
    days = state["days"][::-1]
    out.append(f"<div class=card><h3>{nice_day(days[0]['date'])}</h3>{review_table(days[0])}</div>")
    for d in days[1:]:
        yes = sum(v["decision"] == "approve" for v in d["reviews"])
        out.append(f"<details class=card><summary>{nice_day(d['date'])}: {yes} approved of "
                   f"{len(d['reviews'])}</summary>{review_table(d)}</details>")
    return "".join(out)


def growth(state, f, charts):
    out = "<h2>AI fund against rules only</h2>"
    a, r = f["ai"]["curve"], f["rules"]["curve"]
    if not a:
        return out + "<div class=card><p>The chart starts after the first trading day.</p></div>"
    days = ["Start"] + [f"{date.fromisoformat(d).day} {date.fromisoformat(d):%b %y}" for d, _ in a]
    va, vr = [f["start"]] + [v for _, v in a], [f["start"]] + [v for _, v in r]
    charts["growth"] = {"title": "Value of the AI fund and the rules-only fund by day", "labels": days,
                        "series": [{"name": "AI fund", "color": "s1", "values": va},
                                   {"name": "Rules only", "color": "s2", "values": vr}],
                        "lines": [{"name": "Starting money", "value": f["start"]}]}
    rows = "".join(f"<tr><td>{d}</td><td class=num>{rs(x)}</td><td class=num>{rs(y)}</td></tr>"
                   for d, x, y in list(zip(days, va, vr))[::-1])
    return (out + "<div class=card><div class=legend><span><i class='key k1'></i>AI fund</span>"
            "<span><i class='key k2'></i>Rules only</span>"
            f"<span><i class='key kd'></i>Starting money, {rs(f['start'], 0)}</span></div>"
            "<div class=chart data-chart=growth></div><details><summary>Show the numbers</summary>"
            f"<table><thead><tr><th>Day<th>AI fund<th>Rules only</tr></thead><tbody>{rows}</tbody></table>"
            "</details></div>")


def read_history(path):
    """history.json: {"points": [["2024-04-01", value_before_costs, value_after_costs], ...]}"""
    try:
        points = json.loads(path.read_text(encoding="utf-8"))["points"]
        rows = [(date.fromisoformat(d), float(b), float(a)) for d, b, a in points]
        ok = len(rows) > 1 and all(0 <= v < 1e9 for _, b, a in rows for v in (b, a))
        return rows if ok else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def history(path, charts):
    out = ["<h2>Two-year test: rules only, no AI</h2><div class=card>",
           "<p>On 214 NSE stocks from April 2024 to April 2026, these rules without AI turned Rs 15,000 into about "
           "Rs 20,000 before costs and <b>Rs 11,800 after costs</b>. They won 47% of trades and needed about 50%.</p>",
           "<p>So the rules alone lost money. The open question is whether the AI can reject enough of the bad "
           "trades to change that.</p>"]
    rows = read_history(path)
    if rows:
        charts["history"] = {"title": "Two-year test of the rules without AI, before and after costs",
                             "labels": [f"{d.day} {d:%b %y}" for d, _, _ in rows],
                             "series": [{"name": "After costs", "color": "s2", "values": [a for _, _, a in rows]},
                                        {"name": "Before costs", "color": "s3", "values": [b for _, b, _ in rows]}]}
        out.append("<div class=legend><span><i class='key k2'></i>After costs</span>"
                   "<span><i class='key k3'></i>Before costs</span></div>"
                   "<div class=chart data-chart=history></div>"
                   f"<p class=small>Rules only, no AI. Ends at {rs(rows[-1][2])} after costs and "
                   f"{rs(rows[-1][1])} before costs.</p>")
    else:
        out.append("<p class='soft small'>The day-by-day file, intraday/history.json, is not available, "
                   "so there is no chart.</p>")
    return "".join(out) + "</div>"


def proof_items(state, f, cfg):
    """(met, what, where it stands)."""
    p, n = cfg["proof"], len(f["ai"]["trades"])
    a, r = _mean(f["approved"]), _mean(f["rejected"])
    gain, lead = f["ai"]["cash"] - f["start"], f["ai"]["cash"] - f["rules"]["cash"]
    return [
        (f["days"] >= p["days"], f"{p['days']} trading days", f"{f['days']} so far"),
        (n >= p["ai_trades"], f"{p['ai_trades']} AI trades", f"{n} so far"),
        (gain > 0, "Profit after charges and AI cost", f"{signed(gain)} so far"),
        (lead > 0, "Beats rules only", f"{signed(lead)} against rules only"),
        (a is not None and r is not None and a > r, "Approved trades do better than rejected ones",
         "not enough to compare yet" if a is None or r is None
         else f"average {signed(a)} approved, {signed(r)} rejected"),
    ]


def proof(state, f, cfg):
    items = proof_items(state, f, cfg)
    enough = items[0][0] and items[1][0]
    rows = "".join(f"<li><b class={'up' if ok else 'soft'}>{('&#10003; Yes' if enough else '&#10003; So far') if ok else 'Not yet'}</b>"
                   f"<span>{what}<br><span class='soft small'>{now}</span></span></li>" for ok, what, now in items)
    end = ("All five are met on paper. That is evidence, not a promise." if all(i[0] for i in items)
           else "All five must be met together before the results count as proof. Until then they may be luck.")
    return f"<h2>Proof checklist</h2><div class=card><ul class=check>{rows}</ul><p>{end}</p></div>"


def wallet_and_diary(state, f, cfg):
    w, credit = state["wallet"], cfg["ai"]["credit_rupees"]
    refill = max(0.0, w["peak_value"] - f["start"])
    calls = "".join(
        f"<tr><td>{esc(c['when'])}</td><td>{esc(c['purpose'])}</td><td class=num>{c['tokens_in']:,} in, "
        f"{c['tokens_out']:,} out</td><td class=num>Rs {c['cost']:.4f}</td></tr>" for c in w["calls"][::-1])
    table = (f"<details><summary>Show every AI call ({len(w['calls'])})</summary><table><thead><tr><th>Date<th>For"
             f"<th>Tokens<th>Cost</tr></thead><tbody>{calls}</tbody></table></details>" if calls else "")
    diary = "".join(f"<li><b>{nice_day(d)}</b><br>{esc(text)}</li>" for d, text in state["diary"][::-1])
    return (f"<h2>AI wallet</h2><div class=card><p>{rs(credit)} one-time credit, plus {rs(refill)} from profit, "
            f"minus {rs(w['spent'])} spent, leaves <b>{rs(f['credit'])}</b>.</p>"
            f"<p class='soft small'>Every call to {esc(cfg['ai']['model'])} is charged at Google's list price and also "
            "taken out of the AI fund. Only a new highest fund value above the starting money adds credit. "
            f"At zero, the AI and the AI fund stop.</p>{table}</div>"
            f"<h2>Diary</h2><div class=card>{f'<ul>{diary}</ul>' if diary else '<p>Empty so far.</p>'}</div>")


def build(state, cfg, history_path):
    f, charts = facts(state, cfg), {}
    body = (f"<header><div><h1>Intraday paper trading</h1><p>{standing(f, cfg)}</p></div>"
            "<button id=theme type=button>Dark mode</button></header>"
            "<p class='soft small'>Paper money only, on NSE stocks. Everything is opened and closed the same day.</p>"
            + last_day(state, charts) + tiles(f, state) + reviews(state, f) + growth(state, f, charts)
            + history(history_path, charts) + proof(state, f, cfg) + wallet_and_diary(state, f, cfg))
    script = (PKG / "charts.js").read_text(encoding="utf-8")
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode()
    data = json.dumps(charts, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    # Split the template first, so text inside the data can never act as a placeholder.
    page = (PKG / "template.html").read_text(encoding="utf-8")
    fill = {"@@HASH@@": f"sha256-{digest}", "@@BODY@@": body, "@@DATA@@": data, "@@SCRIPT@@": script}
    out = []
    for name, value in fill.items():
        before, page = page.split(name, 1)
        out += [before, value]
    return "".join(out) + page
