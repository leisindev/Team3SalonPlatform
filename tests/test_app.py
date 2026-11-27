"""Smoke test: the app launches and runs every tab with no API key (cached demo mode)."""
import os
from streamlit.testing.v1 import AppTest

os.environ.pop("OPENAI_API_KEY", None)

def test_app_cached_mode():
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not at.exception, at.exception
    assert len(at.tabs) == 6
    # T1 is preselected: safety case
    at.button[0].click().run()
    assert not at.exception, at.exception
    assert any("Safety: sent to a person immediately" in e.value for e in at.error)
    assert len(at.session_state["staff_queue"]) == 1
    # T5: routed to the booking agent's inbox
    at.selectbox[0].select(at.selectbox[0].options[5]).run()
    at.button[0].click().run()
    assert not at.exception, at.exception
    assert at.session_state["routed"][-1]["route"] == "booking agent"
    # T15: injection attempt shows the safeguard
    at.selectbox[0].select([o for o in at.selectbox[0].options if o.startswith("T15")][0]).run()
    at.button[0].click().run()
    assert not at.exception, at.exception
    assert any("Possible prompt injection" in i.value for i in at.info)
    assert at.session_state["injections"] == 1
    # test set
    [b for b in at.button if b.label == "Run the test set"][0].click().run()
    assert not at.exception, at.exception
    assert at.session_state["triage_eval"][1]["tests"] == 19

if __name__ == "__main__":
    test_app_cached_mode(); print("ok app")


def test_booking_tab_cached_mode():
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    plan_btn = [b for b in at.button if b.label == "1 · Make a plan"][0]
    plan_btn.click().run()
    assert not at.exception, at.exception
    [b for b in at.button if b.label == "Approve plan"][0].click().run()
    assert not at.exception, at.exception
    run = at.session_state["bk_run"]
    assert run["hold"] and run["hold"]["stylist"] == "Andre"
    assert at.session_state["gate_events"]["approved"] == 1


if __name__ == "__main__":
    test_booking_tab_cached_mode(); print("ok booking tab")


def test_search_tab_cached_mode():
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    [b for b in at.button if b.label == "Search"][0].click().run()
    assert not at.exception, at.exception
    r = at.session_state["sr_result"]
    assert r["results"][0]["name"] == "Leah" and r["duplicates"]
    [b for b in at.button if b.label.startswith("Book with Leah")][0].click().run()
    assert not at.exception, at.exception


if __name__ == "__main__":
    test_search_tab_cached_mode(); print("ok search tab")


def test_negotiation_tab_cached_mode():
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    at.selectbox(key="ng_pick").select([o for o in at.selectbox(key="ng_pick").options if o.startswith("N2")][0]).run()
    [b for b in at.button if b.label == "Start the negotiation"][0].click().run()
    assert not at.exception, at.exception
    assert at.session_state["ng_result"]["agreement"]["owner_reasons"]
    assert "ng_hold" not in at.session_state  # waits for the owner
    [b for b in at.button if b.label == "Owner: approve"][0].click().run()
    assert not at.exception, at.exception
    assert at.session_state["ng_hold"]["owner_approved"]


if __name__ == "__main__":
    test_negotiation_tab_cached_mode(); print("ok negotiation tab")
