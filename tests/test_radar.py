"""Tests for the parsers, the rules patterns, the scam flags, the scorer, the tracker and the digest."""
import datetime as dt
from pathlib import Path

import pytest
import yaml

from radar import digest, rules, scam, score, sources, tracker
from radar.fetch import crawl_delay, robots_allows, robots_rules
from radar.models import Item, find_date

FIX = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parent.parent
TODAY = dt.date(2026, 12, 12)
PROFILE = yaml.safe_load((ROOT / "profile.yaml").read_text(encoding="utf-8"))


def read(name):
    return (FIX / name).read_text(encoding="utf-8")


# ---- dates -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Deadline: December 31", dt.date(2026, 12, 31)),
    ("January 11, 2027", dt.date(2027, 1, 11)),
    ("12/3/2026 - 4:00pm - QPL Flushing", dt.date(2026, 12, 3)),
    ("ends Jan 5", dt.date(2027, 1, 5)),              # no year: the next one
    ("closes 2026-12-28 at noon", dt.date(2026, 12, 28)),
    ("no date here", None),
])
def test_find_date(text, expected):
    assert find_date(text, TODAY) == expected


# ---- parsers -----------------------------------------------------------------------------------------------

def test_cardboard_edison():
    items = sources.parse_cardboard_edison(read("cardboard_edison.html"), {"name": "cardboard-edison"}, TODAY)
    assert len(items) == 5
    first = items[0]
    assert first.title.startswith("November / December 2026 Bi-Monthly 24 Hour Design Challenge")
    assert first.url.startswith("https://boardgamegeek.com/thread/")
    assert (first.sponsor, first.end_date, first.prize, first.type) == ("BoardGameGeek", "2026-12-31", "GeekGold", "skill contest")
    assert items[3].sponsor == "Postmark Games" and items[3].end_date == "2027-01-11"


def test_culturepass():
    items = sources.parse_culturepass(read("culturepass.html"), {"name": "culture-pass"}, TODAY)
    assert len(items) == 4
    first = items[0]
    assert first.title == "Celebrate Light: Lantern Making & Dance!"
    assert first.end_date == "2026-12-03" and first.type == "culture pass" and first.ny_eligible == "yes"
    assert first.minors_only is True                      # "Ages: Teens"
    assert "Flushing" in first.summary


def test_rss_keeps_recent_giveaways_only():
    items = sources.parse_rss(read("feed.xml"), {"name": "sample"}, TODAY)
    assert [i.title for i in items] == ["Win a Cascadia board game bundle"]
    assert items[0].url == "https://games.example.com/giveaway" and "<" not in items[0].summary


def test_phone_reddit_leads():
    items = sources.parse_phone_reddit(read("reddit.json"), {"name": "r/elegoo", "sub": "elegoo"}, TODAY)
    assert [i.title for i in items] == [
        "[Giveaway] Winning a Centauri Carbon, 5 rolls of PLA Comment rules inside",
        "FREE printer giveaway, DM me on Telegram to claim",
    ]                           # header, help post, the 6-day-old post and the bare "Win a ..." (hobby subreddit) are out
    assert sources.lead_title("You already ask your AI everything.\nly \u00b7 sweepwidget.com\nWin a $250 Amazon Gift Card {US}") == \
        "Win a $250 Amazon Gift Card {US}"                  # the ad text and the link's domain line are left out
    assert all(i.unchecked and i.url.endswith("/r/elegoo/new/") for i in items)
    assert items[0].id != items[1].id
    assert "off-platform contact" in scam.flags(items[1])


def test_bgg_geeklist():
    items = sources.parse_bgg_geeklist(read("geeklist.xml"), {"name": "g4gg", "geeklist_id": 999}, TODAY)
    assert items[0].title.startswith("Terraforming Mars") and "itemid=111" in items[0].url


def test_collect_reports_missing_phone_reading(tmp_path):
    items, notes = sources.collect([{"name": "r/elegoo", "type": "phone_reddit", "sub": "elegoo"}], None, tmp_path, TODAY)
    assert items == [] and "No phone Reddit reading" in notes[0]


