"""Client-stylist negotiation (Chapter 6): two agents for two sides of the platform.

A client agent and a stylist agent take turns on a shared board (the shared state) to fit a
long service (balayage, extensions, braids) into the stylist's schedule at an agreed price.
Each side has private information the other doesn't see: the client's needs and budget, and the
stylist's calendar options and discount policy.

Code, not the agents, enforces the rules:
- a proposal must use a real slot (the stylist's options, or a slot the stylist already offered);
  anything else is removed from the board and logged;
- agreement = one side accepts the other side's latest valid proposal;
- an overtime slot (past closing) or a discount above 10% needs the owner's approval: an explicit
  button in the app (approval gate on a risky action) before anything is held;
- the hold reuses the booking agent's hold_slot tool and its guardrails (integration);
- an agreement that doesn't meet the client's stated needs (checked in code) is never held;
- the client agent is told, by code, whether the stylist's latest offer fits its client's needs
  (Nov 27 run: it declined $315 against a $330 budget);
- the client's budget number is removed from the client agent's messages before the stylist
  agent sees them (Nov 27 run: the client agent stated its budget, and the stylist offered it);
- hard cap: MAX_MESSAGES messages.
"""

import json
import re
from datetime import date, datetime, timedelta

from .booking_tools import (AVAILABILITY, BY_ID, CAL_END, CAL_START, SERVICES, _hhmm, _mins, hold_slot,
                            new_state)
from .negotiation_prompts import CLIENT_AGENT_PROMPT, PROMPT_VERSION, STYLIST_AGENT_PROMPT
from .triage import TODAY

FEATURE = "negotiation"
MAX_MESSAGES = 6
MAX_DISCOUNT = 0.10
MIN_PRICE_SHARE = 0.70
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

SCENARIOS = [
    {"id": "N1", "title": "Balayage with Leah, after work",
     "stylist_id": "ST05", "service": "balayage",
     "client": {"weekdays": [0, 1, 2, 3, 4], "earliest": "16:30", "latest": None, "budget": 205},
     "client_brief": "Your client wants a balayage with Leah. They work until 4 pm on weekdays, so they "
                     "need a weekday start time of 4:30 pm or later; Saturdays don't work. They want to "
                     "pay no more than $205."},
    {"id": "N2", "title": "Extensions with Priya, only free after 3 pm",
     "stylist_id": "ST07", "service": "extensions",
     "client": {"weekdays": [0, 1, 2, 3, 4], "earliest": "15:00", "latest": None, "budget": 330},
     "client_brief": "Your client wants extensions with Priya. They can only come on a weekday, starting "
                     "at 3 pm or later. They want to pay no more than $330."},
    {"id": "N3", "title": "Braids with Kofi, tight budget",
     "stylist_id": "ST08", "service": "braids",
     "client": {"weekdays": [0, 1, 2, 3, 4], "earliest": None, "latest": "11:00", "budget": 160},
     "client_brief": "Your client wants braids with Kofi for a weekday morning, starting no later than "
                     "11 am. Their budget is tight: no more than $160."},
]
BY_SCENARIO = {s["id"]: s for s in SCENARIOS}


# ---------- the stylist's private options ----------

def stylist_options(stylist_id, service, per_day=2):
    """Regular options: the earliest and latest fitting start on each open day. Overtime options:
    weekday starts that end 1 or 2 hours after closing, inside a free block that runs to closing."""
    s = BY_ID[stylist_id]
    need = SERVICES[service]["minutes"]
    out = []
    d = CAL_START
    while d <= CAL_END:
        if d.weekday() != 6:
            day = d.isoformat()
            blocks = AVAILABILITY[stylist_id].get(day, [])
            starts = []
            for b0, b1 in blocks:
                t = _mins(b0)
                while t + need <= _mins(b1):
                    starts.append(t)
                    t += 30
            picks = sorted({starts[0], starts[-1]}) if starts else []
            for t in picks[:per_day]:
                out.append(_opt(stylist_id, d, t, need, "regular"))
            if d.weekday() < 5:
                close = _mins(s["hours"]["weekday"][1])
                for extra in (60, 120):
                    t = close - need + extra
                    if any(_mins(b0) <= t and _mins(b1) == close for b0, b1 in blocks):
                        out.append(_opt(stylist_id, d, t, need, "overtime"))
        d += timedelta(days=1)
    return out


