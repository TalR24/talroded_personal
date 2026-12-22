#!/usr/bin/env python3
"""
sync_outside.py: list Tal's articles in other publications on writing/index.html.

Source: the "Policy" section of publications/index.html. An article listed there and
missing from the writing page is added. Nothing is searched for at the outlets (Tal,
Dec 22 2026): he says when he has published somewhere, a session proposes the
publications entry, and after he approves it this script adds the writing-page row.

If the article's Substack companion post is already listed (matched through the RSS
feed, so the latest 20 posts), it becomes an "Also at <outlet>" tag on that row.

Usage: python3 scripts/sync_outside.py [--no-write]
"""
from __future__ import annotations

import html as H
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from sync_posts import ARCHIVE_MARKER, categorize

ROOT = Path(__file__).resolve().parent.parent
WRITING = ROOT / "writing" / "index.html"
PUBS = ROOT / "publications" / "index.html"
UA = {"User-Agent": "Mozilla/5.0 (compatible; NYCuriosity-sync/1.0; +https://talroded.nycuriosity.com)"}
CATS = {"statecap": "State Capacity", "infra": "Infrastructure &amp; Streets",
        "policy": "Policy &amp; Economics", "civictech": "Civic Tech", "cb3": "Community Board"}

def get(url: str, tries: int = 3) -> str:
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=20)
            r.raise_for_status()
            r.encoding = "utf-8"
            return r.text
        except requests.exceptions.SSLError:
            # macOS system Python (LibreSSL 2.8.3) has no TLS 1.3, which Searchlight requires; curl does.
            return subprocess.run(["curl", "-sSfL", "-m", "20", "-A", UA["User-Agent"], url],
                                  capture_output=True, text=True, check=True).stdout
        except requests.RequestException:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))
    raise RuntimeError("unreachable")


