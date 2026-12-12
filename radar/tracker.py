"""The tracker CSV: one row per item, edited by the daily run and by 'mark' (standard library only)."""
from __future__ import annotations

import csv
import datetime as dt
import re
from pathlib import Path

COLUMNS = [
    "id", "found_via", "sponsor", "sponsor_verified", "type", "prize", "est_fmv_usd", "category", "ny_eligible",
    "entry_frequency", "automation_ban", "odds_tier", "start_date", "end_date", "rules_url", "entered_dates", "status",
    "win_notice_channel", "win_verified", "prize_received_date", "taxable_fmv", "notes",
    # extras the digest needs
    "title", "url", "score", "found_date", "how_to_enter",
]
LEAD_NOTE = "unchecked lead"
MARK_RE = re.compile(r"^\s*(entered|won|lost)\s*:\s*([0-9a-f]{8})\b", re.I)


def load(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [{c: row.get(c, "") or "" for c in COLUMNS} for row in csv.DictReader(f)]


def save(path: Path, rows: list[dict]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def add(rows: list[dict], item, today: dt.date, how: str) -> dict:
    row = {c: "" for c in COLUMNS}
    row.update(
        id=item.id, found_via=item.found_via, sponsor=item.sponsor, sponsor_verified=item.sponsor_verified, type=item.type,
        prize=item.prize or item.title, est_fmv_usd=f"{item.est_fmv_usd:g}" if item.est_fmv_usd else "", category=item.category,
        ny_eligible=item.ny_eligible, entry_frequency=item.entry_frequency, automation_ban=item.automation_ban,
        odds_tier=item.odds_tier, start_date=item.start_date, end_date=item.end_date, rules_url=item.rules_url, status="open",
        notes=LEAD_NOTE if item.unchecked else "", title=item.title, url=item.url, score=str(item.score),
        found_date=today.isoformat(), how_to_enter=how,
    )
    rows.append(row)
    return row


def parse_mark(title: str) -> tuple[str, str] | None:
    """'entered: 1a2b3c4d' (an issue title) -> ('entered', '1a2b3c4d')."""
    m = MARK_RE.match(title or "")
    return (m.group(1).lower(), m.group(2).lower()) if m else None


def mark(rows: list[dict], item_id: str, status: str, day: dt.date) -> dict:
    row = next((r for r in rows if r["id"] == item_id), None)
    if row is None:
        raise KeyError(f"no tracker row with id {item_id}")
    if status == "entered":
        dates = set(filter(None, row["entered_dates"].split(";"))) | {day.isoformat()}
        row["entered_dates"] = ";".join(sorted(dates))
        if row["status"] in ("open", "expired", "entered"):
            row["status"] = "entered"
    elif status == "won":
        row["status"] = "won"
        row["taxable_fmv"] = row["taxable_fmv"] or row["est_fmv_usd"]
        row["notes"] = "; ".join(filter(None, [row["notes"], f"won {day.isoformat()}"]))
    elif status == "lost":
        row["status"] = "lost"
    else:
        raise ValueError(f"unknown status {status}")
    return row


def expire(rows: list[dict], today: dt.date) -> None:
    """Open items past their end date (or with no end date after 21 days; leads after 7) become expired."""
    for row in rows:
        if row["status"] != "open":
            continue
        age = (today - dt.date.fromisoformat(row["found_date"])).days if row["found_date"] else 0
        limit = 7 if row["notes"].startswith(LEAD_NOTE) else 21
        if (row["end_date"] and row["end_date"] < today.isoformat()) or (not row["end_date"] and age > limit):
            row["status"] = "expired"


def reminders(rows: list[dict], today: dt.date) -> tuple[list[dict], list[dict]]:
    """(entered items that take a daily entry and have none today, open or entered items ending within 48 hours)."""
    t, soon = today.isoformat(), (today + dt.timedelta(days=2)).isoformat()
    live = [r for r in rows if r["status"] in ("open", "entered") and not (r["end_date"] and r["end_date"] < t)]
    daily = [r for r in live if r["status"] == "entered" and r["entry_frequency"] == "daily" and t not in r["entered_dates"]]
    ending = [r for r in live if r["end_date"] and r["end_date"] <= soon and r["type"] != "culture pass"]
    return daily, ending


def _money(value: str) -> float:
    try:
        return float(value)
    except ValueError:
        return 0.0


def weekly(rows: list[dict], today: dt.date, minutes_per_entry: float = 2) -> dict:
    """Wins this week, taxable value this year, and value won per hour spent, by category."""
    week_ago = (today - dt.timedelta(days=7)).isoformat()
    won = [r for r in rows if r["status"] == "won"]
    won_dates = {r["id"]: (re.search(r"won (\d{4}-\d\d-\d\d)", r["notes"]) or [None, ""])[1] for r in won}
    by_cat: dict[str, dict] = {}
    for r in rows:
        entries = len(list(filter(None, r["entered_dates"].split(";"))))
        if not entries and r["status"] != "won":
            continue
        c = by_cat.setdefault(r["category"] or "other", {"entries": 0, "won_usd": 0.0})
        c["entries"] += entries
        c["won_usd"] += _money(r["taxable_fmv"]) if r["status"] == "won" else 0
    for c in by_cat.values():
        hours = c["entries"] * minutes_per_entry / 60
        c["hours"] = round(hours, 2)
        c["usd_per_hour"] = round(c["won_usd"] / hours, 2) if hours else 0.0
    return {
        "wins_this_week": [r for r in won if won_dates[r["id"]] >= week_ago],
        "taxable_this_year": sum(_money(r["taxable_fmv"]) for r in won if won_dates[r["id"]].startswith(str(today.year))),
        "by_category": dict(sorted(by_cat.items(), key=lambda kv: -kv[1]["usd_per_hour"])),
    }
