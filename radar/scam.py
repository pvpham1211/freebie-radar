"""Scam flags. Any flag drops the item from the digest (it is listed in the footer count instead).

The text patterns look at the offer itself (title, summary, prize), not the official rules: genuine rules
routinely mention taxes and tax forms, and that is not a scam sign.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from .models import Item

TEXT_FLAGS = [
    ("pay to claim", r"(pay|fee|shipping|handling|tax(es)?|customs)\b[^.]{0,40}\b(to|before you)\s+(claim|receive|release|get)|"
                     r"(processing|claim|release|delivery)\s+fee"),
    ("odd payment method", r"\b(pay|send|buy|purchase)\b[^.]{0,40}\bgift ?cards?\b|wire transfer|western union|"
                           r"\b(bitcoin|btc|crypto|usdt|zelle|cash ?app|venmo)\b"),
    ("asks for bank or SSN", r"bank (account|info|details|login)|routing number|social security|\bSSN\b|credit card (number|details)"),
    ("off-platform contact", r"\b(telegram|whatsapp)\b|\b(dm|message|text|inbox)\s+(me|us)\s+(to|for)\s+(claim|win|enter)"),
    ("free plus shipping", r"free\s*(\+|plus|,)\s*(just\s+)?(pay\s+)?(s&h|shipping)|just (pay|cover) (for )?(the )?shipping|pay only (for )?shipping"),
]
# Hosts that hide who is behind a promotion.
OPAQUE_HOSTS = {"bit.ly", "tinyurl.com", "t.co", "cutt.ly", "rb.gy", "is.gd", "linktr.ee", "t.me", "wa.me",
                "forms.gle", "docs.google.com"}


def _domain(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return ".".join(host.split(".")[-2:])


def verify_sponsor(item: Item) -> str:
    """'yes' when the rules live on the same site as the offer or on a site named after the sponsor."""
    if not item.rules_url:
        return "unknown"
    rules = _domain(item.rules_url)
    name = re.sub(r"[^a-z0-9]", "", item.sponsor.lower())
    if rules == _domain(item.url) or (len(name) >= 4 and rules.split(".")[0] in name):
        return "yes"
    return "unknown"


def flags(item: Item) -> list[str]:
    found = [name for name, pattern in TEXT_FLAGS if re.search(pattern, item.text, re.I)]
    for url in (item.url, item.rules_url):
        host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        if host in OPAQUE_HOSTS:
            found.append("unverifiable sponsor link")
            break
    if item.type == "sweepstakes" and item.rules_checked and not item.rules_url:
        found.append("no official rules")
    return found
