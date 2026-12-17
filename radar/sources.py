"""One small parser per source type. sources.yaml picks which run; each returns a list of Items."""
from __future__ import annotations

import datetime as dt
import email.utils
import json
import os
import re
from pathlib import Path

from bs4 import BeautifulSoup
from defusedxml import ElementTree

from .models import Item, clean, find_date

GIVEAWAY_WORDS = re.compile(r"giveaway|give-away|giving away|sweepstakes|contest|raffle|\bwin\b|\bfree\b|freebie", re.I)


ROUNDUP_KEEP = re.compile(r"\bfree\b|freebies?|samples?|giveaway|give-away|giving away|sweepstakes|contest|raffle|instant win|\bwin\b", re.I)
ROUNDUP_DEAL = re.compile(r"[$¢]\s?\d|\d\s?[¢%]|\bbuy\s+(?:\w+\s+){1,3}get\b|\bbuy\s+\w+,\s+get\b|\bbogo\b|\bw/|\bwith (any |a |an |your )?(purchase|order)|"
                          r"free (shipping|delivery|returns)|\bpurchase\b|\boff\b|\broundup\b", re.I)
# Kinds of blog post the owner passed over when picking from the 2026-12-13 finds.
ROUNDUP_UNWANTED = re.compile(r"kindle|e-?books?|workshop|santa|craft class|\bevents?\b|ornament|petco|petsmart|blue buffalo|"
                              r"\bpup\b|lotion|e\.l\.f\.|lip (?:oil|gloss|balm)|moisturiz|cerave|mascara|parfum|perfume|fragrance|cologne|for (?:cats|dogs|pets)\b|photo deals|\bprints\b|apple tv|nintendo|hulu|free \d+-day trial|free trial|birthday freebies", re.I)
# Freebies you have to collect in a shop or restaurant (the owner dropped these 2026-12-14). A title that names a
# place after "at"/"from", or a shop or restaurant chain. Online shops and apps are let through.
IN_STORE = re.compile(r"\b(?:at|from|in) (?!Amazon|Apple TV|Epic|Steam|Google|Home\b|Checkout\b)(?:the )?[A-Z]|\bin[- ]stores?\b|"
                      r"(?i:\b(?:Casey|Moe\b|Yesway|Allsup|Kwik Trip|QuickChek|Murphy USA|Parker.s Kitchen|Krispy Kreme|Burger King|\bBK\b|Dutch Bros|"
                      r"Walgreens|Walmart|Target|CVS|Kroger|Albertsons|Safeway|Jewel-Osco|Natural Grocers|Aislemas|Wawa|Sheetz|"
                      r"7-Eleven|McDonald|Wendy|Chick-fil-A|Dunkin|Starbucks|Chipotle|Taco Bell|Office Depot|Lowe.s|Home Depot))")
PRIZE_DRAW = re.compile(r"giveaway|give-away|sweepstakes|contest|raffle|instant win|\bwin\b", re.I)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_rss(text: str, src: dict, today: dt.date) -> list[Item]:
    """RSS 2.0 or Atom. Keeps entries from the last 2 days whose title or summary has a giveaway word."""
    items = []
    for node in ElementTree.fromstring(text.encode("utf-8")).iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        f = {}
        for child in node:
            name = _local(child.tag)
            f.setdefault(name, child.attrib.get("href") if name == "link" and child.attrib.get("href") else (child.text or ""))
        when = f.get("pubdate") or f.get("published") or f.get("updated") or ""
        try:
            day = email.utils.parsedate_to_datetime(when).date() if "," in when else dt.date.fromisoformat(when[:10])
        except (ValueError, TypeError):
            day = today
        title, summary = clean(f.get("title", "")), clean(f.get("description") or f.get("summary") or f.get("content") or "")
        if (today - day).days > 2 or not GIVEAWAY_WORDS.search(f"{title} {summary}"):
            continue
        item = Item(found_via=src["name"], title=title, url=(f.get("link") or "").strip(), summary=summary[:600])
        if src.get("roundup"):                       # a blog post about an offer, not the offer's own page
            if not ROUNDUP_KEEP.search(title) or ROUNDUP_DEAL.search(title) or ROUNDUP_UNWANTED.search(title):
                continue                               # the title itself must say free or prize, and not be a priced deal
            item.unchecked = True
            item.type = "sweepstakes" if PRIZE_DRAW.search(title) else "sample"
            if item.type == "sample" and IN_STORE.search(title):
                continue
            item.how_to_enter = "Blog post about an offer: open it, follow its link to the offer and read the terms there yourself."
        items.append(item)
    return items


