# Freebie Radar

A small personal tool that finds giveaways, freebies and contests, checks their rules, scores them, and keeps a tracker.
It sends one phone-friendly digest a day by email and publishes the same digest as a web page.

**It never enters anything.** It does not submit forms, post, comment, vote, follow, log in, accept terms or solve CAPTCHAs.
It reads, filters, summarizes, reminds and logs. You enter by hand.

## What happens each morning

1. **Phone (about 6:15 AM, on the PC):** `local/phone_reddit.py` scrolls the configured subreddits in the phone's Reddit app,
   reads the post titles off screenshots and saves them to the data repo. If the PC is off, that day simply has no Reddit leads.
2. **GitHub Actions (7:00 AM New York):** `python -m radar run`
   - reads each enabled source in `sources.yaml` (one polite request per page, `robots.txt` obeyed, results cached);
   - for each new item, reads its page and official rules and extracts sponsor, prize, value, dates, US/NY eligibility,
     entry frequency, purchase or social-share requirements and any ban on automated entry;
   - drops items that are not for you (not US, void in NY, under-18 only, ended, excluded topics) and anything with a scam flag;
   - scores the rest 1 to 5 (value to you x odds x effort; small niche pools beat giant national sweepstakes);
   - updates `tracker.csv`, emails the digest and publishes the page.

Reddit items are **unchecked leads**: the phone reader only sees titles, so they have no link and no rules check, are capped at
score 3, and sit in their own section. Find the post yourself and read its rules before entering.

## Marking an item "entered" from your phone

Every item in the digest has a **Mark entered** button. It opens a prefilled GitHub issue in your private data repo titled
`entered: <id>`. Tap **Submit**. A workflow adds today's date to `entered_dates`, sets the status and closes the issue.
Change the first word of the title to `won` or `lost` to record a result. Only issues opened by the repo owner are acted on.

From a computer: `python -m radar mark <id> entered` (or `won` / `lost`).

## Setup

Two repositories: this one (public: code and the digest page) and a private one for your data (`tracker.csv`, cache, Reddit readings).

1. Create a **private** repo, for example `freebie-radar-data`, and copy the contents of `data-template/` into it.
2. Create a fine-grained personal access token with **Contents: read and write** on the data repo only.
3. In **this** repo, under Settings > Secrets and variables > Actions, add:

   | Kind | Name | Value |
   |---|---|---|
   | Secret | `DATA_REPO_TOKEN` | the token from step 2 |
   | Secret | `GMAIL_USER` | the freebie Gmail address |
   | Secret | `GMAIL_APP_PASSWORD` | a Gmail app password (needs 2-Step Verification on that account) |
   | Secret | `DIGEST_TO` | optional, if the digest should go to a different address |
   | Secret | `ANTHROPIC_API_KEY` | optional; without it the rules check uses pattern matching only |
   | Secret | `BGG_TOKEN` | optional; only once BoardGameGeek approves an application |
   | Secret | `EXA_API_KEY` | optional and unused: a scheduled Claude task saves the Exa results; a key is only a fallback |
   | Variable | `DATA_REPO` | `yourname/freebie-radar-data` |
   | Variable | `RADAR_CONTACT` | optional text added to the User-Agent, for example this repo's URL |

4. In this repo, Settings > Pages > Source: **GitHub Actions**.
5. In the **data** repo, add the variable `CODE_REPO` = `yourname/freebie-radar`.
6. Run the **Daily digest** workflow once by hand (Actions tab) to check the email arrives.

Secrets live only in GitHub Actions secrets or environment variables, never in the repo.

### The phone reader (optional, Windows PC + Android phone)

`local/phone_reddit.py` reuses the reader in `D:\boardgame-watch` and the shared phone lock, so it needs that setup.
Clone the data repo to the PC and schedule this daily, before 7 AM:

```
D:\my-new-project\.venv\Scripts\python.exe D:\freebie-radar\local\phone_reddit.py --data D:\freebie-radar-data --start-digest
```

It is read-only: it scrolls feeds and takes screenshots. It never opens a post, votes, joins, comments or logs in.

