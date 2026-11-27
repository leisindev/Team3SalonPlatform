"""Team 3 Salon Platform: Streamlit app.

Run:  streamlit run app.py
Live mode reads OPENAI_API_KEY from the environment. With no key, the app runs in cached demo
mode and replays recorded runs from recorded_runs/.
"""
import os

import streamlit as st

from features.llm import LLM
from ui import booking_tab, governance_tab, negotiation_tab, photo_tab, search_tab, triage_tab
from ui.common import badge, inject_css, md, queue

st.set_page_config(page_title="Team 3 Salon Platform", page_icon="✂️", layout="wide")
inject_css()


def get_llm(force_cached):
    """One gateway per session; rebuilt only when the mode changes."""
    want = "cached" if force_cached or not os.environ.get("OPENAI_API_KEY") else "live"
    llm = st.session_state.get("llm")
    if llm is None or llm.mode != want:
        llm = LLM(force_cached=force_cached)
        st.session_state["llm"] = llm
    return llm


with st.sidebar:
    st.markdown("### ✂️ Team 3 Salon Platform")
    st.caption("AI-assisted booking for salon and barbershop clients, stylists, and owners. "
               "All data is synthetic.")
    has_key = bool(os.environ.get("OPENAI_API_KEY"))
    force_cached = st.toggle("Cached demo mode", value=not has_key, disabled=not has_key,
                             help="Replays recorded runs; no API key, no cost. "
                                  "Live mode needs OPENAI_API_KEY set in the environment.")
    llm = get_llm(force_cached)
    if llm.mode == "live":
        md(badge("LIVE: gpt-4o-mini", "b-green"))
        st.caption("Every call is recorded to recorded_runs/ for cached demo mode.")
    else:
        md(badge("CACHED DEMO MODE", "b-blue"))
        st.caption(f"{len(llm.recorded)} recorded responses loaded. "
                   + ("" if has_key else "No OPENAI_API_KEY found."))
    st.divider()
    md(f"Staff queue: {badge(len(queue()), 'b-red' if queue() else 'b-grey')}")
    st.caption("Safety rails: mock tools only; no real messages or payments; caps: triage retries once, "
               "the booking agent stops at 8 steps, a negotiation at 6 messages.")

tabs = st.tabs(["Message triage", "Photo request", "Stylist search", "Booking agent",
                "Negotiation", "Governance"])
with tabs[0]:
    triage_tab.render(llm)
with tabs[1]:
    photo_tab.render(llm)
with tabs[2]:
    search_tab.render(llm)
with tabs[3]:
    booking_tab.render(llm)
with tabs[4]:
    negotiation_tab.render(llm)
with tabs[5]:
    governance_tab.render()

with st.sidebar:  # rendered last, so it counts this run's calls
    st.caption(f"This session: {len(llm.usage)} model calls, about ${llm.session_cost():.4f}"
               + (" (replayed and canned calls are priced as if live)." if llm.mode != "live" else "."))
