"""Cost note (Chapter 7 scaling): token cost of one typical user session.

A typical session = one client message triaged, one photo read, one stylist search, one booking
run, one negotiation. For each step: tokens per call x calls per session. Token counts come from
recorded live runs when available ("measured"), otherwise from the assumptions below ("assumed").
"""

from .llm import EMBED_MODEL, MODEL, cost_usd, load_recorded_runs

# (feature, tag): (calls per typical session, assumed prompt tokens, assumed completion tokens)
SESSION = [
    ("salon_triage", "triage", "Triage: classifier", 1, 1500, 150),
    ("salon_triage", "judge", "Triage: judge", 1, 1900, 300),
    ("photo_request", "vision", "Photo: vision read (low detail)", 1, 3300, 80),
    ("stylist_search", "query", "Search: query embedding", 1, 10, 0),
    ("stylist_search", "explain", "Search: why-this-match", 1, 1100, 300),
    ("booking_agent", "booking_plan", "Booking: plan", 1, 1000, 150),
    ("booking_agent", "booking_act", "Booking: act steps", 5, 1700, 80),
    ("negotiation", "client_agent", "Negotiation: client turns", 3, 700, 80),
    ("negotiation", "stylist_agent", "Negotiation: stylist turns", 2, 1900, 90),
]


def measured_averages(recorded=None):
    recorded = recorded if recorded is not None else load_recorded_runs()
    sums = {}
    for r in recorded.values():
        u = r.get("usage")
        if not u:
            continue
        k = r.get("tag")
        s = sums.setdefault(k, [0, 0, 0])
        s[0] += u.get("prompt_tokens", 0)
        s[1] += u.get("completion_tokens", 0)
        s[2] += 1
    return {k: (v[0] / v[2], v[1] / v[2], v[2]) for k, v in sums.items()}


def typical_session(recorded=None):
    avg = measured_averages(recorded)
    rows, total = [], 0.0
    for feature, tag, label, calls, pin, pout in SESSION:
        model = EMBED_MODEL if tag == "query" else MODEL
        if tag in avg:
            pin, pout, n = avg[tag]
            basis = f"measured ({n} recorded calls)"
        else:
            basis = "assumed"
        usd = calls * cost_usd(model, pin, pout)
        total += usd
        rows.append({"step": label, "calls": calls, "prompt tokens/call": round(pin),
                     "output tokens/call": round(pout), "model": model, "basis": basis, "USD": round(usd, 5)})
    return rows, total
