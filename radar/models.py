"""The one record that flows through the pipeline, plus small text and date helpers."""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import html
import re
from dataclasses import dataclass, field

TYPES = ("sweepstakes", "skill contest", "sample", "loyalty", "culture pass")


@dataclass
class Item:
    found_via: str
    title: str
    url: str = ""
    summary: str = ""
    type: str = "sweepstakes"
    odds_tier: str = "medium"          # guaranteed / niche / medium / long shot
    category: str = ""
    sponsor: str = ""
    sponsor_verified: str = "unknown"  # yes / no / unknown
    prize: str = ""
    est_fmv_usd: float = 0.0           # 0 = unknown
    start_date: str = ""               # ISO dates, "" = unknown
    end_date: str = ""
    rules_url: str = ""
    rules_checked: bool = False        # True once the item's page was actually read
    us_eligible: str = "unknown"       # yes / no / unknown
    ny_eligible: str = "unknown"
    minors_only: bool = False
    entry_frequency: str = ""          # once / daily / weekly / ""
    purchase_required: str = "unknown"
    social_required: str = "unknown"
    automation_ban: str = "unknown"
    how_to_enter: str = ""
    unchecked: bool = False            # a lead with a title only (phone Reddit reader): no link, no rules check
    flags: list[str] = field(default_factory=list)
    score: int = 0

    @property
    def id(self) -> str:
        key = self.url or f"{self.found_via}|{self.title}"
        if self.unchecked:
            key = f"{self.found_via}|{re.sub(r'[^a-z0-9]+', '', self.title.lower())}"
        return hashlib.sha1(key.strip().lower().encode()).hexdigest()[:8]

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.summary}\n{self.prize}"


def clean(text: str) -> str:
    """HTML or plain text -> one line of plain text."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text or "", flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


_MONTHS = {}
for _i in range(1, 13):
    _MONTHS[calendar.month_name[_i].lower()] = _i
    _MONTHS[calendar.month_abbr[_i].lower()] = _i
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
DATE_RE = re.compile(
    rf"\b(?:(?P<m1>\d{{1,2}})/(?P<d1>\d{{1,2}})/(?P<y1>\d{{4}})"
    rf"|(?P<y2>\d{{4}})-(?P<m2>\d{{2}})-(?P<d2>\d{{2}})"
    rf"|(?P<mon>{_MONTH_RE})\.?\s+(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y3>\d{{4}}))?)\b",
    re.I,
)


def find_date(text: str, today: dt.date) -> dt.date | None:
    """First date in the text. A date with no year means its next occurrence (or up to 60 days back)."""
    for m in DATE_RE.finditer(text or ""):
        try:
            if m["m1"]:
                return dt.date(int(m["y1"]), int(m["m1"]), int(m["d1"]))
            if m["y2"]:
                return dt.date(int(m["y2"]), int(m["m2"]), int(m["d2"]))
            month, day = _MONTHS[m["mon"].lower()], int(m["d3"])
            if m["y3"]:
                return dt.date(int(m["y3"]), month, day)
            d = dt.date(today.year, month, day)
            return d if d >= today - dt.timedelta(days=60) else dt.date(today.year + 1, month, day)
        except ValueError:
            continue
    return None