## Running it yourself

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python -m radar run --dry-run          # print today's digest; sends nothing, saves nothing but the page cache
.venv\Scripts\python -m radar run --site site --no-email   # full run into ./data, page written to ./site/index.html
.venv\Scripts\python -m radar weekly                 # the weekly summary
.venv\Scripts\python -m pytest
```

Useful flags: `--no-llm` (pattern matching only), `--offline` (cached pages only), `--date YYYY-MM-DD`, `--weekly`.

## Adding or removing a source

One line in `sources.yaml`:

```yaml
- {name: some-blog, type: rss, url: "https://example.com/feed/", enabled: true, odds: niche}
```

Types: `rss` (any RSS or Atom feed, kept when a title or summary has a giveaway word), `cardboard_edison`, `culturepass`,
`github_commits` (GitHub API list of a repo's commits; `only:` is the pattern a commit title must match), `phone_reddit` (needs `sub:`), `bgg_geeklist` (needs `geeklist_id:` and `BGG_TOKEN`). `exa` (an Exa web search; needs `query:` and either a saved `exa/<date>.json` in the data repo or `EXA_API_KEY`). Before adding a site, read its terms.

Add `roundup: true` to an `rss` line when the feed is a freebie blog (posts about offers, not the offers themselves):
only the title, link and summary are kept, the blog page is not opened, posts whose title does not say free or prize, and priced deals, are skipped, and the posts appear in
two sections of their own: "Freebies from blogs (not checked)" and "Sweepstakes from blogs (not checked)".
The fetcher refuses anything `robots.txt` disallows and stops asking a site for the rest of the run once it answers 403 or 429.

`evergreen.yaml` holds fixed reminders (a weekly "check BGG contests" link, monthly Culture Pass, your own birthday rewards).
`profile.yaml` holds your interests in priority order and the excluded topics. A copy of any of these three files in the data
repo overrides the public one.

## Source notes (checked 2026-12-12)

| Source | Status |
|---|---|
| Cardboard Edison contests | On. Plain page, allowed by robots.txt. These are game **design** contests. |
| Culture Pass branch programs | On. Plain page; teen and children's programs are dropped. |
| Reddit | Phone reader only. Reddit's robots.txt disallows everything and its API needs approval. |
| BoardGameGeek contests pages | Not read: robots.txt disallows `/contest`. A weekly reminder link is in `evergreen.yaml`. |
| BoardGameGeek thread pages | BGG answers 403 to this tool, so contests hosted there are listed without a rules check. |
| BGG Games 4 GeekGold | Off. Needs an approved XML API application; the parser has only been tested on a sample file. |
| Online-Sweepstakes.com | Off. Has a feed, but its user agreement forbids entering site content into a database. |
| Sweepstakes Advantage | Not included. No feed and no parser written. |

## Scam flags

An item is dropped when its own text asks you to pay a fee, shipping, taxes or customs to claim; mentions payment by gift card,
wire, crypto, Zelle or CashApp; asks for bank details or an SSN; sends you to Telegram or WhatsApp; is "free + shipping";
links through a URL shortener or form host that hides the sponsor; or is a sweepstakes whose page was read and has no official rules.
The patterns look at the offer, not at the official rules, because genuine rules routinely mention taxes and tax forms.

## The tracker

`tracker.csv` columns: `id, found_via, sponsor, sponsor_verified, type, prize, est_fmv_usd, category, ny_eligible, entry_frequency,
automation_ban, odds_tier, start_date, end_date, rules_url, entered_dates, status, win_notice_channel, win_verified,
prize_received_date, taxable_fmv, notes`, plus `title, url, score, found_date, how_to_enter` for the digest.
Fill in `win_notice_channel`, `win_verified`, `prize_received_date` and `taxable_fmv` by hand when you win.

Sunday's digest adds a weekly summary: wins, prize value logged for taxes this year, and value won per hour by category
(`minutes_per_entry` in `profile.yaml` sets the time per entry). All prizes are taxable income whether or not a form arrives.

## Cost

Everything runs on free tiers except the optional Claude rules check (`claude-haiku-5-5`, one call per new rules page,
cached by URL). At a handful of new pages a day that is a few cents a month.
