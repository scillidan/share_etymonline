# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright>=1.40"]
# ///
"""Online etymonline scraper prototype: Playwright -> SQLite entry_html -> export.

Modeled on ../share_skell/scripts/skell_watcher.py: single-threaded, polite delay +
jitter, resumable SQLite state with write probe, atomic exports and a kv metadata
table. Raw entry HTML is stored in entries.entry_html; text rules for the project
Tabfile are applied later by scripts/gen_tabfile_online.py.

Subcommands:
  probe            check one word (live URL or local HTML fixture) in Chromium
  import-sitemap   import /word/<slug> URLs + <lastmod> from sitemap.xml
  fetch            fetch pending words into SQLite (resumable, CF-block aware)
  status           print progress and recorded source/browser metadata
  export           deterministic raw Tabfile + JSONL + manifest.json export
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Self

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "https://www.etymonline.com"
SITEMAP_URL = f"{BASE_URL}/sitemap.xml"
BOOKNAME = "etymonline"
SELECTOR_VERSION = "1"
EXPORTER_VERSION = "1"

DEFAULT_DELAY = 2.0
DEFAULT_JITTER = 0.5
DEFAULT_MAX_RETRIES = 3
BACKOFF = (2, 4, 8, 30, 60)
TIMEOUT_SECONDS = 30.0

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
VERSION_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")

# Verified 2027-01-02 on current Tailwind layout:
# main entries are `main section.prose-lg`; "Entries linking to" and
# "More to explore" cards use `section.prose` (no `prose-lg`) and are excluded.
ENTRY_SELECTOR = "main section.prose-lg"
ENTRY_H1_PREFIX = "Origin and history of"

EXTRACT_JS = r"""
({ selector, h1Prefix }) => {
  const title = document.title || '';
  const isChallenge = /just a moment|请稍候/i.test(title)
    || location.search.includes('__cf_chl');
  const h1 = document.querySelector('main h1');
  const h1Text = h1 ? h1.textContent.replace(/\s+/g, ' ').trim() : '';
  if (isChallenge) {
    return { kind: 'blocked', title, h1: h1Text };
  }
  const secs = Array.from(document.querySelectorAll(selector));
  if (!secs.length) {
    const entryH1 = h1Text.startsWith(h1Prefix);
    return {
      kind: entryH1 ? 'layout_error' : 'empty',
      title,
      h1: h1Text,
      reason: entryH1 ? 'entry-h1-without-sections' : 'no-entry-sections',
    };
  }
  const clean = [];
  const senses = [];
  for (const sec of secs) {
    const clone = sec.cloneNode(true);
    clone.querySelectorAll('script, style, noscript, svg').forEach(n => n.remove());
    const h2 = clone.querySelector('h2');
    if (!h2) {
      return { kind: 'layout_error', title, h1: h1Text, reason: 'section-without-h2' };
    }
    // Normalize text-node whitespace like browser rendering so entry_html is
    // single-line and tab-free (safe for a one-line-per-entry export).
    const walker = document.createTreeWalker(
      clone,
      NodeFilter.SHOW_TEXT | NodeFilter.SHOW_COMMENT
    );
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const n of nodes) {
      if (n.nodeType === Node.COMMENT_NODE) {
        n.remove();
      } else {
        n.nodeValue = n.nodeValue.replace(/\s+/g, ' ');
      }
    }
    const spans = h2.querySelectorAll('span');
    const headword = (spans[0] ? spans[0].textContent : h2.textContent).trim();
    const pos = spans.length > 1
      ? Array.from(spans).slice(1).map(s => s.textContent.trim()).filter(Boolean).join(' ')
      : '';
    senses.push({ headword, pos });
    clean.push(clone.outerHTML);
  }
  return {
    kind: 'done', title, h1: h1Text, senses,
    entry_html: clean.join(''), sense_count: clean.length,
  };
}
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
  word TEXT PRIMARY KEY,
  slug TEXT NOT NULL DEFAULT '',
  lastmod TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'new',  -- new | done | empty | failed | blocked
  entry_html TEXT NOT NULL DEFAULT '',
  sense_count INTEGER NOT NULL DEFAULT 0,
  http_status INTEGER NOT NULL DEFAULT 0,
  content_sha256 TEXT NOT NULL DEFAULT '',
  tries INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_entries_status ON entries(status, word);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def log(message: str) -> None:
    print(f"[{dt.datetime.now():%H:%M:%S}] {message}", flush=True)


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{os.getpid()}.part")
    try:
        part.write_bytes(data)
        part.replace(path)
    finally:
        if part.exists():
            part.unlink(missing_ok=True)


