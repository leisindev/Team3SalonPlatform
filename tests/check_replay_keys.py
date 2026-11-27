"""Which test messages can cached demo mode replay for the CURRENT prompt version?

Run after a live run to confirm that the recordings cover every test message (first classifier
call and first judge call). Anything not covered shows as "canned" in the app.
Run: python tests/check_replay_keys.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from features import triage
from features.llm import call_key, load_recorded_runs

rec = load_recorded_runs()
covered = 0
rows = triage.load_test_set()
for row in rows:
    m = row["message"]
    k = call_key(triage.classifier_messages(m), 0, True)
    ok_c = k in rec
    ok_j = ok_c and call_key(triage.judge_messages(m, json.loads(rec[k]["response"])), 0, True) in rec
    covered += ok_c and ok_j
    print(f"{'ok  ' if ok_c and ok_j else 'MISS'} {row['id']:<4} {m[:60]}")
print(f"\nPrompt {triage.PROMPT_VERSION}: {covered} of {len(rows)} test messages replay in cached mode.")
if covered < len(rows):
    print("Run the notebook in live mode to record the rest.")
