"""Eligibility filter and the 1-5 score: value to me x odds x effort (cube root, so one weak factor drags it down)."""
from __future__ import annotations

import datetime as dt
import re

from .models import Item

ODDS_POINTS = {"guaranteed": 5, "niche": 5, "medium": 3, "long shot": 1}


def categorize(item: Item, profile: dict) -> tuple[str, int]:
    """(category, value points). Interests are listed in priority order: the first two are worth 5 points."""
    points = [5, 5, 4, 4, 3, 2]
    text = item.text.lower() + " " + item.found_via.lower()
    for i, interest in enumerate(profile.get("interests", [])):
        if any(re.search(rf"(?<![a-z]){re.escape(k.lower())}s?(?![a-z])", text) for k in interest["keywords"]):
            return interest["category"], points[min(i, len(points) - 1)]
    return "other", 1


def ineligible(item: Item, profile: dict, today: dt.date) -> str | None:
    """Why this item is not for me, or None."""
    text = item.text.lower()
    for word in profile.get("exclude", []):
        if re.search(rf"(?<![a-z]){re.escape(word.lower())}(?![a-z])", text):
            return f"excluded topic: {word}"
    if item.us_eligible == "no":
        return "not open to US residents"
    if item.ny_eligible == "no":
        return "void in New York"
    if item.minors_only:
        return "under-18 only"
    if item.end_date and item.end_date < today.isoformat():
        return "already ended"
    return None


def score(item: Item, profile: dict) -> int:
    item.category, value = categorize(item, profile)
    if item.est_fmv_usd >= 200:
        value += 1
    elif 0 < item.est_fmv_usd < 10:
        value -= 1
    if item.type == "culture pass" and "manhattan" not in item.summary.lower():
        value -= 1                                         # a trip to another borough
    if item.est_fmv_usd >= 5000 and item.odds_tier != "guaranteed":
        item.odds_tier = "long shot"                       # big prizes draw big crowds
    effort = 5
    if item.type == "skill contest":
        effort = 1                                         # you have to make something
    elif item.type == "culture pass":
        effort = 4
    if item.purchase_required == "yes":
        effort -= 3
    if item.social_required == "yes":
        effort -= 1
    value, effort = max(1, min(5, value)), max(1, min(5, effort))
    item.score = max(1, min(5, round((value * ODDS_POINTS.get(item.odds_tier, 3) * effort) ** (1 / 3))))
    if item.unchecked:
        item.score = min(item.score, 3)                    # nothing about it has been verified
    return item.score


def how_to_enter(item: Item) -> str:
    if item.how_to_enter:
        return item.how_to_enter
    if item.unchecked:
        return "Unchecked lead: find the post in the Reddit app and read its rules yourself before entering."
    if item.type == "culture pass":
        return "Free program: open the link to confirm the time and whether you need to register."
    if item.type == "skill contest":
        return "Design contest: you make and submit your own work by the deadline (no AI-written entries)."
    line = "Open the link, read the rules and fill in the sponsor's form yourself"
    if item.entry_frequency == "daily":
        line += "; you can enter once a day"
    if item.purchase_required == "yes":
        line += "; a purchase is required"
    if item.social_required == "yes":
        line += "; needs a follow or share"
    return line + "."
