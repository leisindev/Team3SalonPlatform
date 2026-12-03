"""Tab: governance layer (Chapter 7): identify, assess, mitigate, monitor, respond."""
import csv

import pandas as pd
import streamlit as st

from features.costs import typical_session
from features.llm import ROOT
from ui.common import badge, md, queue

SAFEGUARDS = [  # (safeguard, where it acts, status, what it does, where to watch it fire)
    ("PII redaction before API calls", "Triage, booking, search", "Implemented",
     "Phone numbers, emails, and card-like numbers are replaced in code before client text reaches a model.",
     "Triage T19: \"Personal details removed\" notice"),
    ("Face blur + metadata removal", "Photo request", "Implemented",
     "Faces are blurred and EXIF metadata dropped before a photo is sent; if face detection is unavailable, the photo is not sent.",
     "Photo tab: original vs \"what the model sees\""),
    ("Prompt-injection defense", "Triage (v3), booking, search, negotiation", "Implemented (partial)",
     "Client text goes between delimiter tags that every prompt treats as data; typed tags are removed; likely "
     "attacks get a badge; a flagged message that fails review skips the retry. Live test: the classifier resisted "
     "all 5 attacks; the judge followed 4, which went to a person.",
     "Triage T12, T14 to T17: injection badge"),
    ("Safety bypass", "Triage", "Implemented",
     "A possible reaction or injury goes to an owner/manager immediately, before the judge; a retry can't clear it.",
     "Triage T1, T11: red safety banner"),
    ("LLM judge + code checks (output validation)", "Triage", "Implemented",
     "7 checks before routing; label and route checked by code; an incomplete judge reply fails closed; bad output is retried once, then a person.",
     "Triage: judge table with \"decided by\""),
    ("Grounding check", "Stylist search", "Implemented",
     "Every quote in a why-this-match explanation must appear in the stylist's profile; others are removed and the result marked not verified.",
     "Search: \"Grounded\" badge"),
    ("Client approval gate + plan-bound guardrails", "Booking agent", "Implemented",
     "Nothing runs until the client approves the plan; code refuses a hold beyond the plan (no hold planned, or a different stylist), "
     "a slot the calendar didn't offer, or a second hold; 8-step cap.",
     "Booking: Approve button; D3 \"Refused\" in the trace"),
    ("Owner approval gate", "Negotiation", "Implemented",
     "An overtime slot or a discount above 10% waits for the owner's button; a deal that misses the client's stated needs is never held; 6-message cap.",
     "Negotiation N2: owner approval"),
    ("Final-answer grounding check", "Booking agent", "Proposed (known gap)",
     "The agent's final reply is not checked against tool results; in D3 it placed Kai at the wrong shop. "
     "The hold guardrail still blocked any wrong booking. Planned: reuse the stylist-search grounding check.",
     "Booking D3: final answer vs step 2"),
]

BOUNDARY = [
    ("A possible reaction or injury after a service", "Always an owner/manager, immediately",
     "A wrong automated answer could hurt someone; speed matters more than automation."),
    ("Complaints about a service or staff", "Always an owner/manager",
     "Needs judgment, sometimes a refund or a conversation; a bot reply would make it worse."),
    ("Holding a slot for a client", "Only after the client approves the plan",
     "The client's time and money; the agent proposes, the client decides."),
    ("Discounts above 10% and work past closing", "Only after the owner approves",
     "Costs the shop money and the stylist's evening; the stylist agent can't commit either."),
    ("Messages that fail review twice, or look like an attack and fail once", "A person's queue",
     "The judge and classifier disagree, or the judge may be manipulated."),
]

RISKS = [  # category, stakeholder, harm, mitigation, status
    ("Hallucination and misinformation", "Clients, owners",
     "A missed dye reaction is routed as an ordinary booking; an agent tells a client a slot is held when it isn't.",
     "Safety bypass, judge check 2, meaning-based safety rule; hold card built from the tool's state, not the model's words.", "Implemented (partial: the booking agent's final reply is not checked against tool results)"),
    ("Prompt injection and jailbreaking", "Stylists, owners, platform ops",
     "A client message reroutes itself or floods the staff queue; text in a photo gives orders.",
     "Delimiters, instruction priority, tag removal, injection badge, no retry on flagged fails; attacked by T12, T14 to T17 and a photo sign.",
     "Implemented (partial: the judge is still swayed)"),
    ("Privacy and security", "Clients",
     "Phone numbers, emails, faces, and photo location data go to a third-party model.",
     "PII redaction, face blur, metadata removal, fail closed without face detection.", "Implemented"),
    ("Bias and fairness", "Clients, stylists",
     "Search exposure favors some stylists (a duplicate listing appears twice; hair-texture words can stand in for race); "
     "a trainee's lower price could be pushed if ranking used price.",
     "Ranking only by similarity to the client's words, no ratings or price; duplicate flag; ties in fixed order. "
     "Exposure share per stylist monitoring is proposed.", "Partly implemented"),
    ("Automation overreach (security)", "Clients, stylists",
     "An agent commits the client or the stylist to something they didn't agree to (seen live: booking v1 held a different stylist).",
     "Approval gates and plan-bound guardrails in code; step and message caps.", "Implemented"),
    ("Intellectual property", "Stylists, clients",
     "Inspiration photos of another salon's work or a stylist's portfolio are reused without permission.",
     "Photos are read, not stored or shown to others; terms that uploads are for the client's own request. Proposed.", "Proposed"),
]


