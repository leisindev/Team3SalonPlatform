"""Tab: client-stylist negotiation (Chapter 6): shared board, monitoring view, owner approval gate."""
from datetime import date

import pandas as pd
import streamlit as st

from features import negotiation as N
from features.booking_tools import BY_ID, SERVICES
from features.llm import cost_usd
from ui.common import add_to_queue, badge, card, esc, md, source_badge


def render(llm):
    st.subheader("Long-service negotiation")
    md('<p class="muted">Serves <b>stylists and clients</b>, with <b>owners</b> approving exceptions. '
       'Chapter 6: two agents for two sides of the platform take turns on a shared board to fit a '
       'long service into the stylist\'s week. Code checks every proposal; an after-hours slot or a '
       f'discount above 10% waits for the owner\'s approval. Prompts {N.PROMPT_VERSION}; cap '
       f'{N.MAX_MESSAGES} messages.</p>')

    titles = {f"{s['id']}: {s['title']}": s["id"] for s in N.SCENARIOS}
    sid = titles[st.selectbox("Scenario", list(titles), key="ng_pick")]
    sc = N.BY_SCENARIO[sid]
    _sides(sc)

    if st.button("Start the negotiation", type="primary"):
        start = len(llm.usage)
        try:
            res = N.negotiate(sid, llm)
        except Exception as e:
            st.error(f"The model call failed: {e}. Switch to cached demo mode in the sidebar.")
            return
        res["usage"] = llm.usage[start:]
        st.session_state["ng_result"] = res
        st.session_state.pop("ng_hold", None)
        st.session_state.pop("ng_decision", None)
        a = res["agreement"]
        if a and not a["owner_reasons"] and not a["client_problems"]:
            st.session_state["ng_hold"] = N.place_hold(res, owner_approved=False)

    res = st.session_state.get("ng_result")
    if not res or res["scenario"] != sid:
        return
    _board(res, sc)
    _monitor(res, sc)
    _gate(res, sc)


def _sides(sc):
    s, svc = BY_ID[sc["stylist_id"]], SERVICES[sc["service"]]
    opts = N.stylist_options(sc["stylist_id"], sc["service"])
    c1, c2 = st.columns(2)
    with c1:
        card("Client agent (private to the client)", [("Needs", sc["client_brief"])], badge("client side", "b-blue"))
    with c2:
        card("Stylist agent (private to the stylist)", [
            ("Stylist", f"{s['name']}, {s['shop']}"),
            ("Service", f"{svc['name']}, {svc['minutes']} min, listed ${svc['base_price']}"),
            ("Policy", f"up to 10% off (${round(svc['base_price'] * 0.9)}); more, or overtime, needs the owner"),
            ("Options", f"{sum(o['kind'] == 'regular' for o in opts)} regular, "
                        f"{sum(o['kind'] == 'overtime' for o in opts)} overtime"),
        ], badge("stylist side", "b-purple"))
    with st.expander("The stylist's options (what the stylist agent can offer)"):
        st.dataframe(pd.DataFrame(opts), hide_index=True, width="stretch")


def _when(p, res):
    o = next(x for x in res["options"] if x["slot_id"] == p["slot_id"])
    d = date.fromisoformat(o["date"])
    return o, f"{o['weekday'][:3]} {d.strftime('%b')} {d.day}, {o['start']} to {o['end']}"


def _board(res, sc):
    st.markdown("#### Shared board")
    base = SERVICES[sc["service"]]["base_price"]
    for m in res["board"]:
        left, right = st.columns([1, 1])
        col = left if m["from"] == "client" else right
        color = "#bcd0f7" if m["from"] == "client" else "#d7bdf2"
        extra = ""
        if m["proposal"]:
            o, when = _when(m["proposal"], res)
            disc = 1 - m["proposal"]["price"] / base
            extra = (badge(f"{when} · ${m['proposal']['price']:.0f}" + (f" ({disc:.0%} off)" if disc > 0.004 else ""), "b-green")
                     + (badge("overtime", "b-amber") if o["kind"] == "overtime" else ""))
        if m["invalid"]:
            extra += badge("Proposal removed: " + m["invalid"], "b-red")
        act = {"accept": "b-green", "decline": "b-red"}.get(m["action"], "b-grey")
        with col:
            md(f'<div class="card" style="border-color:{color}"><b>{m["n"]}. {m["from"]} agent</b> '
               f'{badge(m["action"], act)} {source_badge(m["source"])}<div>{esc(m["message"])}</div>{extra}</div>')


