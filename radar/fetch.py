"""Polite page fetcher: obeys robots.txt, names itself, waits between requests to a host, caches to disk."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

TOKEN = "FreebieRadar"
MAX_BYTES = 3_000_000


def robots_rules(text: str, token: str = TOKEN) -> list[tuple[str, str]]:
    """The (directive, value) lines that apply to us: our own group if there is one, else the * groups."""
    groups: list[tuple[list[str], list[tuple[str, str]]]] = []
    in_agents = False
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not in_agents:
                groups.append(([], []))
            groups[-1][0].append(value.lower())
            in_agents = True
        elif key in ("allow", "disallow", "crawl-delay"):
            in_agents = False
            if groups:
                groups[-1][1].append((key, value))
    mine = [rules for agents, rules in groups if any(a != "*" and a in token.lower() for a in agents)]
    if not mine:
        mine = [rules for agents, rules in groups if "*" in agents]
    return [rule for rules in mine for rule in rules]


def robots_allows(rules: list[tuple[str, str]], path: str) -> bool:
    """Longest matching Allow/Disallow wins (ties go to Allow). Supports * and a trailing $."""
    best_len, allowed = -1, True
    for key, value in rules:
        if key == "crawl-delay" or not value:
            continue
        pattern = re.escape(value).replace(r"\*", ".*")
        if pattern.endswith(r"\$"):
            pattern = pattern[:-2] + "$"
        if re.match(pattern, path) and (len(value) > best_len or (len(value) == best_len and key == "allow")):
            best_len, allowed = len(value), key == "allow"
    return allowed


def crawl_delay(rules: list[tuple[str, str]]) -> float:
    for key, value in rules:
        if key == "crawl-delay":
            try:
                return float(value)
            except ValueError:
                pass
    return 0.0


class Fetcher:
    def __init__(self, cache_dir: Path, contact: str = "", min_delay: float = 5.0, offline: bool = False):
        self.cache = Path(cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        # When each page was fetched. Kept in a file, not read from file dates: a fresh git checkout makes every
        # cached file look new, which once made the daily run reuse the previous day's feeds.
        self._times_path = self.cache / "times.json"
        try:
            self._times: dict[str, float] = json.loads(self._times_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._times = {}
        self.user_agent = f"{TOKEN}/0.1 ({contact or 'personal daily giveaway digest, one request per page per day'})"
        self.min_delay, self.offline = min_delay, offline
        self.notes: list[str] = []          # shown in the digest footer, so skipped pages are visible
        self._robots: dict[str, list | None] = {}
        self._last_hit: dict[str, float] = {}
        self._refused: set[str] = set()     # hosts that answered 403/429 this run: not asked again
        self._session = requests.Session()
        self._session.headers["User-Agent"] = self.user_agent

    def _rules_for(self, host_url: str) -> list | None:
        """Robots rules for a host; None means we could not read them and must not fetch."""
        if host_url not in self._robots:
            try:
                r = self._session.get(f"{host_url}/robots.txt", timeout=20)
                if r.status_code == 200:
                    self._robots[host_url] = robots_rules(r.text)
                elif 400 <= r.status_code < 500:
                    self._robots[host_url] = []          # no robots.txt: nothing is disallowed
                else:
                    self._robots[host_url] = None
            except requests.RequestException:
                self._robots[host_url] = None
        return self._robots[host_url]

    def get(self, url: str, ttl_hours: float = 6, headers: dict | None = None) -> str | None:
        """Page text, or None if robots.txt forbids it or the fetch failed (a note says which)."""
        key = hashlib.sha1(url.encode()).hexdigest()
        path = self.cache / (key + ".txt")
        if path.exists() and (self.offline or time.time() - self._times.get(key, 0) < ttl_hours * 3600):
            return path.read_text(encoding="utf-8")
        if self.offline:
            return None
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        host_url = f"{parts.scheme}://{parts.netloc}"
        rules = self._rules_for(host_url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if host_url in self._refused:
            return None
        if rules is None or not robots_allows(rules, target):
            self.notes.append(f"skipped (robots.txt): {url}")
            return None
        wait = self._last_hit.get(host_url, 0) + max(self.min_delay, min(crawl_delay(rules), 30)) - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            r = self._session.get(url, timeout=30, headers=headers or {}, stream=True)
            body = r.raw.read(MAX_BYTES + 1, decode_content=True)
        except requests.RequestException as e:
            self.notes.append(f"fetch failed ({type(e).__name__}): {url}")
            return None
        finally:
            self._last_hit[host_url] = time.time()
        if r.status_code in (401, 403, 429):
            self._refused.add(host_url)
            self.notes.append(f"{parts.hostname} refused automated reading (HTTP {r.status_code}); its pages were not checked")
            return None
        if r.status_code != 200 or len(body) > MAX_BYTES:
            self.notes.append(f"fetch failed (HTTP {r.status_code}, {len(body)} bytes): {url}")
            return None
        text = body.decode(r.encoding or "utf-8", errors="replace")
        path.write_text(text, encoding="utf-8")
        self._times[key] = time.time()
        self._times_path.write_text(json.dumps(self._times, indent=0, sort_keys=True), encoding="utf-8")
        return text
