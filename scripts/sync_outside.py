#!/usr/bin/env python3
"""
sync_outside.py: add Tal's articles in other publications to writing/index.html.

Runs daily from .github/workflows/sync_writing.yml, after sync_posts.py (Dec 22 2026).
Two sources:
  1. The "Policy" section of publications/index.html. An outside article listed there
     and missing from the writing page is added, whatever its age or outlet. This is how
     a NEW outlet gets in: add it to publications (or to OUTLETS below).
  2. Recent articles at the OUTLETS below, accepted only when the article page's OWN
     byline names Tal. A mention, quote, sidebar or author bio does not count.

An article whose Substack companion post is already listed becomes an "Also at <outlet>"
tag on that row, not a second row. Articles found here but missing from publications
(which needs a written summary) are flagged by copy_check.py.

Usage: python3 scripts/sync_outside.py [--no-write]
Exit 1 only if every outlet failed to load.
"""
from __future__ import annotations

import html as H
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from sync_posts import ARCHIVE_MARKER, categorize

ROOT = Path(__file__).resolve().parent.parent
WRITING = ROOT / "writing" / "index.html"
PUBS = ROOT / "publications" / "index.html"
UA = {"User-Agent": "Mozilla/5.0 (compatible; NYCuriosity-sync/1.0; +https://talroded.nycuriosity.com)"}
NAME = r"Tal\s+Roded"
MAX_AGE_DAYS = 45      # how recent an article must be to be picked up from an outlet
LASTMOD_DAYS = 10      # sitemap entries changed this recently are opened
MAX_PAGES = 60         # article pages opened per outlet per run
CATS = {"statecap": "State Capacity", "infra": "Infrastructure &amp; Streets",
        "policy": "Policy &amp; Economics", "civictech": "Civic Tech", "cb3": "Community Board"}

OUTLETS = [
    {"name": "Vital City", "host": "vitalcitynyc.org", "kind": "sitemap",
     "url": "https://www.vitalcitynyc.org/sitemap-posts.xml", "match": r"vitalcitynyc\.org/[^/]+/?$"},
    {"name": "Searchlight", "host": "searchlight.citizensunion.org", "kind": "wp",
     "url": "https://searchlight.citizensunion.org/wp-json/wp/v2/posts?per_page=30&_fields=link,date"},
    {"name": "Streetsblog", "host": "nyc.streetsblog.org", "kind": "feed",
     "url": "https://nyc.streetsblog.org/author/tal-roded/feed"},
    {"name": "Manhattan Institute", "host": "manhattan.institute", "kind": "links",
     "url": "https://manhattan.institute/person/tal-roded", "match": r"https://manhattan\.institute/article/[a-z0-9-]+"},
    {"name": "Reboot Democracy", "host": "rebootdemocracy.ai", "kind": "sitemap",
     "url": "https://rebootdemocracy.ai/sitemap.xml", "match": r"rebootdemocracy\.ai/blog/[^/]+/?$"},
]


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


def has_own_byline(page: str) -> bool:
    """True only when the article's own byline names Tal."""
    for m in re.finditer(r'<meta[^>]+name="(?:author|twitter:data1)"[^>]*>', page):
        if re.search(NAME, m.group(0)):
            return True
    for m in re.finditer(r'"author"\s*:\s*(\[[^\]]*\]|\{[^}]*\})', page):      # JSON-LD
        if re.search(NAME + r"|/person/tal-roded#person", m.group(1)):
            return True
    m = re.search(r'class="bd_single_post_author(?:_image)?"', page)            # Searchlight
    if m:
        block = re.split(r"bd_single_post_author_bio|<section|Min Read", page[m.start():m.start() + 1500])[0]
        return bool(re.search(NAME, re.sub(r"<[^>]+>", " ", block)))
    return False


