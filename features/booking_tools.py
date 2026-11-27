"""Mock tools for the booking agent (Chapter 5). Every tool works over local files; nothing real is
booked, paid for, or sent.

- search_stylists:    find stylists who offer a service. When the client described what they
                      want (specialty), results are ordered by the Chapter 4 stylist-search index
                      (features/search.py): the retrieval index serves as the agent's tool.
- check_availability: open start times for one stylist, date, and service, from data/availability.json.
- hold_slot:          places a hold (not a booking) by writing to runtime/holds.json.

Guardrails enforced here, in code, whatever the model says:
- hold_slot only runs after the client approved the plan, and only if that plan included a hold;
- if the client named a stylist, only that stylist's slot can be held (no substitutes);
- only a slot_id that check_availability returned in this run can be held;
- at most one hold per run.

Each run starts from the same calendar file, so replayed runs see the same tool results (cached
demo mode matches on them). Holds go to an append-only log for display.
"""

import hashlib
import json
from datetime import date, datetime
from pathlib import Path

from .llm import ROOT

DATA = ROOT / "data"
RUNTIME = ROOT / "runtime"
HOLDS_FILE = RUNTIME / "holds.json"

CAL_START, CAL_END = date(2026, 11, 2), date(2026, 11, 14)
PARTS = {"morning": (0, 12 * 60), "afternoon": (12 * 60, 17 * 60), "evening": (17 * 60, 24 * 60),
         "any": (0, 24 * 60)}


def _load(name):
    with open(DATA / name, encoding="utf-8") as f:
        return json.load(f)


SERVICES = _load("services.json")
STYLISTS = _load("stylists.json")
AVAILABILITY = _load("availability.json")
BY_ID = {s["stylist_id"]: s for s in STYLISTS}
ALIASES = {"cut": "haircut", "trim": "haircut", "beard": "beard trim", "kids haircut": "kids cut",
           "kids' haircut": "kids cut", "colour": "color", "dye": "color", "all-over color": "color",
           "full highlights": "highlights", "highlight": "highlights", "skin fade": "fade",
           "knotless braids": "braids", "extension": "extensions"}


STOPWORDS = {"hair", "with", "someone", "good", "great", "the", "and", "for", "who", "can", "really",
             "best", "experienced", "stylist", "barber", "please", "want", "need", "like"}


def normalize_service(s):
    s = (s or "").strip().lower()
    return s if s in SERVICES else ALIASES.get(s)


def _mins(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# ---------- tool schemas (OpenAI function calling) ----------

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "search_stylists",
        "description": "Find stylists who offer a service. Optionally narrow by a specialty "
                       "(for example 'curly hair'), a stylist's name, or a shop.",
        "parameters": {"type": "object", "properties": {
            "service": {"type": "string", "description": "One of: " + ", ".join(SERVICES)},
            "specialty": {"type": "string", "description": "Words the client used about what they need, or empty"},
            "name": {"type": "string", "description": "Stylist name if the client named one, or empty"},
            "shop": {"type": "string", "description": "Shop name if the client named one, or empty"},
        }, "required": ["service", "specialty", "name", "shop"], "additionalProperties": False}}},
    {"type": "function", "function": {
        "name": "check_availability",
        "description": "Open start times for one stylist on one date, long enough for the service.",
        "parameters": {"type": "object", "properties": {
            "stylist_id": {"type": "string"},
            "date": {"type": "string", "description": "YYYY-MM-DD"},
            "service": {"type": "string"},
            "part_of_day": {"type": "string", "enum": list(PARTS)},
        }, "required": ["stylist_id", "date", "service", "part_of_day"], "additionalProperties": False}}},
    {"type": "function", "function": {
        "name": "hold_slot",
        "description": "Hold one slot for the client for 2 hours. A hold is not a booking; the client "
                       "confirms it later. Only use a slot_id returned by check_availability.",
        "parameters": {"type": "object", "properties": {
            "slot_id": {"type": "string"},
            "service": {"type": "string"},
        }, "required": ["slot_id", "service"], "additionalProperties": False}}},
]
TOOL_NAMES = [t["function"]["name"] for t in TOOL_SCHEMAS]


# ---------- tools ----------

def search_stylists(service, specialty="", name="", shop="", _state=None):
    key = normalize_service(service)
    if not key:
        return {"error": f"Unknown service '{service}'. Services: {', '.join(SERVICES)}."}
    words = [w.strip(".,'") for w in (specialty or "").lower().replace("/", " ").split()]
    words = [w for w in words if len(w) > 2 and w not in STOPWORDS]
    out = []
    for s in STYLISTS:
        if key not in s["services"]:
            continue
        if name and name.strip().lower() != s["name"].lower():
            continue
        if shop and shop.strip().lower() not in s["shop"].lower():
            continue
        text = " ".join(s["specialties"] + [s["bio"]]).lower()
        matched = sorted({w for w in words if w in text})
        out.append((len(matched), s, matched))
    ranked_by = "stylist order (no description to rank by)"
    llm = (_state or {}).get("llm")
    if specialty.strip() and llm is not None and out:
        from .search import rank  # Chapter 4 index (imported here to avoid a circular import)
        r = rank(specialty, llm, [s["stylist_id"] for _, s, _ in out])
        score = dict(r["scores"])
        out = [(score.get(s["stylist_id"], 0.0), s, m) for _, s, m in out]
        ranked_by = f"stylist search ({r['method']})"
        if _state is not None:
            _state.setdefault("search_calls", []).append({"query": specialty, "method": r["method"],
                                                          "source": r["source"]})
    out.sort(key=lambda x: (-x[0], x[1]["stylist_id"]))  # ties keep a fixed order, not a ranking
    results = [{"stylist_id": s["stylist_id"], "name": s["name"], "shop": s["shop"],
                "specialties": s["specialties"], "matched_on": m,
                **({"relevance": round(sc, 3)} if ranked_by.startswith("stylist search") else {})}
               for sc, s, m in out[:5]]
    if not results:
        return {"service": key, "results": [], "note": "No stylist matches. Try without the name or shop."}
    return {"service": key, "minutes": SERVICES[key]["minutes"],
            "price_band": SERVICES[key]["price_band"], "ranked_by": ranked_by, "results": results}


