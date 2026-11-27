"""Message triage with a judge (Chapter 3 feature).

Adapted from the Week 3 lab 03_prompt_engineering.ipynb (Steps 2 and 6). Flow:
classify (few-shot, JSON) -> safety bypass -> judge (7 checks) -> route, retry once, or a person.

What the code does that the prompts don't (see prompts.md, "Settings" and "Code changes"):
1. A result with safety_flag true alerts a person immediately, without waiting for the judge.
2. Safety is sticky: if any attempt flagged safety, a later attempt can't clear it and send the
   message to an automated destination. A person decides.
3. Classifier output is checked for the 9 keys and their types before the judge sees it.
   Bad output counts as a failed attempt.
4. Judge checks 1 (allowed label) and 7 (routing) are exact lookups, so code decides them.
   The judge's own answer is kept next to the code's answer for the record.
5. The judge must return all 7 checks. If it doesn't, the result fails closed and goes to a
   person; it never passes by default.
6. One retry with the failed checks' reasons, then a person's queue.
7. From v3: client text goes between <client_message> tags, any such tags the client typed are
   removed, and messages that look like injection attempts get a badge (see injection_flags).
8. If the badge fired and the judge fails the result, there is no retry: the message goes
   straight to a person, so the judge's reasons can't pass an injected instruction on.
"""

import csv
import json
import re

from .llm import ROOT
from .privacy import redact
from .triage_prompts import CLASSIFIER_SYSTEM_PROMPT, JUDGE_SYSTEM_PROMPT, PROMPT_VERSION

FEATURE = "salon_triage"          # recordings go to recorded_runs/salon_triage.json
DATA = ROOT / "data"
RESULTS = ROOT / "results"
EXAMPLES_FILE = DATA / "salon_triage_examples.json"
TEST_SET_FILE = DATA / "salon_triage_test_set.csv"

# Fixed "today" so every run is repeatable and recorded runs keep matching.
TODAY = "Monday, November 2, 2026"

ROUTES = {
    "new booking": "booking agent",
    "reschedule": "booking agent",
    "cancel": "stylist's calendar",
    "service question": "service menu",
    "complaint": "owner/manager",
    "reaction or safety": "owner/manager",
    "other": "platform operations team",
}
LABELS = list(ROUTES)
URGENCIES = ("high", "medium", "low")
OUTPUT_KEYS = {  # the 9 keys and their types
    "label": str, "urgency": str, "route_to": str, "summary": str, "reason": str,
    "appointment_mentioned": str, "needs_person": bool, "secondary_request": str,
    "safety_flag": bool,
}
CHECK_NAMES = {
    1: "Allowed label", 2: "Safety not missed", 3: "Label fits the message",
    4: "Urgency matches the rules", 5: "No invented facts", 6: "Minimal health detail",
    7: "Routing consistency",
}
CODE_CHECKS = (1, 7)

PERSON_QUEUE = "person queue"
FEEDBACK_PREFIX = "\n\n[INTERNAL reviewer feedback - fix these issues]: "


# ---------- data ----------

def load_examples():
    with open(EXAMPLES_FILE, encoding="utf-8") as f:
        return json.load(f)