def published(page: str) -> datetime | None:
    m = (re.search(r'article:published_time"\s+content="([^"]+)"', page)
         or re.search(r'"datePublished"\s*:\s*"([^"]+)"', page))
    if not m:
        return None
    try:
        d = datetime.fromisoformat(re.sub(r"\.\d+", "", m.group(1)).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def page_title(page: str) -> str:
    m = re.search(r'property="og:title"\s+content="([^"]*)"', page)
    t = H.unescape(m.group(1)) if m else ""
    t = re.sub(r"\s+[-|–]\s+(Streetsblog New York City|Vital City|Manhattan Institute|Searchlight.*|Reboot Democracy.*)$", "", t)
    return re.sub(r"^OPINION:\s*", "", t, flags=re.I).strip()


def candidates(o: dict, now: datetime) -> list[str]:
    text = get(o["url"])
    if o["kind"] == "wp":
        urls = [p["link"] for p in json.loads(text)]
    elif o["kind"] == "feed":
        urls = re.findall(r"<item>.*?<link>\s*(.*?)\s*</link>", text, re.S)
    elif o["kind"] == "links":
        urls = re.findall(o["match"], text)
    else:
        cut = (now - timedelta(days=LASTMOD_DAYS)).date().isoformat()
        rows = []
        for u in re.findall(r"<url>(.*?)</url>", text, re.S):
            loc, mod = re.search(r"<loc>(.*?)</loc>", u), re.search(r"<lastmod>(.*?)</lastmod>", u)
            if loc and mod and mod.group(1)[:10] >= cut and re.search(o["match"], loc.group(1)):
                rows.append((mod.group(1), loc.group(1)))
        urls = [u for _, u in sorted(rows, reverse=True)]
        if len(urls) > MAX_PAGES:
            print(f"Warning: {o['name']}: {len(urls)} recent pages, opening the newest {MAX_PAGES}.")
    return list(dict.fromkeys(H.unescape(u) for u in urls))[:MAX_PAGES]


def discover(o: dict, known: set[str], now: datetime) -> tuple[list[dict], str]:
    try:
        urls = [u for u in candidates(o, now) if key(u) not in known]
    except Exception as e:  # noqa: BLE001
        return [], f"{o['name']}: could not load ({str(e)[:120]})"
    found, failed = [], 0
    for u in urls:
        try:
            page = get(u)
        except Exception:  # noqa: BLE001
            failed += 1
            continue
        d = published(page)
        if d and now - d <= timedelta(days=MAX_AGE_DAYS) and has_own_byline(page) and page_title(page):
            found.append({"url": u, "title": page_title(page), "date": d, "outlet": o["name"]})
    return found, f"{o['name']}: {len(urls)} page(s) checked, {failed} failed, {len(found)} by Tal"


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
        host = next((x["name"] for x in OUTLETS if x["host"] in links[-1]), re.sub(r"\s*\(.*\)", "", o.group(1)).strip())
        out.append({"url": H.unescape(links[-1]), "title": H.unescape(re.sub(r"<[^>]+>", "", t.group(1))).strip(),
                    "date": datetime.strptime(o.group(2), "%B %Y").replace(tzinfo=timezone.utc), "outlet": host})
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
    write = "--no-write" not in sys.argv
    now = datetime.now(timezone.utc)
    page, pubs = WRITING.read_text(encoding="utf-8"), PUBS.read_text(encoding="utf-8")
    original = page
    listed = {key(u) for u in re.findall(r'href="(https?://[^"]+)"', page)}
    known = listed | {key(u) for u in re.findall(r'href="(https?://[^"]+)"', pubs)}

    with ThreadPoolExecutor(5) as ex:
        results = list(ex.map(lambda o: discover(o, known, now), OUTLETS))
    for _, note in results:
        print(note)
    articles = from_publications(pubs) + [a for found, _ in results for a in found]
    titles = {norm(re.sub(r"<[^>]+>", "", t)) for t in re.findall(r'class="archive-title"[^>]*>(.*?)</(?:a|span)>', page, re.S)}
    todo = [a for a in articles if key(a["url"]) not in listed]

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
    elif write:
        WRITING.write_text(page, encoding="utf-8")
    return 1 if all("could not load" in n for _, n in results) else 0


if __name__ == "__main__":
    sys.exit(main())
