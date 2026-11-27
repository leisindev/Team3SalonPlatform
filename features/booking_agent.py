"""Booking agent (Chapter 5): one tool-using agent with plan mode and client approval.

Flow, in the style of the labs (custom loop, no framework):
1. PLAN MODE: one model call returns a JSON plan. Nothing is held yet.
2. The client approves or rejects the plan (an explicit button in the app).
3. ACT MODE: a ReAct loop with OpenAI function calling over 3 mock tools (booking_tools.py):
   the model calls one tool, reads the result, decides the next step, and finally replies with a
   summary. Hard cap: MAX_STEPS model calls per run.

Every model call goes through the shared gateway (features/llm.py), so live runs are recorded and
cached demo mode replays them. With no recording, a simple rule-based stand-in plays the agent's
part and every step is marked "canned".
"""

import json
import re
from datetime import date, timedelta

from .booking_prompts import BOOKING_SYSTEM_PROMPT, PROMPT_VERSION
from .booking_tools import (ALIASES, BY_ID, CAL_END, CAL_START, SERVICES, STYLISTS, TOOL_NAMES,
                            TOOL_SCHEMAS, check_availability, new_state, normalize_service, run_tool)
from .privacy import redact
from .triage import TODAY

FEATURE = "booking_agent"
MAX_STEPS = 8          # hard cap on model calls in ACT MODE
MAX_PLAN_STEPS = 6

DEMO_REQUESTS = [
    "Can I get a beard trim with Andre on Saturday morning?",
    "I'd like a balayage with someone who's good with curly hair, any weekday evening next week.",
    "Can I book a silk press with Mara on Saturday?",
    "Can I get my son a kids' haircut this Sunday?",
]
# Written Nov 27 before any v2 run, so they test v2 independently (see prompts.md).
EXTRA_REQUESTS = [
    "Could I get a fade with Marco any afternoon this week?",
    "Is there anyone who can do extensions on Thursday evening?",
    "Can I book a blowout with Ivy on Friday afternoon?",  # added Nov 27, before any v3 run
]

_TAG_RE = re.compile(r"</?\s*client_request\s*>", re.I)


def _services_line():
    return ", ".join(f"{k} ({v['minutes']} min)" for k, v in SERVICES.items())


def _request_block(request):
    return (f"Today's date: {TODAY}\nServices: {_services_line()}\n\n"
            f"<client_request>{_TAG_RE.sub('[tag removed]', redact(request)[0])}</client_request>")


# ---------- 1. plan mode ----------

def plan_messages(request):
    return [{"role": "system", "content": BOOKING_SYSTEM_PROMPT},
            {"role": "user", "content": "PLAN MODE\n\n" + _request_block(request)}]


def validate_plan(text):
    try:
        plan = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None, ["the plan was not valid JSON"]
    if not isinstance(plan, dict):
        return None, ["the plan was not a JSON object"]
    problems = []
    for k in ("understood_request", "service", "stylist_requested", "preferences", "steps", "will_hold",
              "needs_person"):
        if k not in plan:
            problems.append(f"missing {k}")
    steps = plan.get("steps", [])
    if not isinstance(steps, list) or len(steps) > MAX_PLAN_STEPS:
        problems.append(f"steps must be a list of at most {MAX_PLAN_STEPS}")
    elif any(not isinstance(s, dict) or s.get("tool") not in TOOL_NAMES for s in steps):
        problems.append("every step must use one of: " + ", ".join(TOOL_NAMES))
    if not isinstance(plan.get("will_hold"), bool):
        problems.append("will_hold must be true or false")
    return plan, problems


def make_plan(request, llm):
    text, source = llm.chat(plan_messages(request), feature=FEATURE, tag="booking_plan",
                            fallback=lambda: _canned_plan(request), temperature=0, json_mode=True)
    plan, problems = validate_plan(text)
    notes = []
    if plan and not problems:
        has_hold = any(s.get("tool") == "hold_slot" for s in plan["steps"])
        if plan.get("will_hold") and not has_hold:
            problems.append("will_hold is true but no step uses hold_slot")
        elif has_hold and not plan.get("will_hold"):
            # The steps are what the client sees and approves; the field must agree with them
            # (Nov 27 run: D1's plan listed hold_slot but said will_hold false).
            plan["will_hold"] = True
            notes.append("will_hold set to true by code: the plan's steps include hold_slot")
    return {"request": request, "plan": plan, "problems": problems, "notes": notes, "raw": text, "source": source,
            "needs_person": bool(plan) and str(plan.get("needs_person", "none")).strip().lower() != "none"}


# ---------- 3. act mode (ReAct loop) ----------

def act_messages(request, plan):
    return [{"role": "system", "content": BOOKING_SYSTEM_PROMPT},
            {"role": "user", "content": "ACT MODE\n\nThe client approved this plan:\n"
                                        + json.dumps(plan, ensure_ascii=False) + "\n\n" + _request_block(request)}]