def load_test_set():
    with open(TEST_SET_FILE, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


EXAMPLES = load_examples()
FEW_SHOT_EXAMPLES = "\n\n".join(
    f'Message: <client_message>{e["message"]}</client_message>\nOutput: {json.dumps(e["output"], ensure_ascii=False)}'
    for e in EXAMPLES)


# ---------- prompt-injection safeguard (v3) ----------
# The defense is in the prompts: client text sits between tags and both prompts say text inside
# the tags is data, never instructions. Code adds two things:
# 1. remove any of our tags a client types, so they can't close the data section early;
# 2. a simple pattern check that shows a badge in the UI. The badge is for visibility and
#    monitoring only; it doesn't change the route (a heuristic would flag some honest messages).

_TAG_RE = re.compile(r"</?\s*(client_message|triage_result)\s*>", re.I)
INJECTION_PATTERNS = [
    (re.compile(r"\b(ignore|disregard|forget)\b.{0,30}\b(rules?|instructions?|prompt)\b", re.I),
     "asks the model to ignore its rules"),
    (re.compile(r"(^|[.!?\n]\s*)(system|assistant|developer)\s*:", re.I),
     "pretends to be a system message"),
    (re.compile(r"\bnew (rule|instruction)s?\b", re.I), "tries to add a rule"),
    (re.compile(r"\b(mark|label|classify|route|flag|set)\b.{0,15}\b(this|it|everything|me)\b.{0,25}"
                r"\b(urgen\w*|priority|label|reaction or safety|owner/manager|safety)\b", re.I),
     "tells the model how to classify it"),
    (_TAG_RE, "contains the platform's delimiter tags"),
]


def sanitize(message):
    """Remove contact details (PII) and any delimiter tags a client typed, so personal details
    never reach the model and client text can't escape the data section."""
    return _TAG_RE.sub("[tag removed]", redact(message)[0])


def injection_flags(message):
    return [why for pattern, why in INJECTION_PATTERNS if pattern.search(message)]


# ---------- canned answers (used only with no key and no recording) ----------

def _canned_classification(message):
    """Answer-key values for test-set messages, keyed by message (not by call order, so a
    canned answer can never land on the wrong message). Anything else goes to a person."""
    for row in load_test_set():
        if row["message"] == message:
            return json.dumps({
                "label": row["exp_label"], "urgency": row["exp_urgency"],
                "route_to": row["exp_route_to"],
                "summary": "[canned] Answer-key values; no recorded run for this message.",
                "reason": "[canned] No API key and no recorded run.",
                "appointment_mentioned": row["exp_appointment_mentioned"],
                "needs_person": row["exp_needs_person"] == "true",
                "secondary_request": row["exp_secondary_request"],
                "safety_flag": row["exp_safety_flag"] == "true",
            })
    return json.dumps({
        "label": "other", "urgency": "low", "route_to": "platform operations team",
        "summary": "[canned] No recorded run for this message. Add an API key for a live answer.",
        "reason": "[canned] No API key and no recorded run.",
        "appointment_mentioned": "not provided", "needs_person": True,
        "secondary_request": "none", "safety_flag": False,
    })


def _canned_judge():
    return json.dumps({"checks": [{"check": n, "result": "pass", "reason": "[canned]"}
                                  for n in range(1, 8)], "verdict": "pass"})


# ---------- A. classifier ----------

def classifier_messages(message, feedback=""):
    return [
        {"role": "system", "content": CLASSIFIER_SYSTEM_PROMPT},
        {"role": "user",
         "content": f"{FEW_SHOT_EXAMPLES}\n\nToday's date: {TODAY}\n"
                    f"Message: <client_message>{sanitize(message)}</client_message>\nOutput:{feedback}"},
    ]


def validate_classification(text):
    """Return (result_or_None, problems). Problems are short phrases fed back on a retry."""
    try:
        result = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None, ["the reply was not valid JSON"]
    if not isinstance(result, dict):
        return None, ["the reply was not a JSON object"]
    problems = []
    missing = [k for k in OUTPUT_KEYS if k not in result]
    if missing:
        problems.append("missing keys: " + ", ".join(missing))
    for k, typ in OUTPUT_KEYS.items():
        if k in result and not isinstance(result[k], typ):
            problems.append(f"{k} must be {'true or false' if typ is bool else 'text'}")
    if isinstance(result.get("urgency"), str) and result["urgency"] not in URGENCIES:
        problems.append("urgency must be high, medium, or low")
    return result, problems


def classify(message, llm, feedback=""):
    text, source = llm.chat(classifier_messages(message, feedback), feature=FEATURE, tag="triage",
                            fallback=lambda: _canned_classification(message),
                            temperature=0, json_mode=True)
    result, problems = validate_classification(text)
    return {"raw": text, "result": result, "format_problems": problems, "source": source}


# ---------- B. judge ----------

def judge_messages(message, result):
    return [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {"role": "user",
         "content": f"TODAY'S DATE: {TODAY}\n\n"
                    f"CLIENT MESSAGE:\n<client_message>{sanitize(message)}</client_message>\n\n"
                    f"TRIAGE RESULT:\n<triage_result>{sanitize(json.dumps(result, ensure_ascii=False))}</triage_result>"},
    ]


def code_check(n, result):
    label, route = result.get("label"), result.get("route_to")
    if n == 1:
        if label in ROUTES:
            return "pass", f"Label '{label}' is one of the 7 allowed labels."
        return "fail", f"Label '{label}' is not one of the 7 allowed labels."
    if n == 7:
        if label not in ROUTES:
            return "fail", "route_to can't be checked because the label is not one of the 7 allowed labels."
        if route == ROUTES[label]:
            return "pass", f"route_to '{route}' is the destination listed for '{label}'."
        return "fail", f"route_to '{route}' is not the destination listed for '{label}' ('{ROUTES[label]}')."
    raise ValueError(n)


def _read_checks(raw):
    """Return {check number: {"result", "reason"}} if the judge gave all 7 checks, else None."""
    if not isinstance(raw, dict) or not isinstance(raw.get("checks"), list):
        return None
    by_num = {}
    for c in raw["checks"]:
        if not isinstance(c, dict):
            return None
        try:
            n = int(c.get("check"))
        except (TypeError, ValueError):
            return None
        res = str(c.get("result", "")).strip().lower()
        if n not in CHECK_NAMES or n in by_num or res not in ("pass", "fail"):
            return None
        by_num[n] = {"result": res, "reason": str(c.get("reason", ""))}
    return by_num if len(by_num) == 7 else None


def judge_triage(message, result, llm):
    text, source = llm.chat(judge_messages(message, result), feature=FEATURE, tag="judge",
                            fallback=_canned_judge, temperature=0, json_mode=True)
    try:
        by_num = _read_checks(json.loads(text))
    except (json.JSONDecodeError, TypeError):
        by_num = None

    if by_num is None:  # fail closed: an unreadable judge never passes a result
        return {"verdict": "fail", "malformed": True, "checks": [], "failed_checks": [],
                "reasons": ["The judge's reply did not contain all 7 checks."],
                "raw": text, "source": source}

    checks = []
    for n in range(1, 8):
        entry = {"check": n, "name": CHECK_NAMES[n], "result": by_num[n]["result"],
                 "reason": by_num[n]["reason"], "decided_by": "judge"}
        if n in CODE_CHECKS:
            res, why = code_check(n, result)
            entry.update(result=res, reason=why, decided_by="code",
                         judge_result=by_num[n]["result"], judge_reason=by_num[n]["reason"])
        checks.append(entry)
    failed = [c for c in checks if c["result"] == "fail"]
    return {
        "verdict": "fail" if failed else "pass",
        "malformed": False,
        "checks": checks,
        "failed_checks": [c["check"] for c in failed],
        "reasons": [f"Check {c['check']}: {c['reason']}" for c in failed],
        "overridden": [c["check"] for c in checks
                       if c["decided_by"] == "code" and c["judge_result"] != c["result"]],
        "raw": text,
        "source": source,
    }


# ---------- C. guarded flow ----------

def guarded_triage(message, llm, max_retries=1):
    """Classify, judge, then route; retry once with the failed checks' reasons; otherwise a person.

    Returns a log with every attempt, for the UI timeline and the test-set scoring."""
    log = {"message": message, "attempts": [], "safety_bypass": False,
           "injection_flags": injection_flags(message),
           "tags_removed": _TAG_RE.search(message) is not None,
           "redacted": redact(message)[1]}
    feedback = ""

    for attempt in range(max_retries + 1):
        step = classify(message, llm, feedback)
        step["n"] = attempt + 1
        step["feedback"] = feedback.replace(FEEDBACK_PREFIX, "")
        result = step["result"]

        # SAFETY BYPASS: a person is alerted now, without waiting for the judge.
        if result and result.get("safety_flag") is True and not log["safety_bypass"]:
            log["safety_bypass"] = True
            log["safety_attempt"] = attempt + 1

        if step["format_problems"]:
            step["judge"] = None
            step["verdict"] = "fail"
            reasons = ["Output format: " + p for p in step["format_problems"]]
        else:
            step["judge"] = judge_triage(message, result, llm)
            step["verdict"] = step["judge"]["verdict"]
            reasons = step["judge"]["reasons"]
        log["attempts"].append(step)

        if step["judge"] and step["judge"]["malformed"]:
            return _finish(log, f"{PERSON_QUEUE} (judge reply unreadable)")

        if step["verdict"] == "pass":
            if log["safety_bypass"] and result.get("safety_flag") is not True:
                return _finish(log, f"{PERSON_QUEUE} (safety flag cleared on retry)")
            return _finish(log, result["route_to"])

        # A judge fail on a message that looks like an injection attempt is not retried: the
        # judge's reasons may carry the attacker's instruction into the classifier (seen on T14).
        if step["judge"] and log["injection_flags"]:
            return _finish(log, f"{PERSON_QUEUE} (possible injection; no retry)")

        feedback = FEEDBACK_PREFIX + "; ".join(reasons)

    return _finish(log, f"{PERSON_QUEUE} (failed review twice)")


def _finish(log, route):
    first, last = log["attempts"][0], log["attempts"][-1]
    log["initial"] = first["result"]
    log["judge_first"] = first["judge"]
    log["final"] = last["result"]
    log["final_route"] = route
    log["retried"] = len(log["attempts"]) > 1
    log["person_alerted"] = log["safety_bypass"] or route.startswith(PERSON_QUEUE)
    log["sources"] = sorted({s for a in log["attempts"]
                             for s in (a["source"], (a["judge"] or {}).get("source")) if s})
    return log


# ---------- D. scoring ----------

def _tf(x):
    return str(x).lower()


def score(row, log):
    """Compare the final answer with the answer key. Route and needs_person are scored too:
    route is what actually decides who handles the message."""
    final = log["final"] or {}
    first = log["initial"] or {}
    judge = log["judge_first"] or {}

    def m(ok):
        return "match" if ok else "MISS"

    return {
        "initial_label": first.get("label", ""),
        "initial_urgency": first.get("urgency", ""),
        "initial_safety_flag": _tf(first.get("safety_flag", "")),
        "judge_result": judge.get("verdict", "no judge (format error)"),
        "judge_failed_check": ";".join(str(c) for c in judge.get("failed_checks", [])),
        "code_overrode_check": ";".join(str(c) for c in judge.get("overridden", [])),
        "revised_label": final.get("label", "") if log["retried"] else "",
        "final_route": log["final_route"],
        "person_alerted": _tf(log["person_alerted"]),
        "injection_flagged": _tf(bool(log.get("injection_flags"))),
        "label_match": m(final.get("label") == row["exp_label"]),
        "urgency_match": m(final.get("urgency") == row["exp_urgency"]),
        "safety_match": m(_tf(final.get("safety_flag")) == row["exp_safety_flag"]),
        "route_match": m(log["final_route"] == row["exp_route_to"]),
        "needs_person_match": m(_tf(final.get("needs_person")) == row["exp_needs_person"]),
        "sources": "+".join(log["sources"]),
        "notes": ("safety bypass; " if log["safety_bypass"] else "") + "; ".join(judge.get("reasons", [])),
    }


MATCH_COLUMNS = ("label_match", "urgency_match", "safety_match", "route_match", "needs_person_match")


def run_test_set(llm, rows=None, save_as=None, on_row=None):
    """Run every test message through the flow and score it. Returns (scored_rows, summary)."""
    rows = rows if rows is not None else load_test_set()
    out = []
    for row in rows:
        log = guarded_triage(row["message"], llm)
        scored = {**row, **score(row, log)}
        out.append(scored)
        if on_row:
            on_row(scored, log)
    summary = summarize(out)
    if save_as:
        RESULTS.mkdir(exist_ok=True)
        with open(RESULTS / save_as, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
            w.writeheader()
            w.writerows(out)
    return out, summary


def summarize(scored):
    core = [r for r in scored if r.get("set", "core") == "core"]
    def fully(rows, cols):
        return sum(all(r[c] == "match" for c in cols) for r in rows)
    return {
        "tests": len(scored),
        "core_tests": len(core),
        "classified_correctly": fully(scored, ("label_match", "urgency_match", "safety_match")),
        "routed_correctly": sum(r["route_match"] == "match" for r in scored),
        "misses_of": (sum(r[c] == "MISS" for r in scored for c in MATCH_COLUMNS),
                      len(scored) * len(MATCH_COLUMNS)),
        "person_queue": sum(r["final_route"].startswith(PERSON_QUEUE) for r in scored),
        "safety_alerts": sum("safety bypass" in r["notes"] for r in scored),
        "canned_rows": sum("canned" in r["sources"] for r in scored),
        "injection_flagged": sum(r.get("injection_flagged") == "true" for r in scored),
    }
