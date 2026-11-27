"""Shared look for every tab: badges, cards, and the staff queue. One design language across features."""
import html

import streamlit as st

CSS = """
<style>
.badge {display:inline-block; padding:2px 10px; border-radius:999px; font-size:0.82rem;
        font-weight:600; margin:0 6px 4px 0; border:1px solid transparent; white-space:nowrap;}
.b-green {background:#e6f4ea; color:#1e6b34; border-color:#b7dfc3;}
.b-red {background:#fde8e8; color:#9b1c1c; border-color:#f5b5b5;}
.b-amber {background:#fff4e0; color:#8a5300; border-color:#f3d39b;}
.b-blue {background:#e8f0fe; color:#1a4fa0; border-color:#bcd0f7;}
.b-grey {background:#f1f3f4; color:#3c4043; border-color:#dadce0;}
.b-purple {background:#f3e8fd; color:#5b2a86; border-color:#d7bdf2;}
.card {border:1px solid #e0e0e0; border-radius:12px; padding:14px 16px; margin-bottom:12px;
       background:rgba(250,250,250,0.6);}
.card h4 {margin:0 0 6px 0; font-size:1.0rem;}
.kv {display:grid; grid-template-columns: 170px 1fr; gap:4px 12px; font-size:0.92rem;}
.kv .k {color:#5f6368;}
.step {border-left:3px solid #bcd0f7; padding:4px 0 8px 14px; margin-left:6px;}
.step.fail {border-left-color:#f5b5b5;}
.step.pass {border-left-color:#b7dfc3;}
.muted {color:#5f6368; font-size:0.88rem;}
</style>
"""

COLORS = {
    # sources
    "live": "b-green", "replayed": "b-blue", "canned": "b-amber", "code": "b-purple",
    # verdicts
    "pass": "b-green", "fail": "b-red",
    # urgency
    "high": "b-red", "medium": "b-amber", "low": "b-grey",
}

SOURCE_TEXT = {
    "live": "Live model call",
    "replayed": "Replayed recorded run",
    "canned": "Canned answer (no recording)",
    "code": "Decided by code (no model call)",
}


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def badge(text, color=None):
    cls = color or COLORS.get(str(text).lower(), "b-grey")
    return f'<span class="badge {cls}">{html.escape(str(text))}</span>'


def source_badge(source):
    return badge(SOURCE_TEXT.get(source, source), COLORS.get(source, "b-grey"))


def md(s):
    st.markdown(s, unsafe_allow_html=True)


def card(title, rows, badges_html=""):
    """rows: list of (label, value) pairs; values are escaped."""
    body = "".join(f'<div class="k">{html.escape(k)}</div><div>{html.escape(str(v))}</div>'
                   for k, v in rows)
    md(f'<div class="card"><h4>{html.escape(title)}</h4>{badges_html}<div class="kv">{body}</div></div>')


def esc(s):
    return html.escape(str(s))


# ---------- staff queue (mock, session only: no real messages are sent) ----------

def queue():
    return st.session_state.setdefault("staff_queue", [])


def add_to_queue(item):
    queue().append(item)


def inbox(destination):
    """Messages that one AI component routed to another (an observable integration)."""
    return [x for x in st.session_state.get("routed", []) if x["route"] == destination]


def route_to_inbox(item):
    st.session_state.setdefault("routed", []).append(item)