def parse_github_commits(text: str, src: dict, today: dt.date) -> list[Item]:
    """GitHub's REST API list of a repo's commits (a list of free tools): each recent "Add ..." commit is a lead."""
    items = []
    for c in json.loads(text):
        title = clean(c["commit"]["message"].splitlines()[0])
        day = dt.date.fromisoformat(c["commit"]["author"]["date"][:10])
        if (today - day).days > 2 or not re.search(src.get("only", "^add"), title, re.I):
            continue
        items.append(Item(found_via=src["name"], title=title, url=c.get("html_url", ""), type="sample", unchecked=True,
                          how_to_enter=src.get("how", "Open the link and read the details yourself.")))
    return items


def parse_cardboard_edison(text: str, src: dict, today: dt.date) -> list[Item]:
    """cardboardedison.com/contests: a linked bold title, then 'Host: / Deadline: / Prizes:' paragraphs."""
    items = []
    for a in BeautifulSoup(text, "html.parser").select("p > a[href]"):
        if not a.find("strong"):
            continue
        fields = {}
        for p in a.parent.find_next_siblings("p"):
            line = p.get_text(" ", strip=True)
            if not line or (p.find("a") and p.find("strong")):
                break
            if ":" in line:
                key, value = line.split(":", 1)
                fields[key.strip().lower()] = value.strip()
        if "host" not in fields and "deadline" not in fields:
            continue
        end = find_date(fields.get("deadline", ""), today)
        items.append(Item(
            found_via=src["name"], title=a.get_text(" ", strip=True), url=a["href"], type="skill contest",
            sponsor=fields.get("host", ""), prize=fields.get("prizes", ""), end_date=end.isoformat() if end else "",
            summary="; ".join(f"{k}: {v}" for k, v in fields.items() if k not in ("host", "deadline", "prizes")),
        ))
    return items


def parse_culturepass(text: str, src: dict, today: dt.date) -> list[Item]:
    """culturepass.nyc/branch-programs: an <h3> link per free program, then a 'date - time - place' line."""
    items = []
    for h3 in BeautifulSoup(text, "html.parser").select("h3"):
        a, where = h3.find("a", href=True), h3.find_next_sibling("p")
        if not a or not where:
            continue
        line = where.get_text(" ", strip=True)
        day = find_date(line, today)
        if not day:
            continue
        ages = ""
        for sib in h3.find_next_siblings():
            if sib.name in ("h2", "h3"):
                break
            m = re.search(r"Ages\s*:\s*([^.]+)", sib.get_text(" ", strip=True))
            if m:
                ages = m.group(1).strip()
        items.append(Item(
            found_via=src["name"], title=a.get_text(" ", strip=True), url=a["href"], type="culture pass",
            sponsor="Culture Pass", prize="Free program", start_date=day.isoformat(), end_date=day.isoformat(),
            summary=f"{line}. Ages: {ages or 'not stated'}", us_eligible="yes", ny_eligible="yes",
            minors_only=bool(ages) and not re.search(r"adult|all ages|everyone|18", ages, re.I),
        ))
    return items


def parse_bgg_geeklist(text: str, src: dict, today: dt.date) -> list[Item]:
    """BoardGameGeek XML API geeklist (for the monthly Games 4 GeekGold list). Not yet tried against the live
    API: it needs an approved application token (BGG_TOKEN)."""
    url = f"https://boardgamegeek.com/geeklist/{src.get('geeklist_id')}"
    items = []
    for node in ElementTree.fromstring(text.encode("utf-8")).iter("item"):
        body = clean(node.findtext("body") or "")
        items.append(Item(found_via=src["name"], title=f"{node.attrib.get('objectname', 'Game')} (GeekGold contest)",
                          url=f"{url}?itemid={node.attrib.get('id', '')}", summary=body[:600], sponsor="BoardGameGeek user",
                          prize=node.attrib.get("objectname", "")))
    return items


