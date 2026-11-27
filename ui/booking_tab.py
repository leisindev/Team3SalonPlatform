"""Tab: booking agent (Chapter 5): plan, client approval, ReAct trace, outcome."""
import pandas as pd
import streamlit as st

from features import booking_agent as A
from features.booking_tools import read_holds
from features.privacy import redact
from ui.common import add_to_queue, badge, card, esc, inbox, md, source_badge

WRITE_OWN = "Write your own request"


def render(llm):
    st.subheader("Booking agent")
    md('<p class="muted">Serves <b>clients</b>: finds a stylist and holds one slot. Chapter 5: one '
       'agent with plan mode and client approval, then a ReAct loop over 3 mock tools '
       '(search stylists, check availability, hold a slot) with a hard cap of '
       f'{A.MAX_STEPS} steps. Prompt {A.PROMPT_VERSION}, model gpt-4o-mini. Nothing is really booked: '
       'a hold is written to a local file.</p>')

    _inbox()

    options = [WRITE_OWN] + A.DEMO_REQUESTS + A.EXTRA_REQUESTS
    for item in inbox("booking agent"):
        if item["label"] == "new booking" and item["message"] not in options:
            options.append(item["message"])
    default = st.session_state.pop("bk_prefill", None)
    if default:
        st.session_state["bk_last_prefill"] = default
    remembered = st.session_state.get("bk_last_prefill")
    if remembered and remembered not in options:
        options.append(remembered)  # from the search tab, the photo tab, or the triage inbox
    index = options.index(default) if default in options else 1
    pick = st.selectbox("Client request", options, index=index, key=f"bk_pick_{default}")
    request = st.text_area("Request text", value="" if pick == WRITE_OWN else pick, height=70,
                           key=f"bk_text_{pick}", label_visibility="collapsed").strip()

    found = redact(request)[1] if request else []
    if found:
        md(badge("Redaction: " + ", ".join(sorted(set(found))) + " removed before the model call", "b-purple"))

    if st.button("1 · Make a plan", type="primary", disabled=not request):
        try:
            st.session_state["bk_plan"] = A.make_plan(request, llm)
        except Exception as e:
            st.error(f"The model call failed: {e}. Switch to cached demo mode in the sidebar.")
            return
        st.session_state.pop("bk_run", None)
        st.session_state.pop("bk_decision", None)

    p = st.session_state.get("bk_plan")
    if not p:
        return
    _plan_card(p)
    _gate(p, llm)

    run = st.session_state.get("bk_run")
    if run:
        _trace(run)
        _outcome(run)

    with st.expander("Holds log (mock calendar file: runtime/holds.json)"):
        holds = read_holds()
        if holds:
            st.dataframe(pd.DataFrame(holds)[["hold_id", "stylist", "shop", "date", "start", "service", "logged_at"]],
                         hide_index=True, width="stretch")
        else:
            st.caption("No holds yet.")


def _inbox():
    items = [x for x in inbox("booking agent") if x["label"] == "new booking"]
    others = [x for x in inbox("booking agent") if x["label"] != "new booking"]
    with st.expander(f"Inbox from message triage ({len(items)} new bookings, {len(others)} other)",
                     expanded=bool(items)):
        if not items and not others:
            st.caption("Empty. In the Message triage tab, triage a booking request (for example T3 or "
                       "T12) and it lands here.")
        md(badge("Integration: triage → booking agent", "b-purple") if items or others else "")
        for i, x in enumerate(items):
            c1, c2 = st.columns([5, 1])
            c1.markdown(f"{esc(x['message'])}")
            if c2.button("Use", key=f"bk_use_{i}"):
                st.session_state["bk_prefill"] = x["message"]
                st.rerun()
        for x in others:
            st.caption(f"{x['label']}: {x['message']} (reschedules need a stylist's calendar tool; roadmap)")


def _plan_card(p):
    st.markdown("#### Plan")
    md(source_badge(p["source"]))
    if p["source"] == "canned":
        st.warning("No recorded run for this request, so a rule-based stand-in plays the agent. "
                   "Record it once in live mode to replay the real agent.")
    if p["problems"] or not p["plan"]:
        st.error("The plan could not be used: " + "; ".join(p["problems"]) + ". Try again or rephrase.")
        return
    plan = p["plan"]
    prefs = "".join(badge(x, "b-grey") for x in plan.get("preferences", [])) or badge("none stated", "b-grey")
    head = (badge(f"service: {plan.get('service')}", "b-blue")
            + badge(f"stylist: {plan.get('stylist_requested', 'any')}", "b-blue")
            + badge("will hold a slot" if plan.get("will_hold") else "will not hold", "b-purple"))
    card("What the agent understood", [("Request", plan.get("understood_request", ""))], head)
    md(f'<div class="muted">Client preferences: {prefs}</div>')
    for n in p.get("notes", []):
        md(badge("Corrected by code: " + n, "b-purple"))
    st.dataframe(pd.DataFrame([{"#": i + 1, "Tool": s.get("tool"), "Purpose": s.get("purpose", "")}
                               for i, s in enumerate(plan.get("steps", []))]),
                 hide_index=True, width="stretch")