# ---- robots.txt --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path,ok", [
    ("/thread/3796570/some-contest", True),
    ("/contest/some-sponsor", False),
    ("/contests", False),
    ("/geeklist/123/item/456", False),
    ("/thread/1/article/2", False),
    ("/boardgame/167791/terraforming-mars", True),
])
def test_robots_bgg(path, ok):
    r = robots_rules(read("robots_bgg.txt"))
    assert robots_allows(r, path) is ok
    assert crawl_delay(r) == 5


def test_robots_disallow_all_and_own_group():
    assert robots_allows(robots_rules("User-agent: *\nDisallow: /"), "/r/freebies/new/.rss") is False
    own = robots_rules("User-agent: *\nDisallow: /\n\nUser-agent: FreebieRadar\nAllow: /feed")
    assert robots_allows(own, "/feed") is True


# ---- rules -------------------------------------------------------------------------------------------------

def test_find_rules_url():
    assert rules.find_rules_url(read("rules.html"), "https://maker.example.com/giveaway") == "https://maker.example.com/official-rules"
    assert rules.find_rules_url("<a href='/about'>About</a>", "https://x.example.com/") == ""


def test_extract_regex_full_rules():
    facts = rules.extract_regex(rules.clean(read("rules.html")), TODAY)
    assert facts["ny_eligible"] == "yes" and facts["us_eligible"] == "yes"
    assert facts["purchase_required"] == "no" and facts["automation_ban"] == "yes"
    assert facts["entry_frequency"] == "daily" and facts["est_fmv_usd"] == 299.0
    assert facts["end_date"] == "2026-12-28" and facts["sponsor"] == "Example Maker Co"
    assert "minors_only" not in facts


def test_extract_regex_void_in_ny():
    facts = rules.extract_regex(rules.clean(read("rules_void_ny.html")), TODAY)
    assert facts["ny_eligible"] == "no" and facts["entry_frequency"] == "once" and facts["end_date"] == "2027-01-05"


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.notes, self.asked = pages, [], []

    def get(self, url, ttl_hours=0, headers=None):
        self.asked.append(url)
        return self.pages.get(url)


def test_enrich_reads_rules_once_and_caches(tmp_path):
    pages = {"https://maker.example.com/giveaway": read("rules.html"), "https://maker.example.com/official-rules": read("rules.html")}
    fetcher = FakeFetcher(pages)
    item = Item(found_via="sample", title="Holiday Printer Giveaway", url="https://maker.example.com/giveaway")
    rules.enrich(item, fetcher, tmp_path, TODAY, use_llm=False)
    assert item.rules_checked and item.rules_url.endswith("/official-rules") and item.entry_frequency == "daily"
    again = Item(found_via="sample", title="Holiday Printer Giveaway", url="https://maker.example.com/giveaway")
    rules.enrich(again, fetcher, tmp_path, TODAY, use_llm=False)
    assert len(fetcher.asked) == 2 and again.est_fmv_usd == 299.0     # second time came from the cache


def test_enrich_leaves_unreadable_pages_unchecked(tmp_path):
    item = Item(found_via="sample", title="Blocked", url="https://blocked.example.com/x")
    rules.enrich(item, FakeFetcher({}), tmp_path, TODAY, use_llm=False)
    assert item.rules_checked is False and scam.flags(item) == []


# ---- scam flags --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,flag", [
    ("You won! Pay a $4.99 shipping fee to claim your prize", "pay to claim"),
    ("Small processing fee applies before release", "pay to claim"),
    ("Winner must buy a $50 gift card to verify", "odd payment method"),
    ("I'll send $100 by CashApp to one commenter", "odd payment method"),
    ("Send your bank account and SSN to receive the prize", "asks for bank or SSN"),
    ("DM me on Telegram to claim", "off-platform contact"),
    ("Free + shipping: just pay shipping", "free plus shipping"),
])
def test_scam_text_flags(text, flag):
    assert flag in scam.flags(Item(found_via="x", title=text))


@pytest.mark.parametrize("text", [
    "Win a $50 Amazon gift card",
    "Giveaway: 5 rolls of PLA filament, free shipping in the US",
    "Free sample of cold brew at participating stores",
])
def test_scam_flags_leave_normal_offers_alone(text):
    assert scam.flags(Item(found_via="x", title=text)) == []