# the flair row under a post title ("US only", "[Facebook]", "Gleam | Repost"): the title ends there
FLAIR_LINE = re.compile(r"^(?:(?:us|usa|canada|uk|eu|worldwide)\s+only|\[[^\]]{2,25}\]|\w[\w ]{1,14}\s[|Il]\s(?:repost|new)\b.*)$", re.I)
DOMAIN_LINE = re.compile(r"^.{0,25}\b[\w-]+\.(com|net|org|io|co|me|gg|app|shop)\b.{0,5}$", re.I)


def lead_title(page_text: str) -> str:
    """The post title from OCR lines: the first line with a giveaway word, the line before it (unless that is a
    link's domain) and the lines after, up to about 140 characters. '' if no line has a giveaway word."""
    lines = [line.strip() for line in page_text.split("\n") if line.strip()]
    hit = next((i for i, line in enumerate(lines) if GIVEAWAY_WORDS.search(line) and not DOMAIN_LINE.match(line)), None)
    if hit is None:
        return ""
    begin = hit - 1 if hit and not DOMAIN_LINE.match(lines[hit - 1]) else hit
    title = ""
    for line in lines[begin:]:
        if DOMAIN_LINE.match(line) or FLAIR_LINE.match(line) or len(title) + len(line) > 140:
            break
        title = f"{title} {line}".strip()
    return title or lines[hit][:140]


def _lead_ended(text: str, today: dt.date) -> bool:
    """True when every M/D/Y date written in the post (r/giveaways puts the end date in the title) is in the past."""
    dates = []
    for m, d, y in re.findall(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)", text):
        try:
            dates.append(dt.date(int(y) + (2000 if len(y) == 2 else 0), int(m), int(d)))
        except ValueError:
            pass
    return bool(dates) and max(dates) < today


# in hobby subreddits "win" is everyday talk about games, so a lead there needs a clearer word
HOBBY_WORDS = re.compile(r"\b(giveaways?|give-aways?|contests?|sweepstakes?|raffles?|freebies?|free)\b", re.I)
GIVEAWAY_SUBS = {"freebies", "giveaways", "sweepstakes"}


def parse_phone_reddit(text: str, src: dict, today: dt.date) -> list[Item]:
    """The JSON the phone reader writes (local/phone_reddit.py): OCR of the feed, so every item is an unchecked lead."""
    posts = json.loads(text).get("subreddits", {}).get(src["sub"], [])
    items = []
    for post in posts:
        body, age = post.get("page_text") or post.get("feed_first_line") or "", (post.get("age") or "").strip()
        hobby = src["sub"].lower() not in GIVEAWAY_SUBS
        # in a hobby subreddit only the top of the post counts: text further down is often an ad the reader ran into
        title = lead_title("\n".join([ln for ln in body.split("\n") if ln.strip()][:3]) if hobby else body)
        if len(title) < 8 or (post.get("author") or "").startswith("r/") or "Community highlights" in body:
            continue                                                         # no giveaway word, or the subreddit's own header
        if age and not re.fullmatch(r"\d+\s*(m|h|min|hr)s?|1\s*d", age):   # older than about a day
            continue
        if hobby and not HOBBY_WORDS.search(title):
            continue
        if not hobby and (ROUNDUP_UNWANTED.search(title) or not PRIZE_DRAW.search(title) and IN_STORE.search(title)):   # a freebie to collect in a shop
            continue
        if _lead_ended(body, today):                                         # the title carries an end date that has passed
            continue
        items.append(Item(found_via=src["name"], title=title, url=f"https://www.reddit.com/r/{src['sub']}/new/",
                          summary=clean(body)[:300], unchecked=True))
    return items


# Sites that list other people's giveaways. Exa results from them are skipped: only a sponsor's own page is kept.
LISTING_SITES = re.compile(r"sweepsadvantage|sweepsatlas|gleamfinder|gleamgiveaways|giveaway\.ninja|online-sweepstakes|"
                           r"sweetiessweeps|contestgirl|giveawayfrenzy|infinitesweeps", re.I)
EXA_END = re.compile(r"\b(ends?|ending|closes?|deadline|through|until)\b[^.]{0,60}", re.I)


def exa_saved(src: dict, data_dir: Path, today: dt.date) -> str | None:
    """Results a scheduled Claude task saved this morning (or yesterday, if today's run is late) through the owner's
    Exa connector: exa/<date>.json, {"<source name>": [{"title", "url", "highlights": [..]}, ..], ..}."""
    for day in (today, today - dt.timedelta(days=1)):
        path = Path(data_dir) / "exa" / f"{day.isoformat()}.json"
        if path.exists():
            return json.dumps({"results": json.loads(path.read_text(encoding="utf-8-sig")).get(src["name"], [])})
    return None


