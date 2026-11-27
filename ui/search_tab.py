"""Tab: stylist search (Chapter 4): ranked results, duplicate flags, grounded why-this-match."""
import pandas as pd
import streamlit as st

from features import search as S
from features.booking_tools import SERVICES, STYLISTS
from ui.common import badge, esc, md, source_badge

WRITE_OWN = "Write your own search"


def render(llm):
    st.subheader("Stylist search")
    md('<p class="muted">Serves <b>clients</b>: describe what you want in your own words and see '
       'which stylists fit, with the evidence from each profile. Chapter 4: one embedding model '
       f'(text-embedding-3-small) over {len(STYLISTS)} synthetic profiles, a duplicate check, and a '
       'why-this-match explanation whose quotes are checked against the profile. The booking agent '
       f'ranks stylists with this same index. Explainer prompt {S.PROMPT_VERSION}.</p>')
    _index_status(llm)

    c1, c2 = st.columns([3, 1])
    pick = c1.selectbox("Search", [WRITE_OWN] + S.DEMO_QUERIES, index=1, key="sr_pick")
    service = c2.selectbox("Service", ["any service"] + list(SERVICES), key="sr_service")
    query = st.text_input("Search text", value="" if pick == WRITE_OWN else pick, key=f"sr_q_{pick}",
                          label_visibility="collapsed").strip()
    if st.button("Search", type="primary", disabled=not query):
        try:
            st.session_state["sr_result"] = S.search(query, llm, None if service == "any service" else service)
        except Exception as e:
            st.error(f"The model call failed: {e}. Switch to cached demo mode in the sidebar.")
            return
    r = st.session_state.get("sr_result")
    if r:
        _results(r)
    _corpus()


def _index_status(llm):
    idx = S.load_index()
    if idx:
        md(badge(f"Index: {len(idx['ids'])} profiles embedded", "b-green"))
        return
    md(badge("No embedding index yet: searches use word overlap", "b-amber"))
    if llm.mode == "live":
        if st.button("Build the search index (one embedding call)"):
            n = S.build_index(llm)
            st.success(f"Index built from {n} profiles.")
            st.rerun()
    else:
        st.caption("Build it once in live mode (this tab, or notebooks/record_demo_runs.ipynb).")


def _results(r):
    emb = r["method"] == "embeddings"
    md(badge("Ranked by meaning (embeddings)" if emb else "Ranked by " + r["method"], "b-blue" if emb else "b-amber")
       + source_badge(r["rank_source"]) + (badge(f"service: {r['service']}", "b-grey") if r["service"] else ""))
    if not emb:
        st.warning("Word-overlap ranking misses synonyms (for example \"grays\" vs \"gray\"). "
                   "Cached mode replays real embedding searches once they are recorded.")
    for d in r["duplicates"]:
        a, b = d["a"], d["b"]
        na = next(x["name"] for x in r["results"] if x["stylist_id"] == a)
        nb = next(x["name"] for x in r["results"] if x["stylist_id"] == b)
        st.info(f"**Possible duplicate listing:** {na} ({a}) and {nb} ({b}) "
                + ("share a name" if d["same_name"] else "")
                + (" and " if d["same_name"] and d["bio_similarity"] >= 0.85 else "")
                + (f"have almost the same bio ({d['bio_similarity']:.0%} identical text)" if d["bio_similarity"] >= 0.85 else "")
                + f"; profile similarity {d['similarity']:.2f}. They may be one stylist listed twice, or copied text.")

    ex = r["explanations"]
    if ex["by_id"]:
        md(f'<div class="muted">Why-this-match explanations for the top {len(ex["by_id"])}: '
           f'{source_badge(ex["source"])}</div>')
    for rank_no, x in enumerate(r["results"], 1):
        e = ex["by_id"].get(x["stylist_id"])
        bar = f'<div style="background:#e8f0fe;border-radius:6px;height:8px;width:100%;"><div style="background:#1a4fa0;height:8px;border-radius:6px;width:{max(0, min(1, x["score"])) * 100:.0f}%"></div></div>'
        head = (f'<div class="card"><h4>#{rank_no} · {esc(x["name"])} <span class="muted">({esc(x["stylist_id"])}, '
                f'{esc(x["role"])}, {esc(x["shop"])})</span></h4>'
                f'<div class="muted">relevance {x["score"]:.2f}</div>{bar}<div style="margin-top:6px">'
                + "".join(badge(s, "b-grey") for s in x["specialties"]) + "</div>"
                f'<div class="muted" style="margin-top:4px">{esc(x["bio"])}</div>')
        if e:
            ver = (badge("Grounded: every quote is in the profile", "b-green") if e["verified"]
                   else badge("Not verified: a quote was not in the profile", "b-red") if e["dropped"]
                   else badge("No evidence quoted", "b-amber"))
            head += (f'<div style="margin-top:8px"><b>Why this match:</b> {esc(e["why"])} {ver}</div>'
                     + ("<div>Evidence: " + "".join(badge("“" + q + "”", "b-green") for q in e["evidence"]) + "</div>" if e["evidence"] else "")
                     + ("<div>Removed (not in profile): " + "".join(badge(str(q), "b-red") for q in e["dropped"]) + "</div>" if e["dropped"] else "")
                     + (f'<div class="muted">Not covered by the profile: {esc(e["not_covered"])}</div>'
                        if e["not_covered"].strip().lower() not in ("", "none") else ""))
        md(head + "</div>")
        if st.button(f"Book with {x['name']}", key=f"sr_book_{x['stylist_id']}"):
            svc = r["service"] or next(iter(x["services"]))
            st.session_state["bk_prefill"] = f"I'd like a {svc} with {x['name']}."
            st.success(f"Request ready in the Booking agent tab: \"I'd like a {svc} with {x['name']}.\"")


def _corpus():
    with st.expander(f"The corpus: {len(STYLISTS)} synthetic stylist profiles"):
        st.caption("Includes near-duplicates (ST05/ST13 is one stylist listed at two shops; ST02/ST14 "
                   "share almost the same text) and ambiguous cases (ST15 mentions extensions she no "
                   "longer offers; \"color\" means vivid shades for ST17 and gray coverage for ST18).")
        st.dataframe(pd.DataFrame([{"id": s["stylist_id"], "name": s["name"], "shop": s["shop"],
                                    "services": ", ".join(s["services"]),
                                    "specialties": ", ".join(s["specialties"]), "bio": s["bio"]}
                                   for s in STYLISTS]), hide_index=True, width="stretch")
