"""Build the daily digest (plain text + phone-friendly HTML), email it, and write the web page."""
from __future__ import annotations

import datetime as dt
import os
import smtplib
from email.message import EmailMessage
from html import escape
from pathlib import Path
from urllib.parse import quote

from .tracker import LEAD_NOTE

TAX_NOTE = ("All prizes are taxable income, whether or not a form arrives. From 2026 sponsors send a 1099-MISC "
            "only for prizes of $2,000 or more.")


def mark_link(row: dict, repo: str, status: str = "entered") -> str:
    """A link that opens a prefilled GitHub issue; submitting it is what marks the item."""
    if not repo:
        return ""
    body = f"Submit this issue to mark it as {status} today:\n\n{row['title']}\n\n(Change the first word of the title to won or lost if needed.)"
    return f"https://github.com/{repo}/issues/new?title={quote(status + ': ' + row['id'])}&body={quote(body)}"


def evergreen_due(entries: list[dict], today: dt.date) -> list[dict]:
    """Fixed recurring reminders: when = daily | mon..sun | a day of the month (1-31) | MM-DD."""
    due = []
    for e in entries or []:
        when = str(e.get("when", "daily")).lower()
        if (when == "daily" or when == today.strftime("%a").lower() or when == str(today.day)
                or when == today.strftime("%m-%d")):
            due.append(e)
    return due


def pick_top(rows: list[dict], n: int = 10, per_type: int = 4) -> list[dict]:
    """Best open items that are not unchecked leads; at most per_type of one type so nothing crowds the list."""
    pool = [r for r in rows if r["status"] == "open" and not r["notes"].startswith(LEAD_NOTE)]
    pool.sort(key=lambda r: (-int(r["score"] or 0), r["end_date"] or "9999"))
    top, count = [], {}
    for r in pool:
        if count.get(r["type"], 0) < per_type and len(top) < n:
            top.append(r)
            count[r["type"]] = count.get(r["type"], 0) + 1
    return top


def _facts(r: dict) -> str:
    value = f"${float(r['est_fmv_usd']):,.0f}" if r["est_fmv_usd"] else "value not stated"
    deadline = f"ends {r['end_date']}" if r["end_date"] else "no deadline found"
    prize = f"prize: {r['prize']} · " if r["prize"] and r["prize"] != r["title"] else ""
    return f"{prize}{value} · odds: {r['odds_tier'] or 'unknown'} · {deadline}"