def exa_search(src: dict, key: str, data_dir: Path, today: dt.date) -> str:
    """One Exa web search (official API, https://docs.exa.ai/reference/search). Asked once a day per source, then kept on disk."""
    import requests

    cache = Path(data_dir) / "cache" / "exa" / f"{today.isoformat()}-{re.sub(r'[^a-z0-9]+', '-', src['name'].lower())}.json"
    if cache.exists():
        return cache.read_text(encoding="utf-8")
    body = {"query": f"{src['query']} Open in {today:%B %Y}.", "numResults": int(src.get("results", 10)), "type": "auto",
            "contents": {"highlights": True}}
    r = requests.post("https://api.exa.ai/search", json=body, headers={"x-api-key": key}, timeout=60)
    r.raise_for_status()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(r.text, encoding="utf-8")
    return r.text


def parse_exa(text: str, src: dict, today: dt.date) -> list[Item]:
    """Exa search results. Keeps a sponsor's own giveaway page that does not already say it has ended."""
    items = []
    for r in json.loads(text).get("results", []):
        title, url = clean(r.get("title") or ""), (r.get("url") or "").strip()
        summary = clean(" ".join(r.get("highlights") or []) or r.get("text") or "")
        if not url or LISTING_SITES.search(url) or not PRIZE_DRAW.search(f"{title} {summary}"):
            continue
        ends = [d for d in (find_date(m.group(0), today) for m in EXA_END.finditer(summary)) if d]
        if ends and max(ends) < today:                 # every end date the page gives has passed
            continue
        items.append(Item(found_via=src["name"], title=title[:140], url=url, summary=summary[:600],
                          end_date=max(ends).isoformat() if ends else ""))
    return items


PARSERS = {"exa": parse_exa, "rss": parse_rss, "github_commits": parse_github_commits, "cardboard_edison": parse_cardboard_edison, "culturepass": parse_culturepass,
           "bgg_geeklist": parse_bgg_geeklist, "phone_reddit": parse_phone_reddit}


def collect(sources: list[dict], fetcher, data_dir: Path, today: dt.date) -> tuple[list[Item], list[str]]:
    """Run every enabled source. A source that fails is reported and skipped; the others still run."""
    items, notes = [], []
    for src in sources:
        if not src.get("enabled", True):
            continue
        kind = src.get("type")
        try:
            if kind == "phone_reddit":
                path = Path(data_dir) / "reddit" / f"{today.isoformat()}.json"
                text = path.read_text(encoding="utf-8") if path.exists() else None
                note = f"No phone Reddit reading for {today.isoformat()}, so no Reddit leads today"
                if text is None and note not in notes:
                    notes.append(note)
            elif kind == "bgg_geeklist":
                token = os.environ.get("BGG_TOKEN")
                text = fetcher.get(f"https://boardgamegeek.com/xmlapi/geeklist/{src['geeklist_id']}",
                                   headers={"Authorization": f"Bearer {token}"}) if token else None
                if not token:
                    notes.append(f"{src['name']}: BGG_TOKEN not set")
            elif kind == "exa":
                key = os.environ.get("EXA_API_KEY")
                text = exa_saved(src, Path(data_dir), today) or (exa_search(src, key, Path(data_dir), today) if key else None)
                note = "No Exa results today: the morning Claude task did not save any"
                if text is None and note not in notes:
                    notes.append(note)
            else:
                text = fetcher.get(src["url"])
            if text is None:
                continue
            found = PARSERS[kind](text, src, today)
            for it in found:
                it.odds_tier = src.get("odds", "guaranteed" if it.type == "culture pass" else it.odds_tier)
                if src.get("roundup") and it.type == "sweepstakes":
                    it.odds_tier = "long shot"         # blogs mostly list big national draws
            items += found
            if not found and kind not in ("phone_reddit", "rss", "exa"):
                notes.append(f"{src['name']}: page read but nothing parsed (layout may have changed)")
        except Exception as e:  # noqa: BLE001 - one broken source must not stop the digest
            notes.append(f"{src.get('name', kind)}: {type(e).__name__}: {e}")
    return items, notes
