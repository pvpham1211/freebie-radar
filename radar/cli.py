"""Command line: python -m radar run | mark | weekly."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

from . import tracker

ROOT = Path(__file__).resolve().parent.parent
NY = ZoneInfo("America/New_York")


def _yaml(name: str, data_dir: Path) -> dict:
    """A config file from the data folder if it has one (private overrides), else from the code repo."""
    import yaml
    path = data_dir / name if (data_dir / name).exists() else ROOT / name
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _github_output(**values: str) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.writelines(f"{k}={v}\n" for k, v in values.items())


def run(a: argparse.Namespace) -> int:
    from . import digest, rules, scam, score, sources
    from .fetch import Fetcher

    data, now = Path(a.data), dt.datetime.now(NY)
    today = dt.date.fromisoformat(a.date) if a.date else now.date()
    state_path = data / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    if a.scheduled and (now.hour < a.hour or state.get("last_run") == today.isoformat()):
        print(f"not due (New York time {now:%H:%M}, last run {state.get('last_run')})")
        _github_output(ran="false")
        return 0

    profile, config = _yaml("profile.yaml", data), _yaml("sources.yaml", data)
    fetcher = Fetcher(data / "cache" / "pages", contact=os.environ.get("RADAR_CONTACT", ""), offline=a.offline)
    items, notes = sources.collect(config.get("sources", []), fetcher, data, today)

    rows = tracker.load(data / "tracker.csv")
    known = {r["id"] for r in rows} | set(state.get("dropped", {}))
    dropped: Counter = Counter()
    for item in {i.id: i for i in items}.values():
        if item.id in known:
            continue
        rules.enrich(item, fetcher, data / "cache" / "rules", today, use_llm=False if a.no_llm else None)
        item.sponsor_verified = scam.verify_sponsor(item)
        item.flags = scam.flags(item)
        reason = score.ineligible(item, profile, today) or (f"scam flag: {item.flags[0]}" if item.flags else None)
        if reason:
            dropped[reason] += 1
            state.setdefault("dropped", {})[item.id] = today.isoformat()
            continue
        score.score(item, profile)
        tracker.add(rows, item, today, score.how_to_enter(item))
    tracker.expire(rows, today)

    cutoff = (today - dt.timedelta(days=90)).isoformat()
    state["dropped"] = {k: v for k, v in state.get("dropped", {}).items() if v >= cutoff}
    weekly = tracker.weekly(rows, today, profile.get("minutes_per_entry", 2)) if today.weekday() == 6 or a.weekly else None
    subject, text, page = digest.build(
        rows, today, repo=os.environ.get("RADAR_DATA_REPO", ""), evergreen=_yaml("evergreen.yaml", data).get("items", []),
        weekly=weekly, notes=notes + fetcher.notes, dropped=dict(dropped), reminders=tracker.reminders(rows, today))

    if a.dry_run:
        sys.stdout.reconfigure(errors="replace")
        print(f"Subject: {subject}\n\n{text}")
        return 0
    tracker.save(data / "tracker.csv", rows)
    if a.site:
        digest.write_site(Path(a.site), page)
    if a.no_email or not os.environ.get("GMAIL_USER"):
        print("email not sent (GMAIL_USER not set or --no-email)")
    else:
        digest.send_email(subject, text, page)
        print(f"emailed: {subject}")
    state["last_run"] = today.isoformat()
    state_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    _github_output(ran="true")
    return 0


def mark(a: argparse.Namespace) -> int:
    parsed = tracker.parse_mark(a.title) if a.title else (a.status, a.id)
    if not parsed or not parsed[1]:
        print("nothing to do: expected a title like 'entered: 1a2b3c4d'")
        return 1
    status, item_id = parsed
    path = Path(a.data) / "tracker.csv"
    rows = tracker.load(path)
    day = dt.date.fromisoformat(a.date) if a.date else dt.datetime.now(NY).date()
    try:
        row = tracker.mark(rows, item_id, status, day)
    except KeyError as e:
        print(e.args[0])
        return 1
    tracker.save(path, rows)
    print(f"{row['id']} -> {row['status']} ({row['title']})")
    return 0


def weekly(a: argparse.Namespace) -> int:
    data = Path(a.data)
    report = tracker.weekly(tracker.load(data / "tracker.csv"), dt.datetime.now(NY).date(),
                            _yaml("profile.yaml", data).get("minutes_per_entry", 2))
    print(json.dumps({**report, "wins_this_week": [r["title"] for r in report["wins_this_week"]]}, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="radar", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="find new items, update the tracker, send the digest")
    r.add_argument("--data", default="data", help="folder holding tracker.csv, the cache and phone Reddit readings")
    r.add_argument("--site", help="folder to write the web page into")
    r.add_argument("--dry-run", action="store_true", help="print the digest; send nothing and save nothing but the page cache")
    r.add_argument("--no-email", action="store_true")
    r.add_argument("--no-llm", action="store_true", help="pattern matching only, even if ANTHROPIC_API_KEY is set")
    r.add_argument("--offline", action="store_true", help="use only pages already in the cache")
    r.add_argument("--weekly", action="store_true", help="include the weekly summary (it is automatic on Sundays)")
    r.add_argument("--scheduled", action="store_true", help="run only once a day, at or after --hour New York time")
    r.add_argument("--hour", type=int, default=7)
    r.add_argument("--date", help="pretend today is YYYY-MM-DD (for testing)")
    r.set_defaults(func=run)
    m = sub.add_parser("mark", help="mark an item entered, won or lost")
    m.add_argument("id", nargs="?")
    m.add_argument("status", nargs="?", default="entered", choices=["entered", "won", "lost"])
    m.add_argument("--title", help="an issue title such as 'entered: 1a2b3c4d' (used by the GitHub workflow)")
    m.add_argument("--data", default="data")
    m.add_argument("--date")
    m.set_defaults(func=mark)
    w = sub.add_parser("weekly", help="print the weekly summary")
    w.add_argument("--data", default="data")
    w.set_defaults(func=weekly)
    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