def key(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", H.unescape(url)).split("?")[0].split("#")[0].rstrip("/").lower()


def norm(title: str) -> str:
    t = H.unescape(title).replace("’", "'").replace("‘", "'")
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def from_publications(pubs: str) -> list[dict]:
    sec = pubs.split('<p class="section-label">Policy</p>', 1)[1].split("</section>", 1)[0]
    out = []
    for it in sec.split('class="pub-item"')[1:]:
        t = re.search(r'class="pub-title">(.*?)</div>', it, re.S)
        o = re.search(r"<em>(.*?)</em>\s*·\s*([A-Z][a-z]+ \d{4})", it)
        links = re.findall(r'href="(https?://[^"]+)"', it)
        if not (t and o and links):
            print("Warning: could not read a publications entry:", re.sub(r"\s+", " ", it)[:90])
            continue
        name = re.sub(r"\s*\(.*\)", "", o.group(1)).strip().replace("Streetsblog NYC", "Streetsblog")
        out.append({"url": H.unescape(links[-1]), "title": H.unescape(re.sub(r"<[^>]+>", "", t.group(1))).strip(),
                    "date": datetime.strptime(o.group(2), "%B %Y").replace(tzinfo=timezone.utc), "outlet": name})
    return out


def is_companion(body: str, url: str) -> bool:
    """A post is the companion of an outside article when it opens with the link or says 'read the full story'."""
    for m in re.finditer(re.escape(key(url)), body, re.I):
        near = re.sub(r"<[^>]+>|\s+", " ", body[max(0, m.start() - 250):m.end() + 200])
        if re.search(r"\bread (?:the|my|our) (?:full |whole |entire )?(?:story|article|piece|op-ed)\b|originally published|first published|\bcross-?post", near, re.I):
            return True
        if len(re.sub(r"<[^>]+>|\s+", " ", re.sub(r"<[^>]*$", "", body[:m.start()])).strip()) < 200:
            return True
    return False


def feed_bodies() -> dict[str, str]:
    try:
        text = get("https://www.nycuriosity.com/feed")
    except Exception as e:  # noqa: BLE001
        print(f"Warning: Substack feed unavailable, companion posts not matched ({e}).")
        return {}
    out = {}
    for it in re.findall(r"<item>(.*?)</item>", text, re.S):
        s = re.search(r"/p/([a-z0-9-]+)", it)
        b = re.search(r"<content:encoded>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</content:encoded>", it, re.S)
        if s and b:
            out[s.group(1)] = b.group(1)
    return out


def tag_companion(page: str, slug: str, a: dict) -> str:
    """Turn a plain Substack row into a cross-post row with an 'Also at' tag."""
    m = re.search(r'        <a class="archive-item" data-cat="([^"]*)" href="(https://www\.nycuriosity\.com/p/' + re.escape(slug)
                  + r')"[^>]*>\s*<span class="archive-item-date">(.*?)</span>\s*<span class="archive-title">(.*?)</span>\s*'
                  r'<span class="archive-tag">(.*?)</span>\s*</a>', page, re.S)
    if not m:
        return page
    cat, href, when, title, tag = m.groups()
    row = (f'        <div class="archive-item" data-cat="{cat}">\n'
           f'          <span class="archive-item-date">{when}</span>\n'
           f'          <a class="archive-title" href="{href}" target="_blank" rel="noopener" style="text-decoration:none;color:inherit;">{title}</a>\n'
           f'          <a class="archive-tag" href="{H.escape(a["url"])}" target="_blank" rel="noopener" style="text-decoration:none;">Also at {H.escape(a["outlet"])} ↗</a>\n'
           f'          <span class="archive-tag" style="margin-left:0;">{tag}</span>\n'
           f'        </div>')
    return page[:m.start()] + row + page[m.end():]


def add_row(page: str, a: dict) -> str:
    cat = categorize(a["title"])[0]
    row = (f'        <a class="archive-item" data-cat="{cat if cat in CATS else "policy"}" href="{H.escape(a["url"])}" target="_blank" rel="noopener">\n'
           f'          <span class="archive-item-date">{a["date"].strftime("%b")} \'{a["date"].strftime("%y")}</span>\n'
           f'          <span class="archive-title">{H.escape(a["title"], quote=False)}</span>\n'
           f'          <span class="archive-tag">{H.escape(a["outlet"])}</span>\n'
           f'        </a>\n')
    start = page.index(ARCHIVE_MARKER) + len(ARCHIVE_MARKER)
    end = page.find('<div class="archive-list"', start)
    end = end if end > 0 else len(page)
    mine = (a["date"].year, a["date"].month)
    # top of the article's own month: before the first row dated that month or earlier
    for m in re.finditer(r'^        <(?:a|div) class="archive-item"[^>]*>\s*<span class="archive-item-date">([A-Z][a-z]{2}) \'(\d\d)</span>', page[start:end], re.M):
        d = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%b %y")
        if (d.year, d.month) <= mine:
            return page[:start + m.start()] + row + page[start + m.start():]
    raise SystemExit("Could not find where to insert a row; writing/index.html changed shape.")


def main() -> int:
    page, pubs = WRITING.read_text(encoding="utf-8"), PUBS.read_text(encoding="utf-8")
    original = page
    listed = {key(u) for u in re.findall(r'href="(https?://[^"]+)"', page)}
    titles = {norm(re.sub(r"<[^>]+>", "", t)) for t in re.findall(r'class="archive-title"[^>]*>(.*?)</(?:a|span)>', page, re.S)}
    todo = [a for a in from_publications(pubs) if key(a["url"]) not in listed]
    bodies = feed_bodies() if todo else {}
    for a in sorted(todo, key=lambda x: x["date"]):
        slug = next((s for s, b in bodies.items() if is_companion(b, a["url"])), None)
        new = tag_companion(page, slug, a) if slug else page
        if new != page:
            print(f"  + Tagged companion post {slug}: Also at {a['outlet']}")
        elif norm(a["title"]) in titles:
            print(f"  = Same title already listed, skipped: {a['title']}")
            continue
        else:
            new = add_row(page, a)
            print(f"  + New outside article: {a['title']} ({a['outlet']})")
        page = new
        titles.add(norm(a["title"]))
    if page == original:
        print("No new outside articles.")
    elif "--no-write" not in sys.argv:
        WRITING.write_text(page, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