def test_scam_no_rules_and_opaque_links():
    read_but_no_rules = Item(found_via="x", title="Win a TV", url="https://a.example.com/win", rules_checked=True)
    assert "no official rules" in scam.flags(read_but_no_rules)
    contest = Item(found_via="x", title="Design jam", url="https://a.example.com/jam", type="skill contest", rules_checked=True)
    assert scam.flags(contest) == []
    assert "unverifiable sponsor link" in scam.flags(Item(found_via="x", title="Win", url="https://bit.ly/abc"))


def test_verify_sponsor():
    same_site = Item(found_via="x", title="t", url="https://shop.example.com/win", rules_url="https://example.com/rules")
    assert scam.verify_sponsor(same_site) == "yes"
    elsewhere = Item(found_via="x", title="t", url="https://blog.example.org/win", rules_url="https://other.example.net/rules", sponsor="Acme")
    assert scam.verify_sponsor(elsewhere) == "unknown"


# ---- eligibility and score ---------------------------------------------------------------------------------

def test_ineligible():
    assert score.ineligible(Item(found_via="x", title="Win", ny_eligible="no"), PROFILE, TODAY) == "void in New York"
    assert score.ineligible(Item(found_via="x", title="Win", us_eligible="no"), PROFILE, TODAY) == "not open to US residents"
    assert score.ineligible(Item(found_via="x", title="Teen night", minors_only=True), PROFILE, TODAY) == "under-18 only"
    assert score.ineligible(Item(found_via="x", title="Win", end_date="2026-12-01"), PROFILE, TODAY) == "already ended"
    assert "excluded topic" in score.ineligible(Item(found_via="x", title="MTG booster box giveaway"), PROFILE, TODAY)
    assert score.ineligible(Item(found_via="x", title="Makerworld points boost"), PROFILE, TODAY)
    assert score.ineligible(Item(found_via="x", title="Win a board game", end_date="2026-12-12"), PROFILE, TODAY) is None


def test_categories_follow_priority_and_word_edges():
    assert score.categorize(Item(found_via="x", title="Terraforming Mars giveaway"), PROFILE)[0] == "board games"
    assert score.categorize(Item(found_via="x", title="Win 5 rolls of PLA"), PROFILE)[0] == "3d printing"
    assert score.categorize(Item(found_via="x", title="A place to play and win cash"), PROFILE)[0] == "other"   # not "pla"
    assert score.categorize(Item(found_via="r/anime", title="Figure giveaway"), PROFILE)[0] == "anime"


def test_niche_beats_national():
    niche = Item(found_via="x", title="Board game giveaway from a small publisher", odds_tier="niche", est_fmv_usd=60)
    national = Item(found_via="x", title="Win a $25,000 dream kitchen sweepstakes", odds_tier="medium", est_fmv_usd=25000)
    assert score.score(niche, PROFILE) == 5
    assert score.score(national, PROFILE) <= 2 and national.odds_tier == "long shot"


def test_effort_lowers_score():
    easy = Item(found_via="x", title="Elegoo filament giveaway", odds_tier="niche")
    hard = Item(found_via="x", title="Elegoo filament giveaway", odds_tier="niche", purchase_required="yes", social_required="yes")
    design = Item(found_via="x", title="Board game design contest", odds_tier="niche", type="skill contest")
    lead = Item(found_via="r/elegoo", title="Elegoo filament giveaway", odds_tier="niche", unchecked=True)
    assert score.score(easy, PROFILE) > score.score(hard, PROFILE)
    assert score.score(design, PROFILE) <= 3
    assert score.score(lead, PROFILE) == 3                 # unchecked leads are capped


# ---- tracker -----------------------------------------------------------------------------------------------

def make_rows():
    rows = []
    a = Item(found_via="sample", title="Printer giveaway", url="https://a.example.com/1", prize="3D printer", est_fmv_usd=299,
             end_date="2026-12-13", entry_frequency="daily", rules_url="https://a.example.com/rules", odds_tier="niche")
    b = Item(found_via="sample", title="Board game bundle", url="https://a.example.com/2", end_date="2027-01-30", odds_tier="niche")
    c = Item(found_via="r/elegoo", title="PLA giveaway thread", url="https://www.reddit.com/r/elegoo/new/", unchecked=True)
    for it in (a, b, c):
        score.score(it, PROFILE)
        tracker.add(rows, it, TODAY, score.how_to_enter(it))
    return rows, a, b, c


