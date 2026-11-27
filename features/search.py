"""Stylist search (Chapter 4): semantic search over stylist profiles with grounded explanations.

- One embedding backbone: text-embedding-3-small through the shared gateway. The corpus index is
  built once in live mode (build_index) and saved to data/stylist_index.json; queries are embedded
  at search time and recorded, so cached demo mode replays them.
- Fallback: if there is no index (or it is out of date), or a query has no recording and there
  is no key, search falls back to a word-overlap (TF-IDF) ranking. The UI says which one ran.
- Duplicate check: results whose profiles are nearly identical are flagged (a stylist listed at
  two shops, or copied text), so the client isn't shown the same person twice without warning.
- Why this match: one model call explains the top results with evidence phrases. Code checks
  every phrase against the profile text; a phrase that isn't in the profile is dropped and the
  result is marked "not verified". This is the grounding guardrail.
- The booking agent's search_stylists tool ranks with this same index (integration).
"""

import hashlib
import json
import math
import re
from collections import Counter

from .booking_tools import BY_ID, STYLISTS, SERVICES, normalize_service
from .llm import ROOT
from .privacy import redact
from .search_prompts import EXPLAIN_SYSTEM_PROMPT, PROMPT_VERSION

FEATURE = "stylist_search"
INDEX_FILE = ROOT / "data" / "stylist_index.json"
TOP_K = 5
EXPLAIN_K = 3
DUPLICATE_COSINE = 0.93
DUPLICATE_LEXICAL = 0.75
DUPLICATE_BIO = 0.85  # character-level similarity of two bios (difflib ratio)

DEMO_QUERIES = [
    "balayage for curly hair",
    "soft lived-in blonde",
    "covering my grays without high upkeep",
    "extensions for my wedding",
    "someone who speaks Spanish for my son's haircut",
    "a quiet appointment for a nervous kid",
]


def profile_text(s):
    services = ", ".join(SERVICES[k]["name"] for k in s["services"])
    return (f"{s['name']} ({s['role']}, {s['shop']}). Services: {services}. "
            f"Specialties: {', '.join(s['specialties'])}. {s['bio']}")


TEXTS = {s["stylist_id"]: profile_text(s) for s in STYLISTS}
IDS = [s["stylist_id"] for s in STYLISTS]
CORPUS_SHA = hashlib.sha256(json.dumps([TEXTS[i] for i in IDS]).encode()).hexdigest()[:12]


# ---------- embedding index ----------

def load_index():
    """The saved index, or None if missing or built from different profile texts."""
    if not INDEX_FILE.exists():
        return None
    try:
        idx = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return idx if idx.get("corpus_sha") == CORPUS_SHA and idx.get("ids") == IDS else None


def build_index(llm):
    """Live mode only: embed all profiles in one call and save the index."""
    vectors, source = llm.embed([TEXTS[i] for i in IDS], feature=FEATURE, tag="index")
    if vectors is None:
        raise RuntimeError("Building the index needs live mode (an API key).")
    INDEX_FILE.write_text(json.dumps({"model": "text-embedding-3-small", "corpus_sha": CORPUS_SHA,
                                      "ids": IDS, "vectors": vectors}), encoding="utf-8")
    return len(vectors)


def _cos(a, b):
    num = sum(x * y for x, y in zip(a, b))
    den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return num / den if den else 0.0


# ---------- lexical fallback (TF-IDF) ----------

_WORD = re.compile(r"[a-z']+")
_STOP = {"the", "and", "for", "with", "who", "can", "someone", "my", "a", "an", "of", "on", "to",
         "in", "is", "i", "me", "at", "or", "do", "does", "want", "need", "like", "hair", "please"}


def _tokens(text):
    return [w.strip("'") for w in _WORD.findall(text.lower()) if w.strip("'") not in _STOP and len(w) > 2]


_DOC_TOKENS = {i: Counter(_tokens(TEXTS[i])) for i in IDS}
_DF = Counter(w for c in _DOC_TOKENS.values() for w in c)


def _tfidf(counter):
    n = len(IDS)
    return {w: c * math.log((n + 1) / (_DF.get(w, 0) + 1)) + 0.0 for w, c in counter.items()}


def _lex_cos(a, b):
    num = sum(v * b.get(w, 0) for w, v in a.items())
    den = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return num / den if den else 0.0


_DOC_VECS = {i: _tfidf(_DOC_TOKENS[i]) for i in IDS}


# ---------- ranking ----------

