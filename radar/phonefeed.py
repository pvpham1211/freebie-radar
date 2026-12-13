"""Turn OCR of the phone's Reddit feed screens into posts. Pure text handling: no phone, no network.

A screen is a list of OCR boxes {"text", "x", "y"}. A post starts at its header row ("name · 7h · site") and
ends at the vote row under it. The header is the only reliable marker, so a post with no readable age is skipped.
"""
from __future__ import annotations

import re

AGE = r"\d+(?:mo|min|m|hr|h|d|w|y)"
# "zevelia · 24m", "e TranceLifeUS ly · gleam.io" (avatar read as a letter, "1y" read as "ly")
HEADER = re.compile(rf"^(?:\S\s)?(?P<author>[\w-]{{3,}})\s*\W?\s*(?P<age>{AGE}|ly)(?:\s*[^\w\s].*)?$")
AD = re.compile(r"^(?:\S\s)?[\w-]{3,}\s*\W?\s*(?:ad|promoted)\b", re.I)
# the vote row: "29 19", "Vote", and OCR variants such as "23 I" or "014 0 D 9"
ACTION_ROW = re.compile(r"^\W{0,2}(?:vote|share|\d[\d.,k]*)(?:\s+\S{1,2}){0,4}\W{0,3}$", re.I)
CHROME = re.compile(r"^(recommended for you|join|feed options|sign up|community highlights|see more)\b", re.I)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def rows(screen: list[dict], top: int, bottom: int) -> list[str]:
    """Boxes on the same text row joined left to right; only rows that start in the left column are kept."""
    boxes = sorted((b for b in screen if top <= b["y"] <= bottom and b["x"] < 700 and b["text"].strip()),   # x >= 700: thumbnails, Join
                   key=lambda b: (b["y"], b["x"]))
    out: list[list[dict]] = []
    for b in boxes:
        if out and abs(out[-1][0]["y"] - b["y"]) <= 14:
            out[-1].append(b)
        else:
            out.append([b])
    return [" ".join(b["text"].strip() for b in sorted(r, key=lambda b: b["x"])) for r in out if min(b["x"] for b in r) < 300]


def feed_lines(screens: list[list[dict]], top: int = 250, bottom: int = 2150) -> list[str]:
    """Rows of all screens in order, with the overlap between scrolled screens dropped."""
    out: list[str] = []
    for screen in screens:
        fresh = rows(screen, top, bottom)
        seen = {_norm(t) for t in out[-40:]}
        start = 0
        for i, t in enumerate(fresh):
            if len(_norm(t)) > 6 and _norm(t) in seen:
                start = i + 1
        out += fresh[start:]
    return out


def split_posts(lines: list[str], sub: str) -> list[dict]:
    posts: list[dict] = []
    cur: dict | None = None
    open_body = False

    def close():
        nonlocal cur
        if cur and cur["body"]:
            posts.append({"subreddit": sub, "author": cur["author"], "age": cur["age"],
                          "feed_first_line": cur["body"][0], "page_text": "\n".join(cur["body"])})
        cur = None

    for t in lines:
        m = HEADER.match(t)
        if AD.match(t):                       # a promoted post: skip everything up to the next header
            close()
            open_body = False
        elif m:
            close()
            age = "1y" if m["age"] == "ly" else m["age"].replace(" ", "")
            cur, open_body = {"author": m["author"], "age": age, "body": []}, True
        elif ACTION_ROW.match(t):
            open_body = False
        elif cur and open_body and not CHROME.match(t):
            cur["body"].append(t)
    close()
    return posts