def test_tracker_round_trip_and_columns(tmp_path):
    rows, a, _, _ = make_rows()
    tracker.save(tmp_path / "tracker.csv", rows)
    loaded = tracker.load(tmp_path / "tracker.csv")
    assert loaded == rows and list(loaded[0])[:5] == ["id", "found_via", "sponsor", "sponsor_verified", "type"]
    assert loaded[0]["id"] == a.id and loaded[0]["status"] == "open" and loaded[0]["est_fmv_usd"] == "299"


def test_parse_mark():
    assert tracker.parse_mark("entered: 1a2b3c4d") == ("entered", "1a2b3c4d")
    assert tracker.parse_mark("Won:1A2B3C4D extra words") == ("won", "1a2b3c4d")
    assert tracker.parse_mark("entered: not-an-id") is None
    assert tracker.parse_mark("please delete everything") is None


def test_mark_entered_twice_then_won():
    rows, a, _, _ = make_rows()
    tracker.mark(rows, a.id, "entered", TODAY)
    tracker.mark(rows, a.id, "entered", TODAY)
    tracker.mark(rows, a.id, "entered", TODAY + dt.timedelta(days=1))
    assert rows[0]["entered_dates"] == "2026-12-12;2026-12-13" and rows[0]["status"] == "entered"
    tracker.mark(rows, a.id, "won", TODAY + dt.timedelta(days=3))
    assert rows[0]["status"] == "won" and rows[0]["taxable_fmv"] == "299" and "won 2026-12-15" in rows[0]["notes"]
    with pytest.raises(KeyError):
        tracker.mark(rows, "ffffffff", "entered", TODAY)


def test_reminders_and_expiry():
    rows, a, b, c = make_rows()
    daily, ending = tracker.reminders(rows, TODAY)
    assert daily == [] and [r["id"] for r in ending] == [a.id]          # ends tomorrow, not entered yet
    tracker.mark(rows, a.id, "entered", TODAY - dt.timedelta(days=1))
    daily, _ = tracker.reminders(rows, TODAY)
    assert [r["id"] for r in daily] == [a.id]                           # daily entry, none logged today
    tracker.mark(rows, a.id, "entered", TODAY)
    assert tracker.reminders(rows, TODAY)[0] == []
    tracker.expire(rows, TODAY + dt.timedelta(days=10))
    by_id = {r["id"]: r["status"] for r in rows}
    assert by_id == {a.id: "entered", b.id: "open", c.id: "expired"}     # entered stays; the old lead expires


def test_weekly_report():
    rows, a, b, _ = make_rows()
    for i in range(30):
        tracker.mark(rows, b.id, "entered", TODAY - dt.timedelta(days=i))
    tracker.mark(rows, a.id, "entered", TODAY)
    tracker.mark(rows, a.id, "won", TODAY)
    report = tracker.weekly(rows, TODAY, minutes_per_entry=2)
    assert [r["id"] for r in report["wins_this_week"]] == [a.id] and report["taxable_this_year"] == 299
    assert report["by_category"]["3d printing"]["usd_per_hour"] == 8970.0     # one 2-minute entry, $299
    assert report["by_category"]["board games"] == {"entries": 30, "won_usd": 0.0, "hours": 1.0, "usd_per_hour": 0.0}


# ---- digest ------------------------------------------------------------------------------------------------

def test_digest_contents_and_escaping():
    rows, a, b, c = make_rows()
    rows[1]["title"] = rows[1]["prize"] = "Bundle <script>alert(1)</script>"
    subject, text, page = digest.build(
        rows, TODAY, repo="someone/freebie-radar-data", reminders=tracker.reminders(rows, TODAY),
        evergreen=[{"name": "Daily thing", "url": "https://e.example.com", "when": "daily", "note": "look"},
                   {"name": "Sunday thing", "when": "sun"}],
        weekly=tracker.weekly(rows, TODAY), notes=["skipped (robots.txt): https://x.example.com"], dropped={"void in New York": 2})
    assert subject == "Freebie Radar 2026-12-12: 2 picks, 1 reminders"
    assert "1. Printer giveaway (new)" in text and "prize: 3D printer · $299 · odds: niche · ends 2026-12-13" in text
    assert "rules: https://a.example.com/rules" in text and "rules: not found" in text
    assert f"https://github.com/someone/freebie-radar-data/issues/new?title=entered%3A%20{a.id}" in text
    assert "REDDIT LEADS" in text and "PLA giveaway thread" in text
    assert "Daily thing" in text and "Sunday thing" not in text            # 2026-12-12 is a Saturday
    assert "Dropped today: 2 void in New York" in text and "1099-MISC" in text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert 'name="viewport"' in page and "Mark entered" in page