def rank(query, llm, candidate_ids=None):
    """Return {"method", "source", "scores": [(stylist_id, score)], "index_used"} best first.
    Ties keep the corpus order (no hidden popularity signal)."""
    cands = [i for i in IDS if candidate_ids is None or i in candidate_ids]
    idx = load_index()
    if idx and llm is not None and hasattr(llm, "embed"):
        qv, source = llm.embed([redact(query)[0]], feature=FEATURE, tag="query")
        if qv:
            vecs = dict(zip(idx["ids"], idx["vectors"]))
            scores = [(i, _cos(qv[0], vecs[i])) for i in cands]
            scores.sort(key=lambda x: -x[1])
            return {"method": "embeddings", "source": source, "scores": scores, "index_used": True}
    q = _tfidf(Counter(_tokens(query)))
    scores = [(i, _lex_cos(q, _DOC_VECS[i])) for i in cands]
    scores = [x for x in scores if x[1] > 0] or scores  # hide no-overlap rows unless nothing overlaps
    scores.sort(key=lambda x: -x[1])
    reason = "no index yet" if not idx else "query not recorded"
    return {"method": f"word overlap (fallback: {reason})", "source": "canned", "scores": scores,
            "index_used": False}


def duplicates(ids):
    """Pairs among `ids` that look like the same listing twice: the same name, a copied bio, or
    near-identical whole profiles. Whole-profile embeddings alone miss a copied bio (Nov 27:
    ST02 and ST14 share a bio almost word for word but embed at only 0.62), so bios are compared
    directly too."""
    from difflib import SequenceMatcher
    idx = load_index()
    vecs = dict(zip(idx["ids"], idx["vectors"])) if idx else None
    pairs = []
    for a_i, a in enumerate(ids):
        for b in ids[a_i + 1:]:
            same_name = BY_ID[a]["name"].lower() == BY_ID[b]["name"].lower()
            bio = SequenceMatcher(None, BY_ID[a]["bio"].lower(), BY_ID[b]["bio"].lower()).ratio()
            sim = _cos(vecs[a], vecs[b]) if vecs else _lex_cos(_DOC_VECS[a], _DOC_VECS[b])
            if same_name or bio >= DUPLICATE_BIO or sim >= (DUPLICATE_COSINE if vecs else DUPLICATE_LEXICAL):
                pairs.append({"a": a, "b": b, "similarity": round(sim, 3), "bio_similarity": round(bio, 3),
                              "same_name": same_name})
    return pairs


# ---------- why this match ----------

def explain_messages(query, ids):
    profiles = "\n".join(f'<profile id="{i}">{TEXTS[i]}</profile>' for i in ids)
    return [{"role": "system", "content": EXPLAIN_SYSTEM_PROMPT},
            {"role": "user", "content": f"<search>{_clean(query)}</search>\n\n{profiles}"}]


def _clean(text):
    return re.sub(r"</?\s*(search|profile)[^>]*>", "[tag removed]", redact(text)[0], flags=re.I)


def _norm(t):
    return re.sub(r"\s+", " ", t.lower()).strip(" .,'\"")


def ground(stylist_id, evidence):
    """Split evidence into phrases found verbatim in the profile and phrases that aren't."""
    text = _norm(TEXTS[stylist_id])
    ok, bad = [], []
    for e in evidence if isinstance(evidence, list) else []:
        (ok if isinstance(e, str) and _norm(e) and _norm(e) in text else bad).append(e)
    return ok, bad


def _canned_explain(query, ids):
    q = set(_tokens(query))
    out = []
    for i in ids:
        s = BY_ID[i]
        ev = [p for p in s["specialties"] if q & set(_tokens(p))]
        out.append({"stylist_id": i, "why": "[canned] Word overlap with the search: " + (", ".join(ev) or "general fit"),
                    "evidence": ev, "not_covered": "none"})
    return json.dumps({"matches": out})


def explain(query, ids, llm):
    text, source = llm.chat(explain_messages(query, ids), feature=FEATURE, tag="explain",
                            fallback=lambda: _canned_explain(query, ids), temperature=0, json_mode=True)
    try:
        matches = json.loads(text).get("matches", [])
    except (json.JSONDecodeError, AttributeError):
        matches = []
    by_id = {m.get("stylist_id"): m for m in matches if isinstance(m, dict)}
    out = {}
    for i in ids:
        m = by_id.get(i)
        if not m:
            out[i] = {"why": "No explanation returned for this stylist.", "evidence": [], "dropped": [],
                      "not_covered": "none", "verified": False}
            continue
        ok, bad = ground(i, m.get("evidence", []))
        out[i] = {"why": str(m.get("why", "")), "evidence": ok, "dropped": bad,
                  "not_covered": str(m.get("not_covered", "none")), "verified": bool(ok) and not bad}
    return {"source": source, "by_id": out}


# ---------- one search, end to end ----------

def search(query, llm, service=None, k=TOP_K, explain_k=EXPLAIN_K):
    key = normalize_service(service) if service else None
    cands = [s["stylist_id"] for s in STYLISTS if not key or key in s["services"]]
    r = rank(query, llm, cands)
    top = r["scores"][:k]
    ids = [i for i, _ in top]
    expl = explain(query, ids[:explain_k], llm) if ids else {"source": "none", "by_id": {}}
    return {"query": query, "service": key, "method": r["method"], "rank_source": r["source"],
            "results": [{"stylist_id": i, "score": round(sc, 3), **{k2: BY_ID[i][k2] for k2 in
                         ("name", "shop", "role", "services", "specialties", "bio")}} for i, sc in top],
            "duplicates": duplicates(ids), "explanations": expl}
