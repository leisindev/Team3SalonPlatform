# Team 3 Salon Platform

MIS 552 Platform Project, Team 3 (Kat Varnes, Martin Leisin, Varsha Shetty).

An AI-assisted booking platform that connects salon and barbershop clients with stylists, barbers, and shop owners. Five AI features cover Chapters 2 to 6, and a governance layer from Chapter 7 runs through all of them. All data is synthetic: no real clients, shops, stylists, prices, or photos of real people.

> **Status (Nov 27):** all five features work end to end in the Streamlit app (6 tabs), and all were recorded live on Nov 27 (41 of 41 demo items replayed with no key). Fixes from that run (booking prompt v3, client agent v2) need one short re-recording of the booking and negotiation steps: `notebooks/record_demo_runs.ipynb`. Results and every prompt version are in `prompts.md`.

---

## The app

| Tab | Feature (chapter) | Serves | What to look at |
| --- | --- | --- | --- |
| Message triage | Classifier + LLM judge (Ch 3) | Stylists, owners | Label, urgency, and route as badges; the judge's 7 checks (code decides 2); safety banner; injection and redaction notices; test-set scores |
| Photo request | Image understanding, synthetic images (Ch 2) | Clients | Original vs "what the model sees" (face blurred); structured request; fallback for hard photos; hand-off to search |
| Stylist search | Embeddings + grounded explanations (Ch 4) | Clients | Relevance bars, duplicate-listing flags, why-this-match with quotes checked against the profile |
| Booking agent | One agent: plan, approval, ReAct (Ch 5) | Clients | Plan card, Approve/Reject, step-by-step trace with tools and arguments, hold card; inbox from triage |
| Negotiation | Two agents, two sides (Ch 6) | Stylists, clients, owners | Shared board, monitoring view, owner approval gate, hold through the booking tool |
| Governance | Chapter 7 layer | Everyone | Safeguards and where they fire, review boundary, staff queue, monitoring and rollback, session cost, risk register |

**Integration (one product):** triage routes booking messages to the booking agent's inbox; the search index ranks the booking agent's `search_stylists` results; a photo request feeds the stylist search; a negotiated deal is held through the booking agent's `hold_slot` tool. One model gateway (`features/llm.py`) serves every feature, with one embedding model and one recording/replay store.

**Agents with their own system prompts:** triage classifier, triage judge, booking agent, client agent, stylist agent (plus the search explainer and the photo reader).

---

## Setup (one time)

1. Python 3.10 or newer. From this folder: `pip install -r requirements.txt`
2. **API key (live mode only):** set an environment variable named `OPENAI_API_KEY`. **Never put the key in code, a notebook cell, a file, or the repository.**
   - Windows PowerShell: `$env:OPENAI_API_KEY = "sk-..."`
   - macOS / Linux: `export OPENAI_API_KEY="sk-..."`

## Run the app

```
streamlit run app.py
```

| Mode | How | What happens |
| --- | --- | --- |
| **Cached demo** | No key (or the sidebar switch on) | Replays recorded live runs; every step shows a blue **Replayed** badge |
| **Live** | `OPENAI_API_KEY` set, switch off | Calls `gpt-4o-mini` (and `text-embedding-3-small`); every call is recorded to `recorded_runs/` |
| **Canned (fallback)** | Cached mode, nothing recorded for that exact item | A stand-in answer with an amber **Canned** badge and a warning; canned scores are not evidence |

## Record the demo runs (once, before submitting)

Open `notebooks/record_demo_runs.ipynb`, Run All, and paste the key at the prompt. It makes the synthetic photos and the search index if missing, runs every feature's demo items live, and then checks that everything replays with no key. Cost: well under $1. Then share `recorded_runs/`, `data/photos/`, `data/stylist_index.json`, and `results/`.

The other notebooks run one feature each: `salon_message_triage.ipynb` (the triage test set), `booking_agent.ipynb` (booking demo requests).

## Tests (no key, no cost)

```
python tests/test_triage.py        # triage rules, injection handling, PII redaction
python tests/test_booking.py       # agent loop, approval gate, hold guardrails, step cap
python tests/test_search.py        # ranking fallback, duplicates, grounding check, booking integration
python tests/test_negotiation.py   # proposal checks, owner gate, client-needs check, message cap
python tests/test_photo.py         # face check fails closed, metadata removed, field checks
python tests/test_app.py           # the app runs every tab with no key
python tests/check_replay_keys.py  # which triage test messages replay in cached mode
```

Each test file also checks that its prompts in `prompts.md` match the code exactly.

---

## Repository

| Path | What it is |
| --- | --- |
| `app.py` | Streamlit app: sidebar (mode, staff queue, session cost) and the 6 tabs |
| `features/llm.py` | The one model gateway: chat, embeddings, recording and replay, token and cost tracking |
| `features/triage.py`, `triage_prompts.py` | Message triage (classifier, judge, guarded flow, scoring) |
| `features/photo.py`, `photo_prompts.py` | Photo to service request, with the privacy step |
| `features/search.py`, `search_prompts.py` | Stylist search: index, fallback, duplicates, grounded explanations |
| `features/booking_agent.py`, `booking_tools.py`, `booking_prompts.py` | Booking agent and its 3 mock tools |
| `features/negotiation.py`, `negotiation_prompts.py` | Client and stylist agents, shared board, owner gate |
| `features/privacy.py` | PII redaction used by every feature that sends client text |
| `features/costs.py` | Cost of one typical session (measured from recordings where possible) |
| `ui/` | One module per tab, plus shared badges and cards (`common.py`) |
| `data/` | Synthetic data: triage examples and 19 test messages; 11 services with invented prices; 32 stylists at 4 shops; a calendar for Nov 2 to 14, 2026; demo photos (after the recording run); the search index |
| `recorded_runs/` | Recorded model responses for cached mode (every `*.json` here is loaded) |
| `results/` | Test results and run summaries |
| `notebooks/` | Recording and feature notebooks; `archive/` holds the Nov 2 notebooks |
| `tools/` | Data and photo generators, and the record/replay script |
| `tests/` | Tests (see above) |
| `prompts.md` | Every system prompt, with revision logs and live results |
| `runtime/` | Created by the app: `holds.json`, the mock calendar's hold log (not in the repository) |

## Safety rails

Every state-changing tool is a mock over local files (a hold is a line in `runtime/holds.json`). No real payments, messages, or scraping. Every loop has a hard cap: triage retries once, the booking agent stops after 8 steps, a negotiation after 6 messages.

## Code sources and AI use

- Triage code is adapted from the course lab `03_prompt_engineering.ipynb` (Week 3), Steps 2 and 6, and its setup and `chat()` cells; the booking agent and negotiation follow the custom-loop style of the Week 5 and 6 labs.
- Claude (Anthropic) was used throughout: it drafted prompts, examples, and synthetic data, restructured the code into `features/`, built the Streamlit app and the search, negotiation, photo, privacy, and cost features, and wrote the tests. The team ran every live test, reviewed the results, and chose the changes logged in `prompts.md`. Full disclosure is in the report.