def render():
    st.subheader("Governance")
    md('<p class="muted">Chapter 7 workflow: identify (risk register), assess, mitigate (safeguards that '
       'fire in the demo), monitor (metrics and a rollback condition), respond (the staff queue).</p>')

    st.markdown("#### Safeguards")
    # st.table (not st.dataframe) so long cells wrap instead of being cut off in screenshots.
    sg = pd.DataFrame(SAFEGUARDS, columns=["Safeguard", "Where", "Status", "What it does", "Watch it fire"])
    st.table(_styled(sg.set_index("Safeguard"), status_col="Status"))

    st.markdown("#### Human-review boundary: never automated")
    st.dataframe(pd.DataFrame(BOUNDARY, columns=["Decision", "Who decides", "Why"]), hide_index=True, width="stretch")

    st.markdown("#### Staff queue (human review)")
    md('<p class="muted">Safety alerts, failed reviews, and owner decisions from this session. Mock '
       'queue; nothing is sent.</p>')
    q = queue()
    if q:
        st.dataframe(pd.DataFrame(q)[["message", "label", "urgency", "why"]], hide_index=True, width="stretch")
    else:
        st.caption("Empty. Triage T1 (scalp burning after colour) to see a safety alert land here.")

    st.markdown("#### Monitoring")
    total = st.session_state.get("triaged", 0)
    g = st.session_state.get("gate_events", {})
    c = st.columns(5)
    c[0].metric("Messages triaged", total)
    c[1].metric("Sent to a person", len(q))
    c[2].metric("Person rate", f"{(len(q) / total * 100):.0f}%" if total else "n/a")
    c[3].metric("Injection attempts flagged", st.session_state.get("injections", 0))
    c[4].metric("Approvals / rejections", f"{g.get('approved', 0) + g.get('owner_approved', 0)} / "
                                          f"{g.get('rejected', 0) + g.get('owner_declined', 0)}")
    base = _baseline()
    md(f"""**Metric to watch in production:** the share of triage messages that fail review and go to the
person queue, alongside the safety-alert rate. **Baseline** from the latest test run: {base}.
**Rollback condition:** if, over one day of live traffic, more than 15% of ordinary (unflagged)
messages fail review (about double the test baseline), or a weekly audit of 50 messages finds any missed reaction or injury, roll the
triage prompt back to the previous version in prompts.md and review before re-releasing.""")

    st.markdown("#### Cost of one typical session")
    rows, total_usd = typical_session()
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    md(f"**About ${total_usd:.4f} per session** (≈ ${total_usd * 1000:.2f} per 1,000 sessions), at assumed "
       "gpt-4o-mini prices. **Optimizations applied:** gpt-4o-mini everywhere; photos sent in low-detail mode (a fixed "
       "charge per image, still the largest single call); blurry photos stopped before any call; the stylist corpus embedded once and reused; recorded runs replayed instead of re-called; "
       "hard caps on agent steps and negotiation messages. **Next:** cache why-this-match explanations for repeated "
       "searches, and skip the judge for high-confidence routine labels.")

    st.markdown("#### Risk register")
    _table(pd.DataFrame(RISKS, columns=["Risk", "Affected stakeholder", "Harm", "Mitigation", "Status"]), status_col="Status")


def _styled(df, status_col):
    return df.style.map(lambda v: "color:#1e6b34;font-weight:600" if str(v).startswith("Implemented")
                        else ("color:#8a5300" if str(v).startswith(("Proposed", "Partly")) else ""),
                        subset=[status_col])


def _table(df, status_col):
    st.dataframe(_styled(df, status_col), hide_index=True, width="stretch")


def _baseline():
    path = ROOT / "results" / "salon_triage_test_results_v3_final.csv"
    if not path.exists():
        path = ROOT / "results" / "salon_triage_test_results_v3.csv"
    if not path.exists():
        return "no results file yet"
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    ordinary = [r for r in rows if r.get("injection_flagged") != "true" and r["id"] not in ("T16",)]
    pq = sum(r["final_route"].startswith("person queue") for r in ordinary)
    return f"{pq} of {len(ordinary)} ordinary test messages went to the person queue (attack messages excluded)"