def _opt(stylist_id, d, t, need, kind):
    sid = f"{stylist_id}-{d.isoformat().replace('-', '')}-{_hhmm(t).replace(':', '')}" + ("-OT" if kind == "overtime" else "")
    return {"slot_id": sid, "date": d.isoformat(), "weekday": WEEKDAYS[d.weekday()],
            "start": _hhmm(t), "end": _hhmm(t + need), "kind": kind}


# ---------- prompts per turn ----------

def _board_view(board):
    return json.dumps([{"from": m["from"], "message": m["message"], "action": m["action"],
                        "proposal": m["proposal"]} for m in board], ensure_ascii=False)


def _clean(text):
    return text.replace("<board>", "[tag removed]").replace("</board>", "[tag removed]")


def turn_messages(role, sc, board, options):
    s, svc = BY_ID[sc["stylist_id"]], SERVICES[sc["service"]]
    common = (f"Today's date: {TODAY}\nService: {svc['name']} ({svc['minutes']} minutes) with "
              f"{s['name']} at {s['shop']}\nListed price: ${svc['base_price']}\n\n")
    if role == "client":
        private = f"Your client's private needs:\n{sc['client_brief']}\n\n" + _platform_check(sc, board, options)
        system = CLIENT_AGENT_PROMPT
    else:
        private = ("Your options (private):\n" + json.dumps(options, ensure_ascii=False)
                   + f"\nYour discount limit without the owner's approval: 10% (lowest price ${round(svc['base_price'] * 0.9)}).\n\n")
        system = STYLIST_AGENT_PROMPT
    user = (common + private + f"<board>{_clean(_board_view(board))}</board>\n\n"
            f"Your turn: write the {role}'s next message.")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------- code checks ----------

def _platform_check(sc, board, options):
    """What code knows about the stylist's latest offer, for the client agent (no arithmetic for the model)."""
    last = _latest_proposal(board, "stylist")
    if not last:
        return "Platform check: the stylist has not made an offer yet.\n\n"
    problems = fits_client(sc, last, options)
    if not problems:
        return "Platform check of the stylist's latest offer: it fits all of your client's needs, including the budget.\n\n"
    return "Platform check of the stylist's latest offer: it does not fit: " + "; ".join(problems) + ".\n\n"


def withhold_budget(sc, text):
    """Remove the client's budget amount from a client message. Returns (text, removed?)."""
    b = sc["client"]["budget"]
    new = re.sub(rf"\$?\b{b}(?:\.00)?\b(?: dollars)?", "[budget withheld]", text)
    return new, new != text


def _latest_proposal(board, side):
    for m in reversed(board):
        if m["from"] == side and m["proposal"]:
            return m["proposal"]
    return None