def test_digest_without_repo_has_no_mark_links():
    rows, *_ = make_rows()
    _, text, page = digest.build(rows, TODAY)
    assert "mark entered" not in text and "Mark entered" not in page


def test_top_list_caps_one_type():
    rows = []
    for i in range(8):
        it = Item(found_via="culture-pass", title=f"Program {i}", url=f"https://c.example.com/{i}", type="culture pass",
                  odds_tier="guaranteed", summary="Manhattan")
        score.score(it, PROFILE)
        tracker.add(rows, it, TODAY, "go")
    assert len(digest.pick_top(rows)) == 4


def test_phone_reddit_drops_leads_whose_end_date_passed():
    from radar.sources import _lead_ended
    today = dt.date(2026, 12, 13)
    assert _lead_ended("Win a tablet giveaway (9/8/25) {WW}", today)
    assert _lead_ended("Win an ebike (09/30/2025) {WW} Gleam", today)
    assert not _lead_ended("Win a printer giveaway (12/31/2026) {US}", today)
    assert not _lead_ended("Win a printer giveaway, no date", today)


def _phone_posts(sub):
    import json
    from radar import phonefeed
    screens = json.loads((FIX / "phone_screens.json").read_text(encoding="utf-8"))[sub]
    return phonefeed.split_posts(phonefeed.feed_lines(screens), sub)


def test_phonefeed_reads_author_age_and_title():
    posts = _phone_posts("3Dprinting")
    assert [(p["author"], p["age"]) for p in posts[:2]] == [("zevelia", "24m"), ("lucasgamer5521", "26m")]
    assert posts[0]["feed_first_line"].startswith("We made our own sound cube")


def test_phonefeed_reads_year_old_posts_as_1y_and_skips_header_and_ads():
    posts = _phone_posts("giveaways")
    assert posts and all(p["age"] == "1y" for p in posts)
    text = " ".join(p["page_text"] for p in posts)
    assert "Sweepers" not in text and "Meta" not in text and "Product" not in text


def test_phonefeed_header_does_not_match_title_lines():
    from radar.phonefeed import HEADER
    assert HEADER.match("zevelia \ufffd 24m") and HEADER.match("e TranceLifeUS ly \u2022 gleam.io")
    assert not HEADER.match("Got 3d printer for christmas") and not HEADER.match("Giveaway: 5 Winners - Snapmaker")


def test_phone_reddit_keeps_only_posts_from_the_last_day():
    import json
    old = {"subreddits": {"giveaways": [{"author": "a", "age": "1y", "page_text": "Win a tablet giveaway"},
                                        {"author": "b", "age": "3h", "page_text": "Win a printer giveaway"}]}}
    items = sources.parse_phone_reddit(json.dumps(old), {"name": "r/giveaways", "sub": "giveaways"}, dt.date(2026, 12, 13))
    assert [i.title for i in items] == ["Win a printer giveaway"]


def test_lead_title_stops_at_the_flair_row():
    body = "Free Chef Boyardee Skillet at Jewel-Osco\nUS only\nBoyardee\nSKILLET FREE\nOffer details"
    assert sources.lead_title(body) == "Free Chef Boyardee Skillet at Jewel-Osco"
    assert sources.lead_title("August Samsung Galaxy Tablet\nGiveaway (9/8/26) {WW}\nKingSumo I Repost\njam1974") == \
        "August Samsung Galaxy Tablet Giveaway (9/8/26) {WW}"


