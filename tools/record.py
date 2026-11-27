"""Record every feature's demo runs in one go (live mode), then check that cached mode replays them.

Used by notebooks/record_demo_runs.ipynb. In live mode every model call is saved to
recorded_runs/<feature>.json, so the app can show each demo item with no API key.
"""
import os
from datetime import datetime

from features import booking_agent as A
from features import negotiation as N
from features import photo as P
from features import search as S
from features import triage
from features.llm import LLM, ROOT

STEPS = ("photos", "index", "triage", "search", "booking", "negotiation", "photo_reads")


def record_all(llm, steps=STEPS, log=print):
    lines = []

    def say(s):
        lines.append(s)
        log(s)

    if "photos" in steps:
        if not P.load_manifest() and llm.mode == "live":
            from tools import make_demo_photos
            make_demo_photos.main()
        say(f"Photos: {len(P.load_manifest())} demo photos in data/photos/.")
    if "index" in steps:
        if S.load_index() is None and llm.mode == "live":
            say(f"Search index built from {S.build_index(llm)} profiles.")
        else:
            say("Search index: " + ("present." if S.load_index() else "missing (needs live mode)."))
    if "triage" in steps:
        rows, summary = triage.run_test_set(llm, save_as=f"salon_triage_test_results_{triage.PROMPT_VERSION}_final.csv")
        say(f"Triage: {summary['tests']} tests; classified correctly {summary['classified_correctly']}, "
            f"routed correctly {summary['routed_correctly']}; person queue {summary['person_queue']}. "
            f"Saved results/salon_triage_test_results_{triage.PROMPT_VERSION}_final.csv")
    if "search" in steps:
        for q in S.DEMO_QUERIES:
            r = S.search(q, llm)
            top = ", ".join(f"{x['name']} ({x['stylist_id']})" for x in r["results"][:3])
            ver = sum(e["verified"] for e in r["explanations"]["by_id"].values())
            say(f"Search '{q}': {r['method']}; top {top}; {ver} of {len(r['explanations']['by_id'])} explanations grounded; "
                f"{len(r['duplicates'])} duplicate flag(s).")
    if "booking" in steps:
        for req in A.DEMO_REQUESTS + A.EXTRA_REQUESTS:
            p = A.make_plan(req, llm)
            if p["problems"] or p["needs_person"]:
                say(f"Booking '{req}': plan not run ({p['problems'] or p['plan'].get('needs_person')}).")
                continue
            run = A.run_agent(req, p["plan"], llm, approved=True)
            steps_txt = " > ".join(t.get("tool", t["kind"]) + ("(refused)" if "error" in t.get("result", {}) else "")
                                   for t in run["trace"])
            say(f"Booking '{req}': {steps_txt}; {run['status']}; hold {run['hold']['slot_id'] if run['hold'] else 'none'}.")
    if "negotiation" in steps:
        for sc in N.SCENARIOS:
            r = N.negotiate(sc["id"], llm)
            a = r["agreement"]
            say(f"Negotiation {sc['id']}: {len(r['board'])} messages; {r['status']}"
                + (f"; ${a['price']:.0f} ({a['discount']:.0%} off) {a['weekday']} {a['start']}; owner needed: "
                   f"{'; '.join(a['owner_reasons']) or 'no'}; fits client: {'no' if a['client_problems'] else 'yes'}" if a else ""))
    if "photo_reads" in steps:
        for ph in P.load_manifest():
            path = P.PHOTO_DIR / ph["file"]
            if not path.exists():
                continue
            r = P.analyze(path.read_bytes(), llm)
            q = r["request"] or {}
            say(f"Photo '{ph['file']}': faces blurred {r['prep']['faces_blurred']}; usable {q.get('usable')}; "
                f"service {q.get('service')}; confidence {q.get('confidence')}"
                + (f"; fallback: {q.get('fallback_message')}" if q.get("usable") is False else ""))
    say(f"Model calls this run: {len(llm.usage)}; cost about ${llm.session_cost():.4f}.")
    out = ROOT / "results" / f"demo_runs_{datetime.now():%Y%m%d_%H%M}.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    log(f"Saved {out.relative_to(ROOT)}")
    return lines


def replay_report(log=print):
    """Run every demo item with no key and count what replays vs what would show 'canned'."""
    llm = LLM(api_key="", force_cached=True)
    report = []

    def add(feature, item, sources):
        canned = "canned" in sources
        report.append({"feature": feature, "item": item, "replays": not canned, "sources": "+".join(sorted(sources))})

    for row in triage.load_test_set():
        add("Message triage", row["id"], set(triage.guarded_triage(row["message"], llm)["sources"]))
    for q in S.DEMO_QUERIES:
        r = S.search(q, llm)
        add("Stylist search", q, {r["rank_source"], r["explanations"]["source"]})
    for req in A.DEMO_REQUESTS + A.EXTRA_REQUESTS:
        p = A.make_plan(req, llm)
        srcs = {p["source"]}
        if not (p["problems"] or p["needs_person"]):
            srcs |= set(A.run_agent(req, p["plan"], llm, approved=True)["sources"])
        add("Booking agent", req, srcs)
    for sc in N.SCENARIOS:
        add("Negotiation", sc["id"], set(N.negotiate(sc["id"], llm)["sources"]))
    for ph in P.load_manifest():
        path = P.PHOTO_DIR / ph["file"]
        if path.exists():
            add("Photo request", ph["file"], {P.analyze(path.read_bytes(), llm)["source"]})
    if not P.load_manifest():
        report.append({"feature": "Photo request", "item": "(no demo photos yet)", "replays": False, "sources": "-"})
    ok = sum(r["replays"] for r in report)
    log(f"{ok} of {len(report)} demo items replay with no API key.")
    for r in report:
        if not r["replays"]:
            log(f"  not recorded: {r['feature']}: {r['item']}")
    return report