class DB:
    """SQLite state; falls back to journal_mode=OFF on mounts rejecting journals."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(3):
            degraded = attempt > 0
            try:
                conn = sqlite3.connect(path)
            except sqlite3.OperationalError as error:
                if "disk I/O error" not in str(error) or attempt == 2:
                    raise
                time.sleep(0.3 * (attempt + 1))
                continue
            try:
                if degraded:
                    conn.execute("PRAGMA journal_mode=OFF")
                    conn.execute("PRAGMA synchronous=OFF")
                conn.executescript(SCHEMA)
                # Real write probe: CREATE TABLE IF NOT EXISTS may never touch disk.
                conn.execute(
                    "INSERT OR REPLACE INTO kv(k,v) VALUES('__io_probe__','1')"
                )
                conn.execute("DELETE FROM kv WHERE k='__io_probe__'")
                conn.commit()
            except sqlite3.OperationalError as error:
                conn.close()
                if "disk I/O error" not in str(error) or attempt == 2:
                    raise
                time.sleep(0.3 * (attempt + 1))
                continue
            self.conn = conn
            self.path = path
            return

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.conn.commit()
        self.conn.close()

    def commit(self) -> None:
        try:
            self.conn.commit()
        except sqlite3.OperationalError as error:
            self.conn.rollback()
            raise RuntimeError(
                f"SQLite write failed (filesystem I/O error) on {self.path}"
            ) from error

    def get_kv(self, key: str) -> str:
        row = self.conn.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return row[0] if row else ""

    def set_kv(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, value),
        )

    def upsert_seed(self, word: str, slug: str, lastmod: str = "") -> None:
        """Insert a word, or reset to 'new' only when upstream lastmod changed."""
        self.conn.execute(
            """
            INSERT INTO entries(word, slug, lastmod)
            VALUES(?,?,?)
            ON CONFLICT(word) DO UPDATE SET
              slug=excluded.slug,
              status=CASE WHEN entries.lastmod != excluded.lastmod
                          THEN 'new' ELSE entries.status END,
              lastmod=excluded.lastmod
            """,
            (word, slug, lastmod),
        )

    def mark(
        self,
        word: str,
        status: str,
        error: str = "",
        http_status: int = 0,
    ) -> None:
        now = now_iso()
        if status == "failed" or status == "blocked":
            self.conn.execute(
                "UPDATE entries SET status=?, tries=tries+1, error=?, http_status=?, "
                "updated_at=? WHERE word=?",
                (status, error[:300], http_status, now, word),
            )
        else:
            self.conn.execute(
                "UPDATE entries SET status=?, error='', http_status=?, updated_at=? "
                "WHERE word=?",
                (status, http_status, now, word),
            )

    def save_entry_html(
        self, word: str, entry_html: str, sense_count: int, http_status: int, url: str
    ) -> None:
        digest = sha256_bytes(entry_html.encode("utf-8"))
        self.conn.execute(
            """
            UPDATE entries SET
              status='done', entry_html=?, sense_count=?, http_status=?, url=?,
              content_sha256=?, error='', updated_at=? WHERE word=?
            """,
            (entry_html, sense_count, http_status, url, digest, now_iso(), word),
        )

    def clear_entry_html(self, word: str) -> None:
        self.conn.execute(
            "UPDATE entries SET entry_html='', sense_count=0, content_sha256='' "
            "WHERE word=?",
            (word,),
        )


# ------------------------------------------------------------- word input ----


def slug_to_word(slug: str) -> str:
    return urllib.parse.unquote(slug)


def word_to_slug(word: str) -> str:
    return urllib.parse.quote(word, safe="")


def read_words(path: Path) -> list[tuple[str, str]]:
    """One word per line; returns deduplicated (word, slug) pairs."""
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        word = re.sub(r"\s+", " ", line).strip()
        if not word or word.startswith("#"):
            continue
        key = word.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append((word, word_to_slug(word)))
    return result


def import_words_from_file(db: DB, path: Path) -> int:
    pairs = read_words(path)
    for word, slug in pairs:
        db.upsert_seed(word, slug)
    db.commit()
    return len(pairs)


def fetch_sitemap(url: str, dest: Path) -> Path:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=120) as resp:
        data = resp.read()
    atomic_write(dest, data)
    return dest


def import_sitemap(db: DB, sitemap_file: Path, source_url: str) -> tuple[int, str]:
    """Parse urlset -> word/slug/lastmod (ignores image:image extensions)."""
    digest = sha256_bytes(sitemap_file.read_bytes())
    count = 0
    for _event, elem in ET.iterparse(sitemap_file, events=("end",)):
        if elem.tag != f"{{{SITEMAP_NS}}}url":
            continue
        loc_el = elem.find(f"{{{SITEMAP_NS}}}loc")
        if loc_el is not None and loc_el.text:
            path = urllib.parse.urlsplit(loc_el.text.strip()).path
            if path.startswith("/word/") and len(path) > len("/word/"):
                slug = path[len("/word/") :]
                if "/" not in slug and slug:
                    word = slug_to_word(slug)
                    lastmod_el = elem.find(f"{{{SITEMAP_NS}}}lastmod")
                    lastmod = (
                        lastmod_el.text.strip()
                        if lastmod_el is not None and lastmod_el.text
                        else ""
                    )
                    db.upsert_seed(word, slug, lastmod)
                    count += 1
        elem.clear()
    db.set_kv("sitemap_url", source_url)
    db.set_kv("sitemap_sha256", digest)
    db.commit()
    return count, digest


# ---------------------------------------------------------------- browser ----


class LayoutError(RuntimeError):
    pass


class BlockedError(RuntimeError):
    pass


class TransientHttpError(RuntimeError):
    """HTTP 429 or 5xx: retry with backoff instead of recording 'empty'."""


def is_challenge_title(title: str) -> bool:
    return bool(re.search(r"just a moment|请稍候", title or "", re.IGNORECASE))


@contextlib.contextmanager
def open_page(args: argparse.Namespace) -> Iterator[tuple[Any, Any]]:
    """Yields (page, browser_meta); playwright imported lazily for offline tests."""
    from importlib.metadata import version as pkg_version

    from playwright.sync_api import sync_playwright

    pw_version = pkg_version("playwright")

    with sync_playwright() as p:
        if args.cdp_url:
            browser = p.chromium.connect_over_cdp(args.cdp_url)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.new_page()
            try:
                yield (
                    page,
                    {
                        "playwright_version": pw_version,
                        "browser_version": browser.version,
                    },
                )
            finally:
                page.close()
            # Do not close the user's browser on CDP disconnect; p.stop() closes ws.
            return

        profile = Path(args.user_data_dir)
        profile.mkdir(parents=True, exist_ok=True)
        context = p.chromium.launch_persistent_context(
            str(profile),
            headless=not args.headed,
            channel=args.channel or None,
            proxy={"server": args.proxy} if args.proxy else None,
            viewport={"width": 1366, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            yield (
                page,
                {
                    "playwright_version": pw_version,
                    "browser_version": context.browser.version
                    if context.browser
                    else "",
                },
            )
        finally:
            context.close()


def record_env(db: DB, meta: dict[str, str], args: argparse.Namespace) -> None:
    db.set_kv("playwright_version", meta["playwright_version"])
    db.set_kv("browser_version", meta["browser_version"])
    db.set_kv("selector_version", SELECTOR_VERSION)
    db.set_kv("source_base_url", args.base_url)
    db.commit()


def extract_page(page: Any, http_status: int, timeout_s: float) -> dict[str, Any]:
    """Wait out CF interstitial (up to timeout_s), then run selector extraction."""
    deadline = time.monotonic() + max(0.0, timeout_s)
    while True:
        result = page.evaluate(
            EXTRACT_JS,
            {"selector": ENTRY_SELECTOR, "h1Prefix": ENTRY_H1_PREFIX},
        )
        kind = result.get("kind")
        if kind == "blocked" or is_challenge_title(result.get("title", "")):
            if time.monotonic() >= deadline:
                raise BlockedError(
                    "cloudflare-challenge (pass Cloudflare once with --headed "
                    "--user-data-dir DIR, or use --proxy / --cdp-url)"
                )
            time.sleep(1.0)
            continue
        result["http_status"] = http_status
        if kind == "layout_error":
            raise LayoutError(result.get("reason", "layout-mismatch"))
        return result


def fetch_one(page: Any, url: str, timeout_s: float) -> dict[str, Any]:
    resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
    http_status = resp.status if resp is not None else 0
    if http_status == 429 or http_status >= 500:
        raise TransientHttpError(f"HTTP {http_status} for {url}")
    return extract_page(page, http_status, timeout_s)


# --------------------------------------------------------------- commands ----


def cmd_probe(db: DB, args: argparse.Namespace) -> None:
    word = args.word
    slug = word_to_slug(word)
    with open_page(args) as (page, meta):
        if args.html:
            page.goto(
                Path(args.html).resolve().as_uri(),
                wait_until="domcontentloaded",
                timeout=args.timeout * 1000,
            )
            result = extract_page(page, 200, args.challenge_timeout)
            page_url = page.url
        else:
            url = f"{args.base_url.rstrip('/')}/word/{slug}"
            result = fetch_one(page, url, args.challenge_timeout)
            page_url = page.url
        print(f"title: {result.get('title')!r}")
        print(f"final url: {page_url}")
        print(f"kind: {result['kind']} h1: {result.get('h1')!r}")
        print(f"sense_count: {result.get('sense_count', 0)}")
        for i, s in enumerate(result.get("senses", []), 1):
            print(f"  sense {i}: headword={s['headword']!r} pos={s['pos']!r}")
        html = result.get("entry_html", "")
        print(f"entry_html chars: {len(html)}")
        if args.save_html:
            out = Path(args.save_html)
            atomic_write(out, html.encode("utf-8"))
            print(f"saved entry_html -> {out}")
        if result["kind"] != "done":
            raise SystemExit(f"probe did not find an entry (kind={result['kind']})")
        db.set_kv("playwright_version", meta["playwright_version"])
        db.set_kv("browser_version", meta["browser_version"])
        db.set_kv("selector_version", SELECTOR_VERSION)
        if not args.html:
            db.set_kv("source_base_url", args.base_url)
        db.set_kv("last_probe_at", now_iso())
        db.commit()


def cmd_import_sitemap(db: DB, args: argparse.Namespace) -> None:
    dest = Path(args.file)
    if not dest.is_file() and not args.offline:
        log(f"downloading sitemap: {args.url}")
        fetch_sitemap(args.url, dest)
    if not dest.is_file():
        raise SystemExit(f"sitemap file not found: {dest}")
    count, digest = import_sitemap(db, dest, args.url)
    log(f"import-sitemap: {count:,} /word/ URLs imported (sha256={digest[:16]}...)")


def cmd_fetch(db: DB, args: argparse.Namespace) -> None:
    if args.words:
        n = import_words_from_file(db, Path(args.words))
        log(f"word list: {n:,} words from {args.words}")

    statuses = ["new", "failed", "blocked"] + (["empty"] if args.retry_empty else [])
    placeholders = ",".join("?" for _ in statuses)
    rows = db.conn.execute(
        f"SELECT word, slug FROM entries WHERE status IN ({placeholders}) "
        "ORDER BY word",
        statuses,
    ).fetchall()
    log(
        f"pending: {len(rows):,} word(s); delay={args.delay}s jitter={args.jitter}s "
        "single-threaded"
    )

    started = time.monotonic()
    done = empty = failed = 0
    last_request = 0.0
    layout_streak = 0

    with open_page(args) as (page, meta):
        record_env(db, meta, args)
        for word, slug in rows:
            if args.limit and (done + empty + failed) >= args.limit:
                log(f"stop: --limit {args.limit} reached")
                break
            if (
                args.budget_minutes
                and (time.monotonic() - started) / 60 >= args.budget_minutes
            ):
                log(f"stop: --budget-minutes {args.budget_minutes} reached (resumable)")
                break

            url = f"{args.base_url.rstrip('/')}/word/{slug}"
            result: dict[str, Any] | None = None
            last_err = ""
            for attempt in range(max(1, args.max_retries)):
                now = time.monotonic()
                wait = max(0.0, args.delay - (now - last_request)) + random.uniform(
                    0, max(0.0, args.jitter)
                )
                if wait > 0:
                    time.sleep(wait)
                last_request = time.monotonic()
                try:
                    result = fetch_one(page, url, args.challenge_timeout)
                    break
                except BlockedError as error:
                    db.mark(word, "blocked", str(error))
                    db.clear_entry_html(word)
                    db.commit()
                    raise SystemExit(
                        f"stopped on Cloudflare challenge at {word!r}: {error}; "
                        "rerun to resume"
                    ) from error
                except LayoutError as error:
                    last_err = f"{type(error).__name__}: {error}"
                    break  # layout drift will not fix itself by retrying
                except Exception as error:  # noqa: BLE001 - per-word retry then continue
                    last_err = f"{type(error).__name__}: {str(error)[:200]}"
                    if attempt + 1 < max(1, args.max_retries):
                        time.sleep(BACKOFF[min(attempt, len(BACKOFF) - 1)])

            try:
                if result is None:
                    db.mark(word, "failed", last_err)
                    failed += 1
                    layout_streak = (
                        layout_streak + 1 if last_err.startswith("LayoutError") else 0
                    )
                    log(f"{word}: FAILED {last_err}")
                    if layout_streak >= args.max_layout_errors:
                        db.commit()
                        raise SystemExit(
                            f"stopped after {layout_streak} consecutive layout "
                            "errors; re-verify selectors before continuing"
                        )
                elif result["kind"] == "empty":
                    db.mark(word, "empty", "", result.get("http_status", 0))
                    db.clear_entry_html(word)
                    empty += 1
                    layout_streak = 0
                    log(f"{word}: empty (no entry on page)")
                else:
                    html = result["entry_html"]
                    db.save_entry_html(
                        word,
                        html,
                        int(result["sense_count"]),
                        int(result.get("http_status", 0)),
                        page.url,
                    )
                    done += 1
                    layout_streak = 0
                    log(
                        f"{word}: done ({result['sense_count']} sense(s), "
                        f"{len(html)} html chars)"
                    )
            finally:
                db.commit()

    log(
        f"fetch done: {done} done, {empty} empty, {failed} failed "
        f"(processed in {time.monotonic() - started:.1f}s; rerun to resume)"
    )


def cmd_status(db: DB, args: argparse.Namespace) -> None:
    for label, sql in [
        ("total seeds", "SELECT COUNT(*) FROM entries"),
        ("status done", "SELECT COUNT(*) FROM entries WHERE status='done'"),
        ("status empty", "SELECT COUNT(*) FROM entries WHERE status='empty'"),
        ("status new", "SELECT COUNT(*) FROM entries WHERE status='new'"),
        ("status failed", "SELECT COUNT(*) FROM entries WHERE status='failed'"),
        ("status blocked", "SELECT COUNT(*) FROM entries WHERE status='blocked'"),
    ]:
        print(f"{label:>15}: {db.conn.execute(sql).fetchone()[0]}")
    chars = db.conn.execute(
        "SELECT COALESCE(SUM(LENGTH(entry_html)),0) FROM entries WHERE status='done'"
    ).fetchone()[0]
    print(f"{'entry_html chars':>15}: {chars}")
    for key in (
        "source_base_url",
        "sitemap_url",
        "sitemap_sha256",
        "selector_version",
        "playwright_version",
        "browser_version",
        "last_probe_at",
    ):
        print(f"{key:>15}: {db.get_kv(key) or '-'}")


def build_export(
    db: DB, version_override: str = ""
) -> tuple[str, bytes, bytes, dict[str, Any]]:
    """Deterministic export: identical DB 'done' rows -> identical bytes/version."""
    rows = db.conn.execute(
        "SELECT word, lastmod, sense_count, url, content_sha256, entry_html "
        "FROM entries WHERE status='done' ORDER BY word COLLATE BINARY"
    ).fetchall()
    if not rows:
        raise ValueError("no 'done' entries to export")

    canonical = "".join(f"{w}\t{lm}\t{cs}\n" for w, lm, _sc, _u, cs, _h in rows).encode(
        "utf-8"
    )
    version = version_override or (f"w{len(rows)}-{sha256_bytes(canonical)[:12]}")
    if not VERSION_RE.fullmatch(version) or ".." in version:
        raise ValueError(f"invalid version: {version!r}")

    raw_lines = [f"##name\t{BOOKNAME}"]
    jsonl_lines = []
    sense_total = 0
    for word, lastmod, sense_count, url, digest, entry_html in rows:
        clean_word = word.replace("\t", " ").replace("\r", " ").replace("\n", " ")
        if "\n" in entry_html or "\r" in entry_html or "\t" in entry_html:
            raise ValueError(f"entry_html for {word!r} contains tab/newline")
        raw_lines.append(f"{clean_word}\t{entry_html}")
        jsonl_lines.append(
            json.dumps(
                {
                    "word": word,
                    "lastmod": lastmod,
                    "sense_count": sense_count,
                    "url": url,
                    "sha256": digest,
                    "entry_html": entry_html,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        sense_total += sense_count

    raw_bytes = ("\n".join(raw_lines) + "\n").encode("utf-8")
    jsonl_bytes = ("\n".join(jsonl_lines) + "\n").encode("utf-8")
    manifest = {
        "bookname": BOOKNAME,
        "exporter_version": EXPORTER_VERSION,
        "source_type": "etymonline-online",
        "source_base_url": db.get_kv("source_base_url") or BASE_URL,
        "site_url": BASE_URL,
        "sitemap_url": db.get_kv("sitemap_url"),
        "sitemap_sha256": db.get_kv("sitemap_sha256"),
        "selector_version": db.get_kv("selector_version") or SELECTOR_VERSION,
        "playwright_version": db.get_kv("playwright_version"),
        "browser_version": db.get_kv("browser_version"),
        "version": version,
        "word_count": len(rows),
        "sense_count": sense_total,
        "raw_tabfile_sha256": sha256_bytes(raw_bytes),
        "jsonl_sha256": sha256_bytes(jsonl_bytes),
    }
    return version, raw_bytes, jsonl_bytes, manifest


def cmd_export(db: DB, args: argparse.Namespace) -> None:
    try:
        version, raw_bytes, jsonl_bytes, manifest = build_export(db, args.version)
    except ValueError as error:
        raise SystemExit(str(error)) from error

    prefix = Path(args.out_dir) / f"etymonline-online-{version}"
    raw_path = Path(f"{prefix}.raw.txt")
    jsonl_path = Path(f"{prefix}.jsonl")
    manifest_path = Path(f"{prefix}.manifest.json")
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")

    atomic_write(raw_path, raw_bytes)
    atomic_write(jsonl_path, jsonl_bytes)
    atomic_write(manifest_path, manifest_bytes)
    log(f"export version: {version} ({manifest['word_count']} headwords)")
    log(f"raw tabfile  -> {raw_path} (sha256={manifest['raw_tabfile_sha256'][:16]}...)")
    log(f"metadata     -> {jsonl_path}, {manifest_path}")


# ------------------------------------------------------------------- main ----


def add_browser_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--base-url", default=BASE_URL, help="site base URL override")
    p.add_argument("--proxy", default="", help="proxy URL, e.g. http://127.0.0.1:7890")
    p.add_argument(
        "--user-data-dir",
        default=str(ROOT / "download" / "pw-profile"),
        help="Chromium persistent profile dir (keeps cf_clearance cookies)",
    )
    p.add_argument("--headed", action="store_true", help="show browser window")
    p.add_argument(
        "--channel", default="", help="browser channel, e.g. chrome or msedge"
    )
    p.add_argument(
        "--cdp-url", default="", help="attach to running Chrome/Edge CDP URL"
    )
    p.add_argument(
        "--challenge-timeout",
        type=float,
        default=20.0,
        help="max seconds to wait for Cloudflare interstitial to clear (default 20)",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=TIMEOUT_SECONDS,
        help="page navigation timeout in seconds (default 30)",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--db",
        default=str(ROOT / "download" / "etymonline-online.sqlite3"),
        help="SQLite path (default: download/etymonline-online.sqlite3)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    probe = sub.add_parser("probe", help="probe one word or local HTML fixture")
    add_browser_flags(probe)
    probe.add_argument("--word", default="etymology")
    probe.add_argument("--html", default="", help="local HTML fixture instead of URL")
    probe.add_argument(
        "--save-html", default="", help="write extracted entry_html to file"
    )

    sitemap = sub.add_parser("import-sitemap", help="seed words from sitemap.xml")
    sitemap.add_argument("--file", default=str(ROOT / "download" / "sitemap.xml"))
    sitemap.add_argument("--url", default=SITEMAP_URL)
    sitemap.add_argument("--offline", action="store_true", help="do not download")

    fetch = sub.add_parser("fetch", help="fetch pending words into entry_html")
    add_browser_flags(fetch)
    fetch.add_argument("--words", default="", help="text file with one word per line")
    fetch.add_argument("--limit", type=int, default=None)
    fetch.add_argument("--budget-minutes", type=float, default=None)
    fetch.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    fetch.add_argument("--jitter", type=float, default=DEFAULT_JITTER)
    fetch.add_argument("--max-retries", type=int, default=DEFAULT_MAX_RETRIES)
    fetch.add_argument("--retry-empty", action="store_true")
    fetch.add_argument("--max-layout-errors", type=int, default=5)

    sub.add_parser("status", help="print progress and source metadata")
    export = sub.add_parser("export", help="export raw tabfile + jsonl + manifest")
    export.add_argument("--out-dir", default=str(ROOT / "download"))
    export.add_argument("--version", default="", help="override version string")

    args = parser.parse_args()
    if args.cmd == "status":
        with DB(Path(args.db)) as db:
            cmd_status(db, args)
        return

    handlers = {
        "probe": cmd_probe,
        "import-sitemap": cmd_import_sitemap,
        "fetch": cmd_fetch,
        "export": cmd_export,
    }
    with DB(Path(args.db)) as db:
        handlers[args.cmd](db, args)


if __name__ == "__main__":
    main()