def test_phone_reddit_hobby_subs_need_more_than_the_word_win():
    import json
    data = {"subreddits": {"boardgames": [{"author": "a", "age": "2h", "page_text": "My opponent predicted I would win the race"},
                                          {"author": "b", "age": "2h", "page_text": "Giveaway: win a copy of Rising Sun"}]}}
    items = sources.parse_phone_reddit(json.dumps(data), {"name": "r/boardgames", "sub": "boardgames"}, dt.date(2026, 12, 13))
    assert [i.title for i in items] == ["Giveaway: win a copy of Rising Sun"]


def test_roundup_feed_posts_are_unchecked_leads_with_a_link():
    src = {"name": "sample", "roundup": True}
    items = sources.parse_rss(read("feed.xml"), src, TODAY)
    assert len(items) == 1 and items[0].unchecked and items[0].type == "sweepstakes"
    assert items[0].url == "https://games.example.com/giveaway" and "Blog post" in items[0].how_to_enter
    assert score.how_to_enter(items[0]) == items[0].how_to_enter and score.score(items[0], PROFILE) <= 3


def test_digest_lists_blog_posts_apart_from_reddit_leads(tmp_path):
    rows = []
    blog = Item(found_via="freebie-shark", title="Free coffee sample", url="https://blog.example.com/coffee", unchecked=True, type="sample")
    lead = Item(found_via="r/freebies", title="Free chips in the app", url="https://www.reddit.com/r/freebies/new/", unchecked=True)
    for it in (blog, lead):
        score.score(it, PROFILE)
        tracker.add(rows, it, TODAY, score.how_to_enter(it))
    _, text, _ = digest.build(rows, TODAY)
    assert text.index("REDDIT LEADS") < text.index("Free chips") < text.index("FREEBIES FROM BLOGS") < text.index("Free coffee sample")


def test_roundup_feed_skips_priced_deals():
    feed = ("<rss><channel>"
            "<item><title>Amazon: Snack Mix - Only $4.39</title><link>https://b.example.com/1</link><description>free shipping</description></item>"
            "<item><title>Free sample of hand cream</title><link>https://b.example.com/2</link><description>x</description></item>"
            "</channel></rss>")
    items = sources.parse_rss(feed, {"name": "blog", "roundup": True}, TODAY)
    assert [(i.title, i.type) for i in items] == [("Free sample of hand cream", "sample")]


def test_roundup_feed_needs_a_freebie_word_in_the_title():
    def one(title):
        feed = f"<rss><channel><item><title>{title}</title><link>https://b.example.com/1</link><description>free stuff</description></item></channel></rss>"
        return len(sources.parse_rss(feed, {"name": "blog", "roundup": True}, TODAY))
    assert one("FREE Coffee Sample by Mail on December 18th") == 1 and one("Brand Holiday Sweepstakes (3 Winners)") == 1
    assert one("Target Deal of the Day") == 0 and one("Buy 1 Get 1 FREE Sunglasses") == 0
    assert one("Daily Roundup: Best Freebies and Sweepstakes") == 0 and one("Quay sunglasses 40% Off plus free gift") == 0


def test_github_commits_keeps_only_recent_add_commits():
    import json
    day = TODAY.isoformat() + "T01:00:00Z"
    commits = [{"html_url": "https://g.example.com/1", "commit": {"message": "Merge pull request #1 from a/b\n\nAdd x", "author": {"date": day}}},
               {"html_url": "https://g.example.com/2", "commit": {"message": "Add Mapricot to geocoding services list", "author": {"date": day}}},
               {"html_url": "https://g.example.com/3", "commit": {"message": "Add Oldtool", "author": {"date": "2026-01-01T00:00:00Z"}}}]
    src = yaml.safe_load((ROOT / "sources.yaml").read_text(encoding="utf-8"))["sources"]
    src = next(s for s in src if s["name"] == "developer-free-tiers")
    items = sources.parse_github_commits(json.dumps(commits), src, TODAY)
    assert [i.title for i in items] == ["Add Mapricot to geocoding services list"]
    assert items[0].unchecked and items[0].url == "https://g.example.com/2" and "free tier" in items[0].how_to_enter


def test_phone_reddit_hobby_sub_ignores_ad_text_below_the_post():
    import json
    body = "Error 1264 When Using Centauri 2\nQuestion\nI submitted this to Elegoo support\nand order your PC for Christmas delivery. Plus, get financing & free shipping."
    data = {"subreddits": {"elegoo": [{"author": "a", "age": "48m", "page_text": body}]}}
    assert sources.parse_phone_reddit(json.dumps(data), {"name": "r/elegoo", "sub": "elegoo"}, TODAY) == []