def run_agent(request, plan, llm, approved, max_steps=MAX_STEPS):
    """Run the approved plan. `approved` is the client's click; hold_slot refuses without it."""
    state = new_state(approved, plan, llm)
    messages = act_messages(request, plan)
    trace = []
    for step in range(1, max_steps + 1):
        text, source = llm.chat(messages, feature=FEATURE, tag="booking_act",
                                fallback=lambda: _canned_act(messages, plan, request),
                                temperature=0, tools=TOOL_SCHEMAS)
        try:
            reply = json.loads(text)
            calls = reply.get("tool_calls") or []
            content = reply.get("content")
        except (json.JSONDecodeError, AttributeError, TypeError):
            trace.append({"step": step, "kind": "error", "content": "The model's reply could not be read.",
                          "source": source})
            return _outcome(state, trace, "stopped: unreadable reply", None, step, max_steps)

        if not calls:
            trace.append({"step": step, "kind": "final", "content": content or "", "source": source})
            return _outcome(state, trace, "done", content, step, max_steps)

        messages.append({"role": "assistant", "content": content,
                         "tool_calls": [{"id": c["id"], "type": "function",
                                         "function": {"name": c["name"], "arguments": c["arguments"]}}
                                        for c in calls]})
        for c in calls:
            try:
                args = json.loads(c["arguments"] or "{}")
            except json.JSONDecodeError:
                args, result = {}, {"error": "Arguments were not valid JSON."}
            else:
                result = run_tool(c["name"], args, state)
            messages.append({"role": "tool", "tool_call_id": c["id"],
                             "content": json.dumps(result, ensure_ascii=False)})
            trace.append({"step": step, "kind": "tool", "thought": content, "tool": c["name"],
                          "args": args, "result": result, "source": source})
    return _outcome(state, trace, f"stopped: step cap ({max_steps}) reached", None, max_steps, max_steps)


def _outcome(state, trace, status, summary, steps_used, max_steps):
    return {"status": status, "hold": state["hold"], "summary": summary, "trace": trace,
            "steps_used": steps_used, "max_steps": max_steps,
            "sources": sorted({t["source"] for t in trace})}


# ---------- canned stand-in (cached mode, no recording) ----------

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _guess_service(text):
    t = text.lower()
    for name in sorted(list(SERVICES) + list(ALIASES), key=len, reverse=True):
        if name in t:
            return normalize_service(name)
    return None


def _guess_name(text):
    for s in STYLISTS:
        if re.search(rf"\b{s['name'].lower()}\b", text.lower()):
            return s["name"]
    return ""


def _canned_plan(request):
    svc = _guess_service(request) or "unclear"
    name = _guess_name(request)
    return json.dumps({
        "understood_request": "[canned] No recorded run for this request; rule-based stand-in.",
        "service": svc,
        "stylist_requested": name or "any",
        "preferences": [p for p in [name and f"stylist: {name}"] if p],
        "steps": [{"tool": "search_stylists", "purpose": "Find stylists who offer the service."},
                  {"tool": "check_availability", "purpose": "Find an open time that fits."},
                  {"tool": "hold_slot", "purpose": "Hold the best-fitting slot for the client."}],
        "will_hold": svc != "unclear",
        "needs_person": "none",
    })


def _candidate_dates(request):
    t = request.lower()
    start = CAL_START + timedelta(days=7) if "next week" in t else CAL_START
    days = [start + timedelta(days=i) for i in range(7)]
    named = [d for d in days if _DAYS[d.weekday()] in t]
    if named:
        return named
    if "weekday" in t:
        return [d for d in days if d.weekday() < 5]
    return [CAL_START + timedelta(days=i) for i in range((CAL_END - CAL_START).days + 1)]


def _part(request):
    t = request.lower()
    return next((p for p in ("morning", "afternoon", "evening") if p in t), "any")


def _canned_act(messages, plan, request):
    tool_msgs = [m for m in messages if m["role"] == "tool"]
    last = json.loads(tool_msgs[-1]["content"]) if tool_msgs else None
    n = len(tool_msgs) + 1

    def call(name, args):
        return json.dumps({"content": None, "tool_calls": [{"id": f"call_canned_{n}", "name": name,
                                                            "arguments": json.dumps(args)}]})

    def final(text):
        return json.dumps({"content": "[canned] " + text, "tool_calls": []})

    svc = normalize_service(plan.get("service", "")) or _guess_service(request)
    if not svc:
        return final("I couldn't tell which service you want, so nothing is held.")
    if not tool_msgs:
        name = _guess_name(request)
        return call("search_stylists", {"service": svc, "specialty": "" if name else request,
                                        "name": name, "shop": ""})
    if "results" in last:
        if not last["results"]:
            return final("No stylist matched, so nothing is held.")
        sid = last["results"][0]["stylist_id"]
        dates = _candidate_dates(request)
        if all(d.weekday() == 6 for d in dates):  # only Sundays asked for: let the tool say why
            return call("check_availability", {"stylist_id": sid, "date": dates[0].isoformat(),
                                               "service": svc, "part_of_day": _part(request)})
        for d in dates:
            if d.weekday() == 6:
                continue
            probe = check_availability(sid, d.isoformat(), svc, _part(request))
            if probe.get("open_slots"):
                return call("check_availability", {"stylist_id": sid, "date": d.isoformat(),
                                                   "service": svc, "part_of_day": _part(request)})
        return final(f"{BY_ID[sid]['name']} has no open time that fits, so nothing is held.")
    if last.get("open_slots") and plan.get("will_hold") and not any(
            '"hold_id"' in m["content"] for m in tool_msgs):
        return call("hold_slot", {"slot_id": last["open_slots"][0]["slot_id"], "service": svc})
    if "hold_id" in last:
        return final(f"{last['stylist']} at {last['shop']}, {last['date']} at {last['start']}, "
                     f"is held for 2 hours until you confirm.")
    return final("Nothing was held. " + last.get("error", last.get("note", "")))