def check_availability(stylist_id, date, service, part_of_day="any", _state=None):
    s = BY_ID.get(stylist_id)
    key = normalize_service(service)
    if not s:
        return {"error": f"Unknown stylist_id '{stylist_id}'."}
    if not key or key not in s["services"]:
        return {"error": f"{s['name']} does not offer '{service}'."}
    try:
        d = datetime.strptime(date, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return {"error": "date must be YYYY-MM-DD."}
    if not CAL_START <= d <= CAL_END:
        return {"error": f"The calendar only covers {CAL_START} to {CAL_END}."}
    if d.weekday() == 6:
        return {"error": "Shops are closed on Sundays."}
    lo, hi = PARTS.get(part_of_day, PARTS["any"])
    need = SERVICES[key]["minutes"]
    slots = []
    for b0, b1 in AVAILABILITY[stylist_id].get(date, []):
        t = _mins(b0)
        while t + need <= _mins(b1):
            if lo <= t < hi:
                slots.append({"slot_id": f"{stylist_id}-{date.replace('-', '')}-{_hhmm(t).replace(':', '')}",
                              "start": _hhmm(t), "end": _hhmm(t + need)})
            t += 30
    slots = slots[:6]
    if _state is not None:
        _state["offered"].update({x["slot_id"]: {"stylist_id": stylist_id, "date": date, **x} for x in slots})
    return {"stylist": s["name"], "date": date, "weekday": d.strftime("%A"), "service": key,
            "minutes": need, "open_slots": slots,
            **({} if slots else {"note": "No open time that fits this service in that part of the day."})}


def hold_slot(slot_id, service, _state):
    if not _state["approved"]:
        return {"error": "Refused: the client has not approved the plan."}
    if not _state["will_hold"]:
        return {"error": "Refused: the approved plan does not include holding a slot. Offer alternatives instead."}
    if _state["hold"]:
        return {"error": f"Refused: this run already holds {_state['hold']['slot_id']} (one hold per run)."}
    slot = _state["offered"].get(slot_id)
    if not slot:
        return {"error": f"Refused: {slot_id} was not returned by check_availability in this run."}
    key = normalize_service(service)
    s = BY_ID[slot["stylist_id"]]
    wanted = (_state["stylist_requested"] or "any").strip()
    if wanted.lower() not in ("", "any") and wanted.lower() != s["name"].lower():
        return {"error": f"Refused: the client asked for {wanted}; a slot with {s['name']} can't be held. "
                         f"Offer it as an alternative instead."}
    hold = {"hold_id": "H-" + hashlib.sha256(slot_id.encode()).hexdigest()[:6].upper(),
            "slot_id": slot_id, "stylist": s["name"], "shop": s["shop"], "date": slot["date"],
            "start": slot["start"], "end": slot["end"], "service": SERVICES.get(key, {}).get("name", service),
            "status": "held for 2 hours; not booked until the client confirms"}
    _state["hold"] = hold
    _log_hold(hold)
    return hold


def _log_hold(hold):
    """Mock state change: append to runtime/holds.json (never sent anywhere)."""
    RUNTIME.mkdir(exist_ok=True)
    log = []
    if HOLDS_FILE.exists():
        try:
            log = json.loads(HOLDS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log = []
    log.append({**hold, "logged_at": datetime.now().isoformat(timespec="seconds")})
    HOLDS_FILE.write_text(json.dumps(log, indent=1), encoding="utf-8")


def read_holds():
    if not HOLDS_FILE.exists():
        return []
    try:
        return json.loads(HOLDS_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def new_state(approved, plan=None, llm=None):
    """Per-run state. The approved plan limits what the tools may do: no hold if the plan didn't
    include one, and no stylist other than the one the client asked for."""
    plan = plan or {}
    return {"approved": approved, "offered": {}, "hold": None,
            "will_hold": plan.get("will_hold", True) is True,
            "stylist_requested": str(plan.get("stylist_requested", "any")), "llm": llm}


def run_tool(name, args, state):
    """Dispatch one tool call. Bad arguments become an error the agent can read, never a crash."""
    try:
        if name == "search_stylists":
            return search_stylists(args.get("service", ""), args.get("specialty", ""),
                                   args.get("name", ""), args.get("shop", ""), _state=state)
        if name == "check_availability":
            return check_availability(args.get("stylist_id", ""), args.get("date", ""),
                                      args.get("service", ""), args.get("part_of_day", "any"), _state=state)
        if name == "hold_slot":
            return hold_slot(args.get("slot_id", ""), args.get("service", ""), state)
    except Exception as e:  # noqa: BLE001 (a tool bug must not crash the agent loop)
        return {"error": f"Tool error: {e}"}
    return {"error": f"Unknown tool '{name}'. Tools: {', '.join(TOOL_NAMES)}."}
