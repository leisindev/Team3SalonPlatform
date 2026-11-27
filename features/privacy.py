"""PII redaction before any model call (Chapter 7 safeguard).

Client text can contain contact details the models don't need to sort, search, or book: phone
numbers, email addresses, and card-like numbers. They are replaced with a placeholder in code
before the text goes into a prompt. The original stays on the platform (for staff); only the
redacted text leaves it. Photos get their own privacy step (face blur, metadata removal) in
features/photo.py.
"""

import re

PATTERNS = [
    ("card number", re.compile(r"\b\d(?:[ -]?\d){12,18}\b"), "[card number removed]"),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), "[email removed]"),
    ("phone number", re.compile(r"(?<!\w)(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)"),
     "[phone removed]"),
]


def redact(text):
    """Return (redacted_text, list of what was removed, e.g. ["phone number", "email"])."""
    found = []
    for name, pattern, placeholder in PATTERNS:
        text, n = pattern.subn(placeholder, text)
        found += [name] * n
    return text, found