def build(rows: list[dict], today: dt.date, repo: str = "", evergreen: list[dict] | None = None,
          weekly: dict | None = None, notes: list[str] | None = None, dropped: dict | None = None,
          reminders: tuple[list[dict], list[dict]] = ((), ())) -> tuple[str, str, str]:
    """Returns (subject, plain text, html)."""
    t = today.isoformat()
    top = pick_top(rows)
    fresh = sorted((r for r in rows if r["notes"].startswith(LEAD_NOTE) and r["found_date"] == t and r["status"] == "open"),
                   key=lambda r: (-int(r["score"] or 0), r["category"] in ("general freebies", "other")))
    leads = [r for r in fresh if r["found_via"].startswith("r/")][:10]
    blog = [r for r in fresh if not r["found_via"].startswith("r/")]
    posts = [r for r in blog if r["type"] != "sweepstakes"][:12]
    draws = [r for r in blog if r["type"] == "sweepstakes"][:15]
    daily, ending = reminders
    txt: list[str] = [f"Freebie Radar, {today.strftime('%a %b %d').replace(' 0', ' ')}", ""]
    htm: list[str] = []

    def section(title: str) -> None:
        txt.extend([title.upper(), ""])
        htm.append(f'<h2 style="font-size:17px;margin:22px 0 8px;border-bottom:1px solid #ddd;padding-bottom:4px">{escape(title)}</h2>')

    def card(r: dict, n: int | None = None, show_rules: bool = True) -> None:
        new = " (new)" if r["found_date"] == t else ""
        head = f"{f'{n}. ' if n else ''}{r['title'] or r['prize']}{new}"
        show_rules = show_rules and r["type"] != "culture pass"
        link = mark_link(r, repo)
        txt.append(f"{head}  [score {r['score']}/5]")
        txt.append(f"   {_facts(r)}")
        if r["sponsor"]:
            txt.append(f"   from {r['sponsor']} via {r['found_via']}")
        txt.append(f"   {r['how_to_enter']}")
        txt.append(f"   open: {r['url']}")
        if show_rules:
            txt.append(f"   rules: {r['rules_url'] or 'not found, read the page before entering'}")
        if link:
            txt.append(f"   mark entered: {link}")
        txt.append("")
        buttons = f'<a href="{escape(r["url"])}" style="{BTN}">Open</a>'
        if show_rules and r["rules_url"]:
            buttons += f'<a href="{escape(r["rules_url"])}" style="{BTN}">Rules</a>'
        if link:
            buttons += f'<a href="{escape(link)}" style="{BTN};background:#1a7f37;color:#fff;border-color:#1a7f37">Mark entered</a>'
        sponsor = f"{escape(r['sponsor'])} · " if r["sponsor"] else ""
        htm.append(
            f'<div style="border:1px solid #ddd;border-radius:10px;padding:12px;margin:10px 0">'
            f'<div style="font-weight:600;font-size:16px">{escape(head)}</div>'
            f'<div style="color:#555;font-size:13px;margin:4px 0">Score {escape(r["score"])}/5 · {escape(_facts(r))}</div>'
            f'<div style="color:#555;font-size:13px">{sponsor}via {escape(r["found_via"])}'
            f'{"" if r["rules_url"] or not show_rules else " · rules not found"}</div>'
            f'<div style="font-size:14px;margin:8px 0">{escape(r["how_to_enter"])}</div><div>{buttons}</div></div>')

    if daily or ending:
        section("Reminders")
        for r in daily:
            card({**r, "how_to_enter": "Daily entry allowed and none logged today."})
        for r in ending:
            if r not in daily:
                card({**r, "how_to_enter": f"Ends {r['end_date']}. " + ("You have entered." if r["status"] == "entered" else "Not entered yet.")})
    section(f"Top {len(top)}" if top else "Top picks")
    if not top:
        txt.extend(["Nothing open right now.", ""])
        htm.append("<p>Nothing open right now.</p>")
    for i, r in enumerate(top, 1):
        card(r, i)
    if leads:
        section("Reddit leads (titles only, not checked)")
        for r in leads:
            card(r, show_rules=False)
    if posts:
        section("Freebies from blogs (not checked)")
        for r in posts:
            card(r, show_rules=False)
    if draws:
        section("Sweepstakes from blogs (not checked)")
        for r in draws:
            card(r, show_rules=False)
    due = evergreen_due(evergreen or [], today)
    if due:
        section("Also worth a look today")
        for e in due:
            txt.extend([f"- {e['name']}: {e.get('note', '')}", f"   {e.get('url', '')}", ""])
            htm.append(f'<p style="margin:8px 0"><a href="{escape(e.get("url", ""))}">{escape(e["name"])}</a>: {escape(e.get("note", ""))}</p>')
    if weekly is not None:
        section("This week")
        wins = weekly["wins_this_week"]
        lines = [f"Wins this week: {len(wins)}" + (" (" + ", ".join(r["prize"] or r["title"] for r in wins) + ")" if wins else ""),
                 f"Prize value logged for taxes this year: ${weekly['taxable_this_year']:,.2f}", TAX_NOTE]
        for cat, c in weekly["by_category"].items():
            lines.append(f"{cat}: {c['entries']} entries, about {c['hours']} h, ${c['won_usd']:,.0f} won = ${c['usd_per_hour']:,.0f}/hour")
        txt.extend(lines + [""])
        htm.extend(f'<p style="margin:6px 0;font-size:14px">{escape(line)}</p>' for line in lines)
    foot = []
    if dropped:
        foot.append("Dropped today: " + ", ".join(f"{n} {reason}" for reason, n in sorted(dropped.items())))
    foot.extend(notes or [])
    foot.append("This tool only reads and reminds. You enter everything yourself.")
    txt.extend(["--"] + foot)
    htm.append('<div style="color:#777;font-size:12px;margin-top:24px">' + "<br>".join(escape(line) for line in foot) + "</div>")

    subject = f"Freebie Radar {t}: {len(top)} picks" + (f", {len(daily) + len(ending)} reminders" if daily or ending else "")
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
            f"<title>Freebie Radar {t}</title></head>"
            '<body style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:620px;margin:0 auto;padding:12px;color:#111">'
            f'<h1 style="font-size:20px;margin:4px 0">{escape(txt[0])}</h1>' + "".join(htm) + "</body></html>")
    return subject, "\n".join(txt), page


BTN = ("display:inline-block;padding:9px 14px;margin:4px 6px 0 0;border:1px solid #888;border-radius:8px;"
       "text-decoration:none;color:#111;font-size:14px")


def send_email(subject: str, text: str, page: str) -> None:
    """Gmail SMTP with an app password. Needs GMAIL_USER and GMAIL_APP_PASSWORD; DIGEST_TO defaults to GMAIL_USER."""
    user, password = os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"]
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, os.environ.get("DIGEST_TO") or user
    msg.set_content(text)
    msg.add_alternative(page, subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(user, password.replace(" ", ""))
        smtp.send_message(msg)


def write_site(site_dir: Path, page: str) -> None:
    Path(site_dir).mkdir(parents=True, exist_ok=True)
    (Path(site_dir) / "index.html").write_text(page, encoding="utf-8")
