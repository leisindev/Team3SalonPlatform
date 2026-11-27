"""Tab: photo to service request (Chapter 2): privacy prep, structured request, hand-off to search."""
import streamlit as st

from features import photo as P
from features import search as S
from ui.common import badge, card, esc, md, source_badge


def render(llm):
    st.subheader("Photo to service request")
    md('<p class="muted">Serves <b>clients</b>: upload an inspiration photo and get a service request a '
       'stylist can quote and book. Chapter 2: the demo photos are synthetic (made with an image model) '
       'and gpt-4o-mini reads them into structured fields, with a fallback for hard photos. Before the '
       'photo is sent, faces are blurred and metadata removed in code. '
       f'Prompt {P.PROMPT_VERSION}.</p>')

    photos = P.load_manifest()
    choices = {p["title"]: p for p in photos if (P.PHOTO_DIR / p["file"]).exists()}
    src = st.radio("Photo", ["Demo photo", "Upload your own"], horizontal=True, key="ph_src",
                   index=0 if choices else 1)
    image = None
    if src == "Demo photo":
        if not choices:
            st.info("No demo photos yet. Make them once in live mode: `python tools/make_demo_photos.py` "
                    "(or the recording notebook). You can still upload a photo.")
        else:
            title = st.selectbox("Demo photo", list(choices), key="ph_pick")
            image = (P.PHOTO_DIR / choices[title]["file"]).read_bytes()
    else:
        up = st.file_uploader("Inspiration photo", type=["png", "jpg", "jpeg", "webp"], key="ph_up")
        if up:
            image = up.getvalue()
            if llm.mode != "live":
                st.caption("Cached mode can only replay recorded photos; a new upload gets a canned answer.")

    if image and st.button("Read this photo", type="primary"):
        try:
            st.session_state["ph_result"] = {"image": image, **P.analyze(image, llm)}
            st.session_state.pop("ph_search", None)
        except P.FaceCheckUnavailable as e:
            st.error(f"**Not sent:** {e} The photo is only sent after faces can be blurred.")
            return
        except Exception as e:
            st.error(f"The model call failed: {e}. Switch to cached demo mode in the sidebar.")
            return

    r = st.session_state.get("ph_result")
    if r:
        _show(r, llm)


def _show(r, llm):
    info = r["prep"]
    c1, c2 = st.columns(2)
    c1.image(r["image"], caption="Original (stays on the platform)", width="stretch")
    c2.image(r["sent_jpeg"], caption="Not sent: too blurry" if r.get("quality_gate") else "What the model sees",
             width="stretch")
    md((badge(f"{info['faces_blurred']} face(s) blurred before sending", "b-purple") if info["faces_blurred"]
        else badge("No face found", "b-grey"))
       + badge("Metadata removed", "b-purple")
       + badge(f"Resized to {info['sent_size'][0]}x{info['sent_size'][1]}, low detail", "b-grey")
       + (badge(f"Too blurry (sharpness {info['sharpness']}): not sent", "b-red") if r.get("quality_gate")
          else badge(f"sharpness {info['sharpness']}", "b-grey"))
       + source_badge(r["source"]))
    if r["source"] == "canned":
        st.warning("No recorded run for this photo, so the answer is canned (the expected answer for demo "
                   "photos). Read it once in live mode to record the real one.")
    req = r["request"]
    if not req:
        st.error("The model's reply could not be read: " + "; ".join(r["problems"]))
        return
    for p in r["problems"]:
        md(badge("Checked and corrected: " + p, "b-amber"))
    if not req["usable"]:
        st.warning(f"**Fallback:** {req.get('fallback_message')}")
        md(badge(f"confidence: {req['confidence']}", "b-grey") + badge(req.get("style_notes", ""), "b-grey"))
        return
    head = (badge(f"service: {req['service']}", "b-blue")
            + "".join(badge(f"{k.replace('_', ' ')}: {req[k]}", "b-grey") for k in ("hair_length", "texture", "color_work"))
            + badge(f"confidence: {req['confidence']}", {"high": "b-green", "medium": "b-amber"}.get(req["confidence"], "b-red")))
    rows = [("Style", req.get("style_notes", ""))]
    if req.get("menu"):
        m = req["menu"]
        rows += [("Service menu", f"{m['name']}: about {m['minutes']} min, price band {m['price_band']} "
                                  "(from the menu, not the model)")]
    rows += [("Search phrase", req.get("search_query") or "-")]
    card("Service request", rows, head)

    if req.get("search_query"):
        if st.button("Find stylists for this look"):
            st.session_state["ph_search"] = S.search(req["search_query"], llm,
                                                    req["service"] if req["service"] != "unclear" else None, k=3)
        res = st.session_state.get("ph_search")
        if res:
            md(badge("Integration: photo request → stylist search", "b-purple")
               + badge("ranked by " + res["method"], "b-grey") + source_badge(res["rank_source"]))
            for x in res["results"]:
                e = res["explanations"]["by_id"].get(x["stylist_id"], {})
                ver = badge("grounded", "b-green") if e.get("verified") else badge("not verified", "b-amber")
                md(f'<div class="card"><b>{esc(x["name"])}</b> <span class="muted">{esc(x["shop"])} · '
                   f'relevance {x["score"]:.2f}</span> {ver}<div class="muted">{esc(e.get("why", ""))}</div></div>')
                if st.button(f"Book {req['service']} with {x['name']}", key=f"ph_book_{x['stylist_id']}"):
                    st.session_state["bk_prefill"] = f"I'd like a {req['service']} with {x['name']}. Look: {req.get('style_notes', '')}."
                    st.success("Request ready in the Booking agent tab.")
