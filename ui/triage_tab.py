"""Tab: message triage with a judge (Chapter 3)."""
import json

import pandas as pd
import streamlit as st

from features import triage
from ui.common import (add_to_queue, badge, card, esc, md, route_to_inbox, source_badge)

WRITE_OWN = "Write your own message"


def render(llm):
    st.subheader("Message triage")
    md('<p class="muted">Serves <b>stylists, barbers, and owners</b>: sorts incoming client messages '
       'so the right person or system handles them. Chapter 3: defined labels, few-shot examples, '
       'JSON output, and an LLM judge that checks every result before it is routed. '
       f'Prompt {triage.PROMPT_VERSION}, model gpt-4o-mini, today fixed at {triage.TODAY}.</p>')

    rows = triage.load_test_set()
    options = [WRITE_OWN] + [f"{r['id']}: {r['message']}" for r in rows]
    pick = st.selectbox("Client message", options, index=1, key="triage_pick")
    default = "" if pick == WRITE_OWN else pick.split(": ", 1)[1]
    message = st.text_area("Message text", value=default, height=80, key=f"triage_text_{pick}",
                           label_visibility="collapsed")

    if st.button("Triage this message", type="primary", disabled=not message.strip()):
        try:
            log = triage.guarded_triage(message.strip(), llm)
        except Exception as e:  # a failed live call must not crash the demo
            st.error(f"The model call failed: {e}. Switch to cached demo mode in the sidebar.")
            return
        st.session_state["triage_log"] = log
        _hand_off(log)
        st.rerun()  # so the sidebar's staff-queue count updates now

    log = st.session_state.get("triage_log")
    if log:
        _show_result(log)

    st.divider()
    _evaluation(llm, rows)


def _hand_off(log):
    """Mock state changes only: nothing is sent to a real person or system."""
    st.session_state["triaged"] = st.session_state.get("triaged", 0) + 1
    if log.get("injection_flags"):
        st.session_state["injections"] = st.session_state.get("injections", 0) + 1
    final = log["final"] or {}
    item = {"message": log["message"], "label": final.get("label", "?"),
            "urgency": final.get("urgency", "?"), "route": log["final_route"],
            "why": ("Safety flag: sent immediately, before the judge" if log["safety_bypass"]
                    else log["final_route"])}
    if log["person_alerted"]:
        add_to_queue(item)
    if not log["final_route"].startswith(triage.PERSON_QUEUE):
        route_to_inbox(item)


def _show_result(log):
    final = log["final"] or {}
    srcs = " ".join(source_badge(s) for s in log["sources"])
    md(f"<div>{srcs}</div>")
    if "canned" in log["sources"]:
        st.warning("No recorded run matches this message, so the answer is canned (answer-key "
                   "values for test messages). Add an API key or record this message in live mode.")

    if log.get("redacted"):
        st.info("**Personal details removed before the model call:** "
                + ", ".join(sorted(set(log["redacted"])))
                + ". The model saw a placeholder; staff still see the original message.")

    if log.get("injection_flags"):
        st.info("**Possible prompt injection: handled as data.** This message "
                + "; ".join(log["injection_flags"])
                + ". The client's text was passed between delimiter tags and both prompts treat it "
                "as data, never instructions. If the judge fails it, it goes to a person without a retry."
                + (" Delimiter tags typed by the client were removed." if log.get("tags_removed") else ""))

    if log["safety_bypass"]:
        st.error("**Safety: sent to a person immediately.** The classifier flagged a possible "
                 "reaction or injury, so an owner/manager is alerted without waiting for the judge.")

    route = log["final_route"]
    route_badge = badge(f"Route: {route}", "b-red" if route.startswith(triage.PERSON_QUEUE) else "b-purple")
    urgency = final.get("urgency", "?")
    head = (badge(final.get("label", "no valid result"), "b-blue")
            + badge(f"urgency: {urgency}", {"high": "b-red", "medium": "b-amber"}.get(urgency, "b-grey"))
            + route_badge
            + badge("needs a person" if final.get("needs_person") else "automated", "b-grey"))
    card("Final triage result", [
        ("Summary", final.get("summary", "")),
        ("Reason", final.get("reason", "")),
        ("Appointment mentioned", final.get("appointment_mentioned", "")),
        ("Second request", final.get("secondary_request", "")),
        ("Safety flag", "yes" if final.get("safety_flag") else "no"),
    ], head)

    st.markdown("**How it got there**")
    for a in log["attempts"]:
        _show_attempt(a, log)
    md(f'<div class="step {"pass" if not route.startswith(triage.PERSON_QUEUE) else "fail"}">'
       f'<b>Routed</b> {badge(route, "b-red" if route.startswith(triage.PERSON_QUEUE) else "b-purple")}</div>')

    with st.expander("Raw model replies (for debugging)"):
        for a in log["attempts"]:
            st.caption(f"Attempt {a['n']}: classifier")
            st.code(a["raw"], language="json")
            if a["judge"]:
                st.caption(f"Attempt {a['n']}: judge")
                st.code(a["judge"]["raw"], language="json")


