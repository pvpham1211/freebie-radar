"""Read the newest post titles of the phone_reddit subreddits in sources.yaml off the phone's Reddit app.

This is the only part of Freebie Radar that runs on the PC. It reuses the reader from D:\\boardgame-watch
(scroll the feed, screenshot, OCR). Read-only: it never opens a post, votes, joins, comments or logs in.

Run with the Shorts project's Python (it has the phone and OCR helpers):
  D:\\my-new-project\\.venv\\Scripts\\python.exe local\\phone_reddit.py --data D:\\freebie-radar-data
Writes <data>/reddit/<date>.json and, if <data> is a git clone with a remote, commits and pushes that file.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, r"D:\boardgame-watch")
import reddit_feed as rf  # noqa: E402  (also puts the phone helpers on the path)
from radar import phonefeed  # noqa: E402

OWNER = "freebie-radar"


def subs_from_config() -> list[str]:
    import yaml
    sources = yaml.safe_load((ROOT / "sources.yaml").read_text(encoding="utf-8"))["sources"]
    return [s["sub"] for s in sources if s.get("type") == "phone_reddit" and s.get("enabled", True)]


def read_sub(phone, sub: str, screens: int, shots: Path) -> list[dict]:
    """Open the subreddit sorted by new, scroll the feed, and split the OCR into posts (header row to vote row)."""
    phone.open_url(f"https://www.reddit.com/r/{sub}/new/")
    time.sleep(6)
    pngs = []
    for i in range(screens):
        pngs.append(phone.screenshot(shots / f"{sub}_{i}.png"))
        phone.scroll(1900, 700)
        time.sleep(2)
    lines = phonefeed.feed_lines(rf.rp.ocr(pngs), rf.rp.TOP_SAFE, rf.rp.BOTTOM_SAFE)
    return phonefeed.split_posts(lines, sub)


def push_exa(data: Path) -> None:
    """Push the Exa results the morning Claude task saved in exa/, so the digest on GitHub can read them."""
    git = lambda *cmd: subprocess.run(["git", "-C", str(data), *cmd], check=False, stdout=sys.stdout, stderr=sys.stderr).returncode
    if not (data / ".git").exists() or not (data / "exa").exists():
        print("no Exa results to push")
        return
    git("add", "exa")
    if git("diff", "--cached", "--quiet", "--", "exa") == 0:
        print("no new Exa results to push")
        return
    git("commit", "-m", f"Exa results {dt.date.today().isoformat()}", "--", "exa")
    git("pull", "--rebase", "--autostash")
    print("Exa results pushed" if git("push") == 0 else "PROBLEM: could not push the Exa results")


def start_digest() -> None:
    """Push a one-line change to trigger/last.txt in the code repo: the daily workflow runs on that push.

    GitHub's own schedule started runs many hours late or not at all (2026-12-13 to 15), so this PC starts the digest."""
    repo, today = Path(__file__).resolve().parents[1], dt.date.today().isoformat()
    git = lambda *cmd: subprocess.run(["git", "-C", str(repo), *cmd], check=False, stdout=sys.stdout, stderr=sys.stderr).returncode
    git("pull", "--rebase", "--autostash")
    (repo / "trigger").mkdir(exist_ok=True)
    (repo / "trigger" / "last.txt").write_text(today + "\n", encoding="utf-8")
    git("add", "trigger/last.txt")
    git("commit", "-m", f"Start daily digest {today}", "--", "trigger/last.txt")
    print("digest start pushed" if git("push") == 0 else "PROBLEM: could not push the digest start")


def main() -> int:
    if sys.stdout is None:  # started by Task Scheduler with pythonw: no console, so keep a log
        sys.stdout = sys.stderr = open(Path(__file__).with_suffix(".log"), "a", encoding="utf-8", buffering=1)
        print(f"--- {dt.datetime.now():%Y-%m-%d %H:%M}")
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--subs", nargs="+")
    ap.add_argument("--screens", type=int, default=8, help="feed screens read per subreddit")
    ap.add_argument("--lock-wait", type=float, default=30, help="minutes to wait if another task has the phone")
    ap.add_argument("--start-digest", action="store_true", help="afterwards push trigger/last.txt so GitHub runs the daily digest")
    a = ap.parse_args()
    subs = a.subs or subs_from_config()
    out = a.data / "reddit" / f"{dt.date.today().isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock = rf.phone_lock.held(OWNER, wait_min=a.lock_wait, hold_min=30)
        lock.__enter__()
    except rf.phone_lock.PhoneBusy as e:
        print(f"PROBLEM: phone busy ({e}); Reddit not read")
        return 2
    try:
        phone = rf.rp.Phone()
        phone.check()
        result = {"date": dt.date.today().isoformat(), "subreddits": {}}
        with tempfile.TemporaryDirectory() as tmp:
            for sub in subs:
                try:
                    result["subreddits"][sub] = read_sub(phone, sub, a.screens, Path(tmp))
                except Exception as e:  # noqa: BLE001 - one subreddit failing skips only itself
                    print(f"PROBLEM: r/{sub}: {e}")
                    result["subreddits"][sub] = []
        phone.shell("input", "keyevent", "3")  # back to the home screen
    finally:
        lock.__exit__(None, None, None)
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    n = sum(len(v) for v in result["subreddits"].values())
    print(f"read {n} posts from {len(subs)} subreddits -> {out}")
    if (a.data / ".git").exists() and subprocess.run(["git", "-C", str(a.data), "remote"], capture_output=True, text=True).stdout.strip():
        for cmd in (["add", str(out)], ["commit", "-m", f"Phone Reddit reading {result['date']}"], ["pull", "--rebase"], ["push"]):
            subprocess.run(["git", "-C", str(a.data), *cmd], check=False, stdout=sys.stdout, stderr=sys.stderr)
    return 0 if n else 1


if __name__ == "__main__":
    try:
        code = main()
    finally:                      # the digest must go out even when the phone could not be read
        if "--start-digest" in sys.argv:
            push_exa(Path(sys.argv[sys.argv.index("--data") + 1]))
            start_digest()
    sys.exit(code)