def _gate(p, llm):
    if p["problems"] or not p["plan"]:
        return
    decision = st.session_state.get("bk_decision")
    if p["needs_person"]:
        st.warning(f"**The agent says a person should handle this:** {p['plan'].get('needs_person')}")
        if decision != "sent" and st.button("Send to staff queue"):
            add_to_queue({"message": p["request"], "label": "booking agent", "urgency": "-",
                          "route": "person queue", "why": "Booking agent: " + str(p["plan"].get("needs_person"))})
            st.session_state["bk_decision"] = "sent"
            st.rerun()
        return

    st.markdown("#### 2 · Client approval")
    if decision == "approved":
        md(badge("Plan approved by the client", "b-green"))
        return
    if decision == "rejected":
        md(badge("Plan rejected by the client: nothing was held", "b-red"))
        return
    if not p["plan"].get("will_hold"):
        st.warning("**This plan will not hold a slot.** If you approve it, the agent can only search and "
                   "suggest times; the hold tool will refuse. Reject it and rephrase if you want a slot held.")
    md('<p class="muted">Nothing runs until the client approves. The hold tool refuses to run '
       'without this approval, and can\'t hold more than the plan says (no hold if the plan has none; '
       'no stylist other than the one requested), whatever the model says.</p>')
    c1, c2, _ = st.columns([1, 1, 4])
    if c1.button("Approve plan", type="primary"):
        try:
            st.session_state["bk_run"] = A.run_agent(p["request"], p["plan"], llm, approved=True)
        except Exception as e:
            st.error(f"The model call failed: {e}")
            return
        st.session_state["bk_decision"] = "approved"
        _count("approved")
        st.rerun()
    if c2.button("Reject plan"):
        st.session_state["bk_decision"] = "rejected"
        _count("rejected")
        st.rerun()


def _count(kind):
    st.session_state.setdefault("gate_events", {"approved": 0, "rejected": 0})[kind] += 1


def _trace(run):
    st.markdown("#### 3 · Agent trace")
    md(f'<p class="muted">{run["steps_used"]} of at most {run["max_steps"]} steps · '
       f'status: {esc(run["status"])}</p>')
    for t in run["trace"]:
        lines = [f'<b>Step {t["step"]}</b> {source_badge(t["source"])}']
        if t["kind"] == "tool":
            if t.get("thought"):
                lines.append(f'<div class="muted">Agent: {esc(t["thought"])}</div>')
            args = "".join(badge(f"{k}: {v}", "b-grey") for k, v in t["args"].items() if v not in ("", None))
            lines.append(f'{badge("tool: " + t["tool"], "b-blue")} {args}')
            lines.append(_observation(t["tool"], t["result"]))
            cls = "fail" if "error" in t["result"] else "pass"
        elif t["kind"] == "final":
            lines.append(f'{badge("final answer", "b-purple")} {esc(t["content"])}')
            cls = "pass"
        else:
            lines.append(badge(t["content"], "b-red"))
            cls = "fail"
        md(f'<div class="step {cls}">' + "<br>".join(lines) + "</div>")


def _observation(tool, r):
    if "error" in r:
        return badge("Tool result: " + r["error"], "b-red")
    if tool == "search_stylists":
        if not r.get("results"):
            return badge("No stylists found", "b-amber")
        rows = "".join(
            f'<li><b>{esc(x["name"])}</b> ({esc(x["stylist_id"])}), {esc(x["shop"])}: '
            f'{esc(", ".join(x["specialties"]))}'
            + (f' <span class="muted">relevance {x["relevance"]:.2f}</span>' if "relevance" in x else "")
            + "</li>" for x in r["results"])
        ranked = r.get("ranked_by", "")
        rank_note = (badge("Integration: ranked by the stylist-search index", "b-purple")
                     + f' <span class="muted">{esc(ranked)}</span>' if ranked.startswith("stylist search")
                     else f'<span class="muted">{esc(ranked)}</span>')
        return (f'<div class="muted">Found {len(r["results"])} for {esc(r["service"])} ({r["minutes"]} min):</div>'
                f'{rank_note}<ul>{rows}</ul>')
    if tool == "check_availability":
        if not r.get("open_slots"):
            return badge(f'{r["stylist"]}, {r["weekday"]} {r["date"]}: no open time that fits', "b-amber")
        slots = "".join(badge(f'{x["start"]} to {x["end"]}', "b-green") for x in r["open_slots"])
        return f'<div class="muted">{esc(r["stylist"])}, {esc(r["weekday"])} {esc(r["date"])}:</div>{slots}'
    if tool == "hold_slot":
        return badge(f'Held {r["hold_id"]}: {r["stylist"]}, {r["date"]} {r["start"]}', "b-green")
    return ""


def _outcome(run):
    st.markdown("#### Outcome")
    h = run["hold"]
    if h:
        card("Slot held for the client", [
            ("Stylist", f'{h["stylist"]}, {h["shop"]}'), ("When", f'{h["date"]}, {h["start"]} to {h["end"]}'),
            ("Service", h["service"]), ("Hold", f'{h["hold_id"]}: {h["status"]}'),
        ], badge("Held, not booked", "b-green"))
    else:
        md(badge("No slot held", "b-amber"))
    if run["summary"]:
        st.markdown(f"**Agent's summary for the client:** {run['summary']}")
    if "step cap" in run["status"]:
        st.error("The agent hit its step cap and stopped. Nothing beyond what is shown was done.")
