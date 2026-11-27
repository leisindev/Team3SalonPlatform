"""One gateway for every model call in the platform (adapted from the Week 3 lab's chat()).

Three modes, chosen once at start-up:
- live:    an OpenAI key is in the OPENAI_API_KEY environment variable. Every response is
           recorded to recorded_runs/<feature>.json so it can be replayed later.
- cached:  no key. A call that was recorded before is replayed exactly.
- canned:  no key and no recording for this exact call. The feature's own fallback answer is
           used, and the call is marked "canned" so the UI can say so.

Every call returns (text, source) where source is "live", "replayed", or "canned". The app
shows the source as a badge, so a demo can never pass canned answers off as real ones.

Recorded runs are matched on a hash of the exact request (messages, temperature, JSON mode).
All *.json files in recorded_runs/ are loaded and merged, so a teammate's recordings can be
dropped into the folder under any file name. The key is never written to disk.
"""

import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "recorded_runs"
MODEL = "gpt-4o-mini"
EMBED_MODEL = "text-embedding-3-small"

# USD per 1M tokens. Assumed list prices for the cost note; check OpenAI's pricing page before quoting.
PRICES = {"gpt-4o-mini": {"in": 0.15, "out": 0.60}, EMBED_MODEL: {"in": 0.02, "out": 0.0}}


def cost_usd(model, prompt_tokens, completion_tokens):
    p = PRICES.get(model, PRICES["gpt-4o-mini"])
    return (prompt_tokens * p["in"] + completion_tokens * p["out"]) / 1_000_000


def call_key(messages, temperature, json_mode, tools=None):
    """Short fingerprint of the exact request. Same function as the Nov 2 notebook, so its
    recordings still match. Note: temperature 0 and 0.0 hash differently; features pass 0.
    Tool schemas are part of the key only when a call uses tools."""
    req = {"messages": messages, "temperature": temperature, "json_mode": json_mode}
    if tools is not None:
        req["tools"] = tools
    blob = json.dumps(req, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def load_recorded_runs(runs_dir=RUNS_DIR):
    recorded = {}
    for path in sorted(Path(runs_dir).glob("*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                recorded.update(json.load(f))
        except (json.JSONDecodeError, OSError):
            pass  # a broken file must not stop the app from launching
    return recorded


def _make_client(api_key):
    from openai import OpenAI
    try:
        # Kat's machine needs uncompressed responses (Brotli/httpx decoder issue).
        import httpx2
        return OpenAI(api_key=api_key,
                      http_client=httpx2.Client(headers={"Accept-Encoding": "identity"}))
    except ImportError:
        return OpenAI(api_key=api_key)


class LLM:
    def __init__(self, api_key=None, force_cached=False, runs_dir=RUNS_DIR):
        if api_key is None:
            api_key = os.environ.get("OPENAI_API_KEY", "")
        self.live = bool(api_key) and not force_cached
        self.client = _make_client(api_key) if self.live else None
        self.runs_dir = Path(runs_dir)
        self.recorded = load_recorded_runs(self.runs_dir)
        self.usage = []  # one entry per call this session: feature, tag, model, tokens, source

    def _track(self, feature, tag, model, source, usage, est_chars=0):
        """Token use for the cost note. Live: the API's counts. Replayed: the counts recorded with
        the run (or a 4-characters-per-token estimate for older recordings). Canned: estimate."""
        if usage:
            pt, ct, est = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), False
        else:
            pt, ct, est = est_chars // 4, 0, True
        self.usage.append({"feature": feature, "tag": tag, "model": model, "source": source,
                           "prompt_tokens": pt, "completion_tokens": ct, "estimated": est,
                           "usd": cost_usd(model, pt, ct)})

    def session_cost(self):
        return sum(u["usd"] for u in self.usage)

    @property
    def mode(self):
        return "live" if self.live else "cached"

    def chat(self, messages, *, feature, tag, fallback, temperature=0, json_mode=False, tools=None,
             cache_key=None):
        """Return (text, source). `fallback` is a function () -> text, used only when there is
        no key and no recording for this exact call.

        With `tools` (function calling), text is a JSON string:
        {"content": str or null, "tool_calls": [{"id", "name", "arguments"}]}.

        `cache_key`: a stable description of the request to match recordings on, instead of the
        messages (used for photos, whose encoded bytes can differ slightly between machines)."""
        key = (call_key(messages, temperature, json_mode, tools) if cache_key is None else
               hashlib.sha256(json.dumps(cache_key, sort_keys=True).encode("utf-8")).hexdigest()[:16])

        chars = len(json.dumps(messages, ensure_ascii=False)) if cache_key is None else 1500
        if not self.live:
            if key in self.recorded:
                rec = self.recorded[key]
                self._track(feature, tag, MODEL, "replayed", rec.get("usage"), chars)
                return rec["response"], "replayed"
            self._track(feature, tag, MODEL, "canned", None, chars)
            return fallback(), "canned"

        kwargs = {"model": MODEL, "messages": messages, "temperature": temperature}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if tools is not None:
            kwargs["tools"] = tools
            kwargs["parallel_tool_calls"] = False  # one tool call per step keeps the trace readable
        resp = self.client.chat.completions.create(**kwargs)
        msg = resp.choices[0].message
        usage = {"prompt_tokens": resp.usage.prompt_tokens, "completion_tokens": resp.usage.completion_tokens}
        if tools is None:
            text = msg.content
        else:
            text = json.dumps({"content": msg.content,
                               "tool_calls": [{"id": c.id, "name": c.function.name,
                                               "arguments": c.function.arguments}
                                              for c in (msg.tool_calls or [])]}, ensure_ascii=False)

        self.recorded[key] = {"tag": tag, "model": MODEL, "response": text, "usage": usage}
        self._save(feature, key, self.recorded[key])
        self._track(feature, tag, MODEL, "live", usage)
        return text, "live"

    def embed(self, texts, *, feature, tag="embed"):
        """Embed a list of texts with one model call. Returns (vectors or None, source). With no
        key and no recording it returns (None, "canned") and the caller uses its own fallback."""
        key = hashlib.sha256(json.dumps({"embed": EMBED_MODEL, "input": texts}, ensure_ascii=False)
                             .encode("utf-8")).hexdigest()[:16]
        if not self.live:
            if key in self.recorded:
                rec = self.recorded[key]
                self._track(feature, tag, EMBED_MODEL, "replayed", rec.get("usage"))
                return rec["response"], "replayed"
            return None, "canned"
        resp = self.client.embeddings.create(model=EMBED_MODEL, input=texts)
        vectors = [[round(x, 6) for x in d.embedding] for d in resp.data]
        usage = {"prompt_tokens": resp.usage.prompt_tokens, "completion_tokens": 0}
        self.recorded[key] = {"tag": tag, "model": EMBED_MODEL, "response": vectors, "usage": usage}
        self._save(feature, key, self.recorded[key])
        self._track(feature, tag, EMBED_MODEL, "live", usage)
        return vectors, "live"

    def _save(self, feature, key, entry):
        """Append one recording to recorded_runs/<feature>.json (one file per feature keeps
        teammates' recordings from colliding)."""
        self.runs_dir.mkdir(exist_ok=True)
        path = self.runs_dir / f"{feature}.json"
        data = {}
        if path.exists():
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        data[key] = entry
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