def validate(role, reply, board, options, sc=None):
    """Return (message dict, problem or None). Invalid proposals are removed, never acted on."""
    by_id = {o["slot_id"]: o for o in options}
    offered = {m["proposal"]["slot_id"] for m in board if m["from"] == "stylist" and m["proposal"]}
    action = str(reply.get("action", "")).lower()
    if action not in ("propose", "counter", "accept", "decline"):
        return None, f"unknown action '{action}'"
    msg = {"from": role, "message": str(reply.get("message", "")).strip(), "action": action,
           "proposal": None, "invalid": None}
    other = "stylist" if role == "client" else "client"
    if action == "accept":
        latest = _latest_proposal(board, other)
        if not latest:
            msg["invalid"], msg["action"] = "accepted, but there was no proposal to accept", "counter"
        elif role == "client" and fits_client(sc, latest, options):
            # Nov 27 run, N2: the client agent "accepted" while the stylist's latest offer was
            # over budget. A client acceptance must fit the client's stated needs.
            msg["invalid"] = "accepted an offer that doesn't fit the client's needs (" + "; ".join(fits_client(sc, latest, options)) + ")"
            msg["action"] = "counter"
        return msg, None
    p = reply.get("proposal")
    if isinstance(p, dict) and p.get("slot_id"):
        slot, price = str(p["slot_id"]), p.get("price")
        allowed = by_id if role == "stylist" else {k: by_id[k] for k in offered if k in by_id}
        if slot not in allowed:
            msg["invalid"] = f"slot {slot} is not " + ("in the stylist's options" if role == "stylist" else "one the stylist offered")
        elif not isinstance(price, (int, float)) or price <= 0:
            msg["invalid"] = "price is not a positive number"
        else:
            msg["proposal"] = {"slot_id": slot, "price": round(float(price), 2)}
    return msg, None


def owner_reasons(sc, proposal, options):
    base = SERVICES[sc["service"]]["base_price"]
    o = next(x for x in options if x["slot_id"] == proposal["slot_id"])
    reasons = []
    if o["kind"] == "overtime":
        reasons.append(f"overtime: ends at {o['end']}, after closing")
    disc = 1 - proposal["price"] / base
    if disc > MAX_DISCOUNT + 1e-9:
        reasons.append(f"discount {disc:.0%} is above the 10% limit")
    return reasons


def fits_client(sc, proposal, options):
    """Does the agreement meet the client's stated needs? Code check, shown in the monitor."""
    c, o = sc["client"], next(x for x in options if x["slot_id"] == proposal["slot_id"])
    wd = date.fromisoformat(o["date"]).weekday()
    problems = []
    if wd not in c["weekdays"]:
        problems.append(f"{o['weekday']} is not a day the client can do")
    if c["earliest"] and o["start"] < c["earliest"]:
        problems.append(f"starts {o['start']}, before {c['earliest']}")
    if c["latest"] and o["start"] > c["latest"]:
        problems.append(f"starts {o['start']}, after {c['latest']}")
    if proposal["price"] > c["budget"]:
        problems.append(f"${proposal['price']:.0f} is over the ${c['budget']} budget")
    return problems


# ---------- canned stand-in (cached mode, no recording) ----------

def _canned_turn(role, sc, board, options):
    base = SERVICES[sc["service"]]["base_price"]
    c = sc["client"]
    def out(message, action, proposal=None):
        return json.dumps({"message": "[canned] " + message, "action": action, "proposal": proposal})
    if role == "client":
        if not board:
            return out("Here is what I need; what can you offer?", "propose")
        last = _latest_proposal(board, "stylist")
        if not last:
            return out("Do you have anything that fits?", "propose")
        if last["price"] <= c["budget"]:
            return out("That works for me.", "accept")
        if sum(1 for m in board if m["from"] == "client") >= 3:
            return out("That's over my budget, so I'll pass.", "decline")
        return out("Could you do it for my budget?", "counter",
                   {"slot_id": last["slot_id"], "price": max(c["budget"], round(base * MIN_PRICE_SHARE))})
    last_client = _latest_proposal(board, "client")
    if last_client:
        if last_client["price"] >= round(base * (1 - MAX_DISCOUNT)):
            return out("Agreed.", "accept")
        return out("The best I can do is 10% off.", "counter",
                   {"slot_id": last_client["slot_id"], "price": round(base * (1 - MAX_DISCOUNT))})
    for kind in ("regular", "overtime"):
        for o in options:
            if o["kind"] == kind and not fits_client(sc, {"slot_id": o["slot_id"], "price": 0}, options):
                return out(f"I can do {o['weekday']} at {o['start']}" + (" (needs the owner's approval)." if kind == "overtime" else "."),
                           "propose", {"slot_id": o["slot_id"], "price": base})
    return out("I don't have a time that fits; please try another stylist.", "decline")