def test_digest_gives_blog_sweepstakes_their_own_section():
    rows = []
    sample = Item(found_via="freebie-shark", title="Free coffee sample", url="https://blog.example.com/coffee", unchecked=True, type="sample")
    draw = Item(found_via="freebie-shark", title="Snack Sweepstakes (50 Winners)", url="https://blog.example.com/snack", unchecked=True, type="sweepstakes")
    for it in (draw, sample):
        score.score(it, PROFILE)
        tracker.add(rows, it, TODAY, score.how_to_enter(it))
    _, text, _ = digest.build(rows, TODAY)
    assert text.index("FREEBIES FROM BLOGS") < text.index("Free coffee sample") < text.index("SWEEPSTAKES FROM BLOGS") < text.index("Snack Sweepstakes")


def test_roundup_skips_kinds_the_owner_passed_over():
    from radar.sources import ROUNDUP_UNWANTED
    for title in ("78 FREE Kindle eBook Downloads", "FREE Winter Play Lodge Workshop at Lowe's", "Free Santa Photos at Petsmart",
                  "FREE Vaseline Comfort Body Lotion at Target", "Michaels Has Free Craft Classes", "Possible FREE Blue Buffalo Bits"):
        assert ROUNDUP_UNWANTED.search(title), title
    for title in ("FREE Krispy Kreme Doughnut on December 18th", "Tostitos Instant Win Game (10,001 Winners)",
                  "Game Show Network 25 Days of Christmas Instant Win Sweepstakes", "Score 500 Free Dell Rewards Points This Week!",
                  "Apply to Score a FREE Shark StainForce Spot & Stain Cleaner", "QuickChek 31 Days of Freebies"):
        assert not ROUNDUP_UNWANTED.search(title), title


def test_fetcher_judges_cache_age_by_its_own_record_not_file_dates(tmp_path):
    import hashlib
    from radar.fetch import Fetcher

    class Reply:
        status_code, encoding = 200, "utf-8"
        def __init__(self, body): self.text, self.raw = body, self
        def read(self, n, decode_content=True): return self.text.encode()

    class Session:
        headers, calls = {}, 0
        def get(self, url, **kw):
            if url.endswith("/robots.txt"):
                return Reply("")
            Session.calls += 1
            return Reply("new feed")

    url = "https://blog.example.com/feed"
    f = Fetcher(tmp_path, min_delay=0)
    f._session = Session()
    (tmp_path / (hashlib.sha1(url.encode()).hexdigest() + ".txt")).write_text("old feed", encoding="utf-8")   # fresh file date, as after a git checkout
    assert f.get(url) == "new feed" and Session.calls == 1
    again = Fetcher(tmp_path, min_delay=0)
    again._session = Session()
    assert again.get(url) == "new feed" and Session.calls == 1      # recorded as just fetched: served from cache


def test_in_store_freebies_are_recognised():
    from radar.sources import IN_STORE
    for title in ("FREE Kinder Chocolate 4 Bars at Walmart", "FREE Snoopy Beanie from Burger King (December 14)",
                  "24 Days of Casey's Rewards - FREE Sour Patch!", "FREE Krispy Kreme Doughnut on National Ugly Sweater Day",
                  "QuickChek 31 Days of Freebies - FREE Item Every Day in December"):
        assert IN_STORE.search(title), title
    for title in ("FREE Hi-Chew Item Drops Today December 13 at 2:30PM (12 Days of Chewmas)", "Score 500 Free Dell Rewards Points This Week!",
                  "Apply to Score a FREE Shark StainForce Spot & Stain Cleaner", "2 FREE Tickets to See Zero A.D.: The Birth of Christ"):
        assert not IN_STORE.search(title), title


def test_roundup_feed_drops_in_store_freebies_but_keeps_sweepstakes(tmp_path):
    feed = ('<rss><channel>'
            '<item><title>FREE Duracell Batteries at Office Depot</title><link>https://b.example.com/1</link></item>'
            '<item><title>Taco Bell Nacho Fries for Life Sweepstakes</title><link>https://b.example.com/2</link></item>'
            '<item><title>Free coffee sample by mail</title><link>https://b.example.com/3</link></item>'
            '</channel></rss>')
    items = sources.parse_rss(feed, {"name": "blog", "roundup": True}, TODAY)
    assert [i.title for i in items] == ["Taco Bell Nacho Fries for Life Sweepstakes", "Free coffee sample by mail"]


