"""The AI's Rs 100 credit. Only new profit, after every cost, adds to it."""


def credit_left(state, cfg):
    w = state["wallet"]
    refill = max(0.0, w["peak_value"] - cfg["funds"]["start_rupees"])
    return round(max(0.0, cfg["ai"]["credit_rupees"] + refill - w["spent"]), 4)


def charge(state, cfg, when, purpose, call):
    """Takes a call's list price out of both the wallet and the AI fund."""
    fund, w = state["funds"]["ai"], state["wallet"]
    w["spent"] = round(w["spent"] + call["cost"], 4)
    fund["cash"] = round(fund["cash"] - call["cost"], 4)
    w["calls"].append({"when": when, "purpose": purpose, "tokens_in": call["tokens_in"],
                       "tokens_out": call["tokens_out"], "cost": call["cost"], "error": call["error"],
                       "left": credit_left(state, cfg)})


def record_profit(state):
    """Profit refills the wallet once: only a new highest fund value counts."""
    w = state["wallet"]
    w["peak_value"] = max(w["peak_value"], state["funds"]["ai"]["cash"])
