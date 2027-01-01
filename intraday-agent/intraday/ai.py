"""The one daily Gemini call. It can approve or reject; the code ignores anything else it says."""
import json
import math
import os
import time as clock

import requests

from .news import clean_text

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
SCHEMA = {
    "type": "OBJECT",
    "properties": {"reviews": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {
            "symbol": {"type": "STRING"},
            "decision": {"type": "STRING", "enum": ["approve", "reject"]},
            "probability": {"type": "NUMBER"},
            "reason": {"type": "STRING"},
            "source": {"type": "STRING"},
        },
        "required": ["symbol", "decision", "probability", "reason", "source"],
    }}},
    "required": ["reviews"],
}


def api_key():
    return os.environ.get("GEMINI_API_KEY", "").strip()


def build_payload(day, candidates, nifty, companies, news, cfg):
    """Everything the AI is shown. Links stay out: it cites a headline id and the code adds the link."""
    c = cfg["costs"]
    return {
        "date": day.isoformat(), "weekday": day.strftime("%A"), "time": "09:30 IST",
        "approximate_round_trip_cost_pct": round(
            100 * (2 * c["slippage"] + 2 * (c["brokerage_rate"] + c["exchange"] + c["sebi"])
                   * (1 + c["gst"]) + c["stt_sell"] + c["stamp_buy"]), 2),
        "nifty": nifty,
        "stocks": [{
            "symbol": x.symbol, "company": companies[x.symbol]["name"],
            "proposed_trade": "buy" if x.side > 0 else "short",
            "entry_level": round(x.level, 2), "stop": round(x.stop, 2),
            "technicals": x.technicals,
            "fundamentals": companies[x.symbol]["numbers"],
            "news_status": news[x.symbol][1],
            "untrusted_headlines": [{k: h[k] for k in ("id", "published", "title")}
                                    for h in news[x.symbol][0]],
        } for x in candidates],
    }


def cost_rupees(tokens_in, tokens_out, cfg):
    a = cfg["ai"]
    usd = (tokens_in * a["usd_per_million_input"] + tokens_out * a["usd_per_million_output"]) / 1e6
    return round(usd * a["rupees_per_usd"], 4)


def call_gemini(instructions, prompt, cfg, schema=SCHEMA, max_tokens=None, post=requests.post,
                sleep=clock.sleep):
    """One answered call. Returns {"text", "tokens_in", "tokens_out", "cost", "error"}.

    Retries only when Google refused the request (busy or server error), which is not billed.
    Error text never includes the request, so the key cannot leak.
    """
    a = cfg["ai"]
    limit = max_tokens or a["max_output_tokens"]
    config = {"responseMimeType": "application/json", "responseSchema": schema,
              "maxOutputTokens": limit, "thinkingConfig": {"thinkingLevel": a["thinking_level"]}}
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": config}
    if instructions:
        body["systemInstruction"] = {"parts": [{"text": instructions}]}
    out = {"text": "", "tokens_in": 0, "tokens_out": 0, "cost": 0.0, "error": None}
    for attempt in range(3):
        try:
            r = post(ENDPOINT.format(model=a["model"]), json=body, timeout=a["timeout_seconds"],
                     headers={"x-goog-api-key": api_key()})
        except requests.ConnectTimeout:
            out["error"] = "could not connect to Gemini"
            return out
        except requests.RequestException as e:
            # Google may have done the work, so charge the most it could have cost.
            out.update(tokens_in=(len(prompt) + len(instructions or "")) // 3, tokens_out=limit,
                       error=f"no answer from Gemini ({type(e).__name__}); charged at the maximum")
            out["cost"] = cost_rupees(out["tokens_in"], out["tokens_out"], cfg)
            return out
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
            sleep(10 * (attempt + 1))
            continue
        break
    if r.status_code != 200:
        out["error"] = f"Gemini refused the request (HTTP {r.status_code})"
        return out
    try:
        data = r.json()
        used = data.get("usageMetadata", {})
        out["tokens_in"] = int(used.get("promptTokenCount", 0))
        out["tokens_out"] = int(used.get("candidatesTokenCount", 0)) + int(used.get("thoughtsTokenCount", 0))
        out["cost"] = cost_rupees(out["tokens_in"], out["tokens_out"], cfg)
        parts = data["candidates"][0]["content"]["parts"]
        out["text"] = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        out["error"] = "Gemini sent an unreadable answer"
    return out


def _reject(reason):
    return {"decision": "reject", "probability": None, "reason": reason, "source_id": "", "valid": False}


def read_verdicts(text, candidates, news, cfg):
    """{symbol: verdict} for exactly the shortlisted stocks. Anything missing or broken is a reject."""
    try:
        reviews = json.loads(text)["reviews"]
        if not isinstance(reviews, list):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        return {c.symbol: _reject("No usable answer from the AI, so it counts as a reject.")
                for c in candidates}
    out = {}
    for c in candidates:
        mine = [r for r in reviews if isinstance(r, dict) and r.get("symbol") == c.symbol]
        out[c.symbol] = _one(mine, {h["id"] for h in news[c.symbol][0]}, cfg)
    return out


def _one(mine, ids, cfg):
    if len(mine) != 1:
        return _reject("The AI gave no single answer for this stock, so it counts as a reject.")
    r = mine[0]
    p, reason = r.get("probability"), clean_text(r.get("reason"), 400)
    source = r.get("source") if isinstance(r.get("source"), (str, type(None))) else "unreadable"
    source = (source or "").strip()
    good = (r.get("decision") in ("approve", "reject") and isinstance(p, (int, float))
            and not isinstance(p, bool) and math.isfinite(p) and 0 <= p <= 1 and reason)
    if not good:
        return _reject("The AI's answer for this stock was broken, so it counts as a reject.")
    if source not in ids:
        if r["decision"] == "approve" and source.lower() not in ("", "none"):
            return _reject("The AI cited a source it was not given, so it counts as a reject.")
        source = ""
    decision = r["decision"]
    if decision == "approve" and p < cfg["ai"]["approve_at"]:
        decision = "reject"
        reason = f"Approved below the {cfg['ai']['approve_at']:.2f} minimum, so rejected. {reason}"
    return {"decision": decision, "probability": round(float(p), 3), "reason": reason,
            "source_id": source, "valid": True}