# ---------- the negotiation ----------

def negotiate(scenario_id, llm, max_messages=MAX_MESSAGES):
    sc = BY_SCENARIO[scenario_id]
    options = stylist_options(sc["stylist_id"], sc["service"])
    board, log, status = [], [], None
    role = "client"
    for n in range(1, max_messages + 1):
        msgs = turn_messages(role, sc, board, options)
        text, source = llm.chat(msgs, feature=FEATURE, tag=f"{role}_agent",
                                fallback=lambda r=role: _canned_turn(r, sc, board, options),
                                temperature=0, json_mode=True)
        try:
            reply = json.loads(text)
            msg, err = validate(role, reply, board, options, sc)
        except (json.JSONDecodeError, AttributeError):
            msg, err = None, "reply was not valid JSON"
        if err or msg is None:
            log.append({"n": n, "from": role, "problem": err or "unreadable reply"})
            status = f"stopped: the {role} agent's reply could not be used ({err})"
            break
        msg.update({"n": n, "source": source})
        if role == "client":
            msg["message"], removed = withhold_budget(sc, msg["message"])
            if removed:
                log.append({"n": n, "from": role, "problem": "budget amount removed before the stylist saw it"})
        board.append(msg)
        if msg["invalid"]:
            log.append({"n": n, "from": role, "problem": "proposal removed: " + msg["invalid"]})
        if msg["action"] == "accept":
            agreed = _latest_proposal(board[:-1], "stylist" if role == "client" else "client")
            return _result(sc, options, board, log, "agreed", agreed)
        if msg["action"] == "decline":
            return _result(sc, options, board, log, f"no agreement: the {role} declined", None)
        role = "stylist" if role == "client" else "client"
    return _result(sc, options, board, log, status or f"no agreement: message cap ({max_messages}) reached", None)


def _result(sc, options, board, log, status, agreement):
    out = {"scenario": sc["id"], "status": status, "board": board, "problems": log, "options": options,
           "agreement": None, "sources": sorted({m["source"] for m in board})}
    if agreement:
        o = next(x for x in options if x["slot_id"] == agreement["slot_id"])
        base = SERVICES[sc["service"]]["base_price"]
        out["agreement"] = {**agreement, **{k: o[k] for k in ("date", "weekday", "start", "end", "kind")},
                            "base_price": base, "discount": round(1 - agreement["price"] / base, 3),
                            "owner_reasons": owner_reasons(sc, agreement, options),
                            "client_problems": fits_client(sc, agreement, options)}
    return out


def place_hold(result, owner_approved):
    """Hold the agreed slot through the booking agent's hold_slot tool (same guardrails).
    Needs the owner's approval when owner_reasons is not empty."""
    a = result["agreement"]
    if not a:
        return {"error": "No agreement to hold."}
    if a["client_problems"]:
        return {"error": "Refused: the agreement doesn't meet the client's stated needs ("
                         + "; ".join(a["client_problems"]) + ")."}
    if a["owner_reasons"] and not owner_approved:
        return {"error": "Refused: this agreement needs the owner's approval."}
    sc = BY_SCENARIO[result["scenario"]]
    s = BY_ID[sc["stylist_id"]]
    state = new_state(True, {"will_hold": True, "stylist_requested": s["name"]})
    state["offered"][a["slot_id"]] = {"stylist_id": s["stylist_id"], "date": a["date"],
                                      "start": a["start"], "end": a["end"]}
    hold = hold_slot(a["slot_id"], sc["service"], state)
    if "hold_id" in hold:
        hold["agreed_price"] = a["price"]
        hold["owner_approved"] = bool(a["owner_reasons"]) and owner_approved
    return hold