# ---- Exa search --------------------------------------------------------------------------------------------

EXA_JSON = """{"results": [
 {"title": "Monthly 3D Printer Giveaway | MatterHackers", "url": "https://www.matterhackers.com/articles/monthly-3d-printer-giveaway",
  "highlights": ["Win a Bambu Lab A1 Mini 3D printer. The Sweepstakes ends on December 31, 2026 at 11:59 PM Pacific Time."]},
 {"title": "RWBY Ultimate Holiday Giveaway", "url": "https://shop.example.com/rwby",
  "highlights": ["The giveaway starts on 11/25/2026 and ends on 12/9/2026!"]},
 {"title": "QIDI Tech Christmas Giveaway - 7 Winners", "url": "https://www.sweepsadvantage.com/qidi", "highlights": ["Enter to win."]},
 {"title": "Best 3D printers of 2026", "url": "https://example.com/review", "highlights": ["We tested twelve printers."]}
]}"""


def test_exa_keeps_open_sponsor_pages_only():
    found = sources.parse_exa(EXA_JSON, {"name": "exa-3d-printing"}, dt.date(2026, 12, 15))
    assert [i.url for i in found] == ["https://www.matterhackers.com/articles/monthly-3d-printer-giveaway"]
    assert not found[0].unchecked and found[0].found_via == "exa-3d-printing"
    assert found[0].end_date == "2026-12-31"


def test_exa_source_is_skipped_with_a_note_when_no_key(tmp_path, monkeypatch):
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    src = [{"name": "exa-a", "type": "exa", "query": "q"}, {"name": "exa-b", "type": "exa", "query": "q"}]
    items, notes = sources.collect(src, None, tmp_path, TODAY)
    assert items == [] and notes == ["No Exa results today: the morning Claude task did not save any"]


def test_exa_search_is_asked_once_a_day(tmp_path):
    cache = tmp_path / "cache" / "exa"
    cache.mkdir(parents=True)
    (cache / f"{TODAY.isoformat()}-exa-a.json").write_text(EXA_JSON, encoding="utf-8")
    assert sources.exa_search({"name": "exa-a", "query": "q"}, "no-key-needed", tmp_path, TODAY) == EXA_JSON


def test_beauty_samples_and_more_chains_are_skipped():
    for title in ("FREE e.l.f. Glow Reviver Lip Oil Glimmer Sample", "FREE CeraVe Moisturizing Cream Sample",
                  "Possible Free Macy's Fragrance Sample Box", "FREE KONG Toy for Cats or Dogs!"):
        assert sources.ROUNDUP_UNWANTED.search(title), title
    for title in ("FREE Cup of Queso for New Moe Rewards Members", "FREE Daily Snack or Drink for Yesway and Allsup's Rewards Members"):
        assert sources.IN_STORE.search(title), title
    for title in ("Possible FREE CircuitMess STEM-Tastic Party Pack", "Possible FREE Shark StainForce Cordless Spot Cleaner"):
        assert not sources.ROUNDUP_UNWANTED.search(title) and not sources.IN_STORE.search(title), title


def test_exa_results_saved_by_the_claude_task_are_used_without_a_key(tmp_path, monkeypatch):
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    (tmp_path / "exa").mkdir()
    page = {"title": "Win a board game", "url": "https://example.com/win", "highlights": ["Giveaway ends December 30, 2026."]}
    (tmp_path / "exa" / "2026-12-11.json").write_text(sources.json.dumps({"exa-a": [page]}), encoding="utf-8")   # yesterday's file
    items, notes = sources.collect([{"name": "exa-a", "type": "exa", "query": "q"}], None, tmp_path, TODAY)
    assert [i.url for i in items] == ["https://example.com/win"] and notes == []
    items, notes = sources.collect([{"name": "exa-a", "type": "exa", "query": "q"}], None, tmp_path, TODAY + dt.timedelta(days=1))
    assert items == [] and len(notes) == 1                                                                     # too old