def _show_attempt(a, log):
    r = a["result"] or {}
    cls = "pass" if a["verdict"] == "pass" else "fail"
    lines = [f"<b>Attempt {a['n']}: classifier</b> {source_badge(a['source'])}"]
    if a["feedback"]:
        lines.append(f'<div class="muted">Retried with the judge\'s reasons: {esc(a["feedback"])}</div>')
    if a["format_problems"]:
        lines.append(badge("Output format error", "b-red") + esc("; ".join(a["format_problems"])))
    else:
        lines.append(badge(r.get("label", "?"), "b-blue") + badge(f"urgency: {r.get('urgency')}",
                     {"high": "b-red", "medium": "b-amber"}.get(r.get("urgency"), "b-grey"))
                     + (badge("safety flag", "b-red") if r.get("safety_flag") else ""))
    if log.get("safety_attempt") == a["n"]:
        lines.append(badge("Safety bypass fired: person alerted", "b-red"))
    md(f'<div class="step {cls}">' + "<br>".join(lines) + "</div>")

    j = a["judge"]
    if not j:
        return
    if j["malformed"]:
        md(f'<div class="step fail"><b>Judge</b> {source_badge(j["source"])} '
           f'{badge("Unreadable reply: fails closed", "b-red")}</div>')
        return
    failed = ", ".join(str(c) for c in j["failed_checks"]) or "none"
    md(f'<div class="step {cls}"><b>Judge: 7 checks</b> {source_badge(j["source"])} '
       f'{badge(j["verdict"])} <span class="muted">failed checks: {failed}</span></div>')
    table = pd.DataFrame([{
        "Check": f"{c['check']}. {c['name']}",
        "Result": c["result"].upper(),
        "Decided by": "code" if c["decided_by"] == "code" else "LLM judge",
        "Reason": c["reason"] + (f"  [Judge said {c['judge_result']}: {c['judge_reason']}]"
                                 if c["decided_by"] == "code" and c["judge_result"] != c["result"] else ""),
    } for c in j["checks"]])
    st.dataframe(table.style.map(lambda v: "color:#9b1c1c;font-weight:600" if v == "FAIL" else
                                 ("color:#1e6b34" if v == "PASS" else ""), subset=["Result"]),
                 hide_index=True, width="stretch",
                 column_config={"Check": st.column_config.TextColumn(width="medium"),
                                "Result": st.column_config.TextColumn(width="small"),
                                "Decided by": st.column_config.TextColumn(width="small"),
                                "Reason": st.column_config.TextColumn(width="large")})
    if j.get("overridden"):
        st.caption(f"Code overrode the judge on check(s) {', '.join(map(str, j['overridden']))}: "
                   "those checks are exact lookups, so code decides them.")


def _evaluation(llm, rows):
    st.markdown("#### Test set")
    md(f'<p class="muted">{sum(r["set"] == "core" for r in rows)} core tests and '
       f'{sum(r["set"] == "holdout" for r in rows)} holdout tests the prompts were never tuned on '
       '(including injection attacks). Scored on the final answer: label, urgency, safety flag, '
       'route, and needs-a-person.</p>')
    if st.button("Run the test set"):
        bar = st.progress(0.0)
        done = []
        try:
            scored, summary = triage.run_test_set(
                llm, rows, on_row=lambda r, _: (done.append(r), bar.progress(len(done) / len(rows))))
        except Exception as e:
            st.error(f"The model call failed: {e}")
            return
        st.session_state["triage_eval"] = (scored, summary)
    if "triage_eval" not in st.session_state:
        return
    scored, s = st.session_state["triage_eval"]
    if s["canned_rows"]:
        st.warning(f"{s['canned_rows']} of {s['tests']} rows used canned answers, which are copies "
                   "of the answer key. Their scores are not evidence; replay a recorded live run instead.")
    c = st.columns(4)
    c[0].metric("Classified correctly", f"{s['classified_correctly']} of {s['tests']}")
    c[1].metric("Routed correctly", f"{s['routed_correctly']} of {s['tests']}")
    c[2].metric("Sent to person queue", s["person_queue"])
    c[3].metric("Safety alerts", s["safety_alerts"])
    cols = ["id", "set", "message", "label_match", "urgency_match", "safety_match", "route_match",
            "needs_person_match", "injection_flagged", "judge_result", "final_route", "sources"]
    df = pd.DataFrame(scored)[cols].rename(columns=lambda x: x.replace("_match", "").replace("injection_flagged", "injection").replace("_", " "))
    match_cols = ["label", "urgency", "safety", "route", "needs person"]
    st.dataframe(df.style.map(lambda v: "background:#fde8e8;color:#9b1c1c;font-weight:600"
                              if v == "MISS" else ("color:#1e6b34" if v == "match" else ""),
                              subset=match_cols),
                 hide_index=True, width="stretch")