def _monitor(res, sc):
    st.markdown("#### Monitoring view")
    a = res["agreement"]
    usage = res.get("usage", [])
    c = st.columns(5)
    c[0].metric("Messages", f"{len(res['board'])} of {N.MAX_MESSAGES}")
    c[1].metric("Outcome", "agreed" if a else "no deal")
    c[2].metric("Price", f"${a['price']:.0f}" if a else "-", f"-{a['discount']:.0%}" if a and a["discount"] > 0 else None)
    c[3].metric("Proposals removed", len([p for p in res["problems"] if p["problem"].startswith("proposal removed")]))
    c[4].metric("Est. cost", f"${sum(u['usd'] for u in usage):.4f}",
                help="From token counts of these calls (live or recorded); canned turns are estimates.")
    md(badge("Status: " + res["status"], "b-green" if a else "b-amber")
       + "".join(badge("Owner approval needed: " + r, "b-amber") for r in (a or {}).get("owner_reasons", []))
       + (badge("Fits the client's needs", "b-green") if a and not a["client_problems"] else "")
       + "".join(badge("Doesn't fit the client: " + p, "b-red") for p in (a or {}).get("client_problems", [])))
    for p in res["problems"]:
        if p["problem"].startswith("budget"):
            md(badge(f"Message {p['n']}: client's budget amount withheld from the stylist", "b-purple"))
        else:
            st.caption(f"Message {p['n']} ({p['from']}): {p['problem']}")


def _gate(res, sc):
    a = res["agreement"]
    if not a:
        st.info("No agreement, so nothing is held. The client can try the booking agent or another stylist.")
        return
    hold = st.session_state.get("ng_hold")
    decision = st.session_state.get("ng_decision")
    if a["owner_reasons"] and not hold and decision != "declined" and not a["client_problems"]:
        st.markdown("#### Owner approval")
        st.warning("**This agreement needs the owner's approval before anything is held:** "
                   + "; ".join(a["owner_reasons"]) + ".")
        c1, c2, _ = st.columns([1, 1, 4])
        if c1.button("Owner: approve", type="primary"):
            st.session_state["ng_hold"] = N.place_hold(res, owner_approved=True)
            st.session_state["ng_decision"] = "approved"
            _count("owner_approved")
            st.rerun()
        if c2.button("Owner: decline"):
            st.session_state["ng_decision"] = "declined"
            _count("owner_declined")
            add_to_queue({"message": f"Negotiation {res['scenario']}: owner declined", "label": "negotiation",
                          "urgency": "-", "route": "owner", "why": "; ".join(a["owner_reasons"])})
            st.rerun()
        return
    if decision == "declined":
        md(badge("Owner declined: nothing was held", "b-red"))
        return
    if hold and "hold_id" in hold:
        card("Slot held for the client", [
            ("Stylist", f"{hold['stylist']}, {hold['shop']}"), ("When", f"{hold['date']}, {hold['start']} to {hold['end']}"),
            ("Agreed price", f"${hold['agreed_price']:.0f}"), ("Hold", f"{hold['hold_id']}: {hold['status']}")],
            badge("Held through the booking agent's hold tool", "b-purple")
            + (badge("Owner approved", "b-green") if hold.get("owner_approved") else badge("No owner approval needed", "b-grey")))
    elif hold:
        md(badge(hold["error"], "b-red"))


def _count(kind):
    g = st.session_state.setdefault("gate_events", {"approved": 0, "rejected": 0})
    g[kind] = g.get(kind, 0) + 1
