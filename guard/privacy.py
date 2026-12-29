"""Keeps personal data away from the language model.

Two techniques:

* Pseudonyms: the model sees "C-7K2QXM", never a name. Only the guard can translate it back.
* Scrubbing: names, addresses and numbers inside free text (notes, messages) are masked.

Limit: scrubbing finds the customer's own name and typical patterns. The name of a person
that appears only in a free-text note ("called Julien") is not recognised.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from html import unescape

_PATTERNS = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE), "[link]"),
    # An IBAN: two letters, two check digits, then 11 to 30 characters in groups.
    (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{2,4}){3,8}\b"), "[iban]"),
    (re.compile(r"(?<![\w/])\+?\(?\d[\d ().-]{7,}\d\b"), "[number]"),
)
_TAG = re.compile(r"<[^>]+>")


def pseudonym(partner_id: int, secret: str) -> str:
    """Stable for one customer, but useless without the secret."""
    digest = hmac.new(secret.encode(), str(partner_id).encode(), hashlib.sha256).digest()
    return "C-" + base64.b32encode(digest)[:6].decode()


def scrub(html: str, known: list[str], max_chars: int = 500) -> str:
    """Plain text without known values (names, email, phone) and without typical identifiers."""
    text = " ".join(unescape(_TAG.sub(" ", html)).split())
    for value in sorted(filter(None, known), key=len, reverse=True):
        text = re.sub(re.escape(value), "[customer]", text, flags=re.IGNORECASE)
    for pattern, label in _PATTERNS:
        text = pattern.sub(label, text)
    return text[:max_chars]
