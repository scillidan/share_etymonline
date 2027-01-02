# /// script
# requires-python = ">=3.11"
# dependencies = ["beautifulsoup4"]
# ///
"""Offline checks for the online etymonline prototype (no Playwright / network).

Playwright selector checks against real-page fixtures run separately:
  uv run scripts/sync_online.py probe --html scripts/fixtures/online/bear.html
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import check_tabfile
import check_tabfile_ansi
import compare_online
import gen_tabfile_ansi
import gen_tabfile_online
import sync_online

FIXTURES = SCRIPTS / "fixtures" / "online"
EXPECTED_SENSES = {"etymology": 1, "bear": 2, "run": 2, "ice-cream": 1}


def fixture_entry_html(path: Path) -> str:
    """bs4 mirror of EXTRACT_JS for offline tests on real HTML fixtures."""
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    secs = soup.select("main section.prose-lg")
    out = []
    for sec in secs:
        clone = BeautifulSoup(str(sec), "html.parser").find("section")
        assert clone is not None
        for tag in clone.find_all(["script", "style", "noscript", "svg"]):
            tag.decompose()
        for node in list(clone.find_all(string=True)):
            if isinstance(node, Comment):
                node.extract()
            elif isinstance(node, NavigableString):
                node.replace_with(" ".join(str(node).split()))
        out.append(str(clone))
    return "".join(out)


def check_fixtures_to_tabfile() -> None:
    for name, expected in EXPECTED_SENSES.items():
        f = FIXTURES / f"{name}.html"
        assert f.is_file(), f"missing fixture {f}"
        raw_html = f.read_text(encoding="utf-8")
        soup = BeautifulSoup(raw_html, "html.parser")
        assert len(soup.select("main section.prose-lg")) == expected, name
        # Selector boundary: non-entry card sections must not use prose-lg.
        linking_cards = [
            s for s in soup.find_all("section", class_="prose") if s.find("h2") is None
        ]
        assert linking_cards, f"expected prose-only related cards on {name}"
        entry_html = fixture_entry_html(f)
        assert entry_html, f"no entry_html extracted from {name}"
        assert "\t" not in entry_html and "\n" not in entry_html

        raw_line = f"{name}\t{entry_html}\n"
        tab = gen_tabfile_online.convert_text(raw_line)
        check_tabfile.check(tab)
        ansi = gen_tabfile_ansi.convert_text(tab)
        check_tabfile_ansi.check_roundtrip(tab, ansi)
        line = next(ln for ln in tab.splitlines() if ln.startswith(f"{name}\t"))
        assert 'class="hyphens-auto"' not in line
        assert line.split("\t")[1].startswith("<b>"), line[:120]
        assert tab.count("\n") == 2  # ##name header + 1 entry

        # Audit report is deterministic and records the reviewed Q1-Q7 decisions.
        with tempfile.TemporaryDirectory() as tmp:
            a1, a2 = Path(tmp) / "a1.md", Path(tmp) / "a2.md"
            gen_tabfile_online.convert_text(raw_line, a1)
            gen_tabfile_online.convert_text(raw_line, a2)
            assert a1.read_bytes() == a2.read_bytes()
            report = a1.read_text("utf-8")
            assert "Reviewed rule decisions (Q1-Q7)" in report
            assert "- [ ]" not in report


def check_finalized_text_rules() -> None:
    """Unit tests for reviewed rules R1-R8 and Q1-Q7 decisions."""
    html = (
        '<section class="prose-lg dark:prose-dark max-w-none">'
        '<div><h2><span class="hyphens-auto" lang="en">Test</span>'
        '<span class="pl-2">(v.)</span><span>(n.)</span></h2></div>'
        "<section><p>First &amp; <strong>bold</strong> <em>lat</em> "
        '<span class="x">span</span> <a href="/word/*bher-#etymonline_v_1">*bher-</a> '
        '<a href="/word/Yankee%20Doodle">YD</a> '
        '<a href="https://example.org/x">ext</a> '
        '<a href="//www.etymonline.com/search?sort=a&amp;q=from%3A1900">also from 1900</a></p>'
        '<blockquote>  quoted <i class="foreign notranslate">forma</i>  </blockquote>'
        '<div class="rounded-sm my-4"><img src="https://cdn.etymonline.com/chart/x.png"></div>'
        "<!-- comment --></section></section>"
        # Non-prose-lg card must be ignored (R1 scope).
        '<section class="prose lg:prose-lg"><p>Entries linking to Test</p></section>'
    )
    out = gen_tabfile_online.convert_text(f"Test\t{html}\n").split("\n")[1]
    word, _, meaning = out.partition("\t")
    assert word == "Test"
    # R2 header: headword + single space + green POS (multiple POS spans joined).
    assert meaning.startswith(
        '<b>Test</b> <span style="color:green;">(v.) (n.)</span><br><br>'
    )
    # R3 inline tags.
    assert "<strong>" not in meaning and "<b>bold</b>" in meaning
    assert "<em>" not in meaning and "<i>lat</i>" in meaning
    assert "<i>forma</i>" in meaning and 'class="' not in meaning
    assert "<span>" not in meaning and "span</span>" not in meaning
    # R4 crossref: fragment stripped, unquote, no bword://.
    assert '<a href="*bher-">*bher-</a>' in meaning
    assert '<a href="Yankee Doodle">YD</a>' in meaning
    assert "#etymonline_v_" not in meaning and "bword://" not in meaning
    # R5 external link unwrapped (href gone), search link kept as plain text (Q2).
    assert "example.org" not in meaning and "ext" in meaning
    assert "also from 1900" in meaning and "/search?" not in meaning
    # R6 chart image omitted (Q1).
    assert "<img" not in meaning and "cdn.etymonline.com" not in meaning
    # R7 blockquote kept and stripped; inline run separated by <br><br>, no spaces next to br.
    assert "<blockquote>quoted <i>forma</i></blockquote>" in meaning
    assert " <br>" not in meaning and "<br> " not in meaning
    # R8 no forbidden tags/entities/comments/leftover wrappers (Q1 excludes aside card too).
    assert "<div" not in meaning and "<section" not in meaning and "<p>" not in meaning
    assert "Entries linking to" not in meaning and "&amp;" not in meaning
    check_tabfile.check(f"Test\t{meaning}\n")

    # Multiple senses joined by <br><br>, no trailing attribution footer (Q4/Q5).
    sec = '<section class="prose-lg"><h2><span>w</span><span>(n.)</span></h2><p>def</p></section>'
    multi = (
        gen_tabfile_online.convert_text(f"w\t{sec}{sec}\n")
        .splitlines()[1]
        .split("\t", 1)[1]
    )
    assert multi == (
        '<b>w</b> <span style="color:green;">(n.)</span><br><br>def'
        "<br><br>"
        '<b>w</b> <span style="color:green;">(n.)</span><br><br>def'
    )

    # Spacer <p><br></p> and inline <br/> are normalized to <br> without triple breaks.
    spacer_html = (
        '<section class="prose-lg"><h2><span>d</span><span>(n.)</span></h2>'
        "<p>a<br/>b</p><p><br></p></section>"
    )
    spacer_out = (
        gen_tabfile_online.convert_text(f"d\t{spacer_html}\n")
        .splitlines()[1]
        .partition("\t")[2]
    )
    assert spacer_out.endswith("<br><br>a<br>b"), spacer_out
    assert "<br/>" not in spacer_out and "<br><br><br>" not in spacer_out

    # gen_patch online variant uses separate description file and bookname, single-line.
    import gen_patch

    with tempfile.TemporaryDirectory() as tmp:
        ifo = Path(tmp) / "t.ifo"
        ifo.write_bytes(
            b"bookname=etymonline-online\ndescription=old\r\nidxfilesize=1\n"
        )
        md = Path(tmp) / "desc.md"
        md.write_text("Source: online scrape\nSecond line © Harper\n", encoding="utf-8")
        gen_patch.patch_ifo(
            ifo,
            "w1-abcdef123456",
            bookname="etymonline-online",
            description_md=md,
        )
        raw_ifo = ifo.read_bytes()
        assert b"\r" not in raw_ifo
        desc_line = next(
            l for l in raw_ifo.decode().splitlines() if l.startswith("description=")
        )
        assert desc_line.startswith(
            "description=etymonline-online w1-abcdef123456 | Source: online scrape Second line"
        )
        assert "\n" not in desc_line.split("=", 1)[1]


def check_compare_online() -> None:
    fd = (
        "bear(1)|bear\tOld English <i>beran</i> to carry and endure and bring forth\n"
        "bear(2)|bear\tan animal mammal Ursidae\n"
        "run\tThe modern verb from Old English rinnan\n"
    )

    def entry(*bodies: str) -> str:
        secs = "".join(
            '<section class="prose-lg"><h2><span>w</span><span>(v.)</span></h2>'
            f"<p>{b}</p></section>"
            for b in bodies
        )
        return (
            gen_tabfile_online.convert_text(f"w\t{secs}\n")
            .splitlines()[1]
            .partition("\t")[2]
        )

    on = (
        "##name\tetymonline\n"
        f"bear\t{entry('Old English beran to carry bear endure', 'an animal mammal Ursidae')}\n"
        f"run\t{entry('rinnan run verb')}\n"
    )
    summary = compare_online.compare(
        on, fd, sample_words=["bear", "run", "absent"], min_words=2
    )
    assert summary["sample_requested"] == 3
    assert summary["online_found"] == 2 and summary["firedict_found"] == 2
    assert summary["both_found_compared"] == 2 and summary["artifact_leaks"] == 0
    assert summary["lowest_ratio_examples"][0]["online_senses"] >= 1

    bad_on = on.replace("Old English beran", "Just a moment...")
    try:
        compare_online.compare(bad_on, fd, sample_words=["bear"], min_words=1)
    except AssertionError:
        pass
    else:
        raise AssertionError("expected artifact leak detection")

    try:
        compare_online.compare(on, fd, sample_words=["bear"], min_words=2)
    except ValueError:
        pass
    else:
        raise AssertionError("expected min_words guard failure")


def check_edge_cases_and_db() -> None:
    # Word with '&' and crossref to it must survive unescape + ALLOWED_TAG checks.
    edge_html = (
        '<section class="prose-lg dark:prose-dark max-w-none">'
        "<div><h2><span>A &amp; B</span><span>(n.)</span></h2></div>"
        '<section><p>see <a class="crossreference" href="/word/a%20b">a b</a></p>'
        '<p><a href="https://example.com">ext</a></p></section></section>'
    )
    edge_tab = gen_tabfile_online.convert_text(f"A & B\t{edge_html}\n")
    check_tabfile.check(edge_tab)
    assert "<b>A & B</b>" in edge_tab, edge_tab
    assert '<a href="a b">a b</a>' in edge_tab, edge_tab
    assert "example.com" not in edge_tab, edge_tab

    # 429/5xx must raise TransientHttpError for backoff retry, not be marked empty.
    from types import SimpleNamespace

    class FakePage:
        def __init__(self, status: int) -> None:
            self.status = status

        def goto(self, url: str, **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(status=self.status)

        def evaluate(self, *args: object) -> dict[str, object]:
            return {"kind": "empty", "title": "Not Found", "h1": "Not Found"}

    for status in (429, 500, 502, 503):
        try:
            sync_online.fetch_one(FakePage(status), "https://example/word/x", 1)
        except sync_online.TransientHttpError:
            pass
        else:
            raise AssertionError(f"expected TransientHttpError for HTTP {status}")
    assert (
        sync_online.fetch_one(FakePage(404), "https://example/word/x", 1)["kind"]
        == "empty"
    )

    try:
        gen_tabfile_online.convert_text("bad-line-without-tab\n")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for malformed raw line")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        db_path = tmp_path / "state.sqlite3"
        sitemap_xml = tmp_path / "sitemap.xml"
        sitemap_xml.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
            "<url><loc>https://www.etymonline.com/word/bo%20tree</loc>"
            "<lastmod>2024-01-02T00:00:00Z</lastmod>"
            "<image:image><image:loc>https://cdn.etymonline.com/chart/x.jpg</image:loc>"
            "</image:image></url>"
            "<url><loc>https://www.etymonline.com/</loc></url>"
            "<url><loc>https://www.etymonline.com/word/%26</loc>"
            "<lastmod>2024-02-03T00:00:00Z</lastmod></url>"
            "</urlset>",
            encoding="utf-8",
        )

        with sync_online.DB(db_path) as db:
            n, digest = sync_online.import_sitemap(db, sitemap_xml, "https://s")
            assert n == 2, n
            assert len(digest) == 64
            rows = db.conn.execute(
                "SELECT word, slug, lastmod, status FROM entries ORDER BY word"
            ).fetchall()
            words = {r[0] for r in rows}
            assert words == {"bo tree", "&"}, words
            assert all(r[3] == "new" for r in rows)
            assert not any("chart" in r[1] for r in rows)

            # Mark one done with HTML, one still new: export only includes done.
            db.save_entry_html("bo tree", edge_html, 1, 200, "https://s/word/bo%20tree")
            db.set_kv("playwright_version", "test-pw")
            db.set_kv("browser_version", "test-browser")
            db.commit()

            v1, raw1, jl1, man1 = sync_online.build_export(db)
            v2, raw2, jl2, man2 = sync_online.build_export(db)
            assert v1 == v2 and raw1 == raw2 and jl1 == jl2 and man1 == man2
            assert man1["source_base_url"] == sync_online.BASE_URL
            assert man1["playwright_version"] == "test-pw"
            assert man1["sitemap_sha256"] == digest
            assert man1["word_count"] == 1 and man1["sense_count"] == 1
            assert raw1.startswith(b"##name\tetymonline\n")

            # CLI export is byte-identical to direct build_export.
            out_dir = tmp_path / "out"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "sync_online.py"),
                    "--db",
                    str(db_path),
                    "export",
                    "--out-dir",
                    str(out_dir),
                ],
                check=True,
                capture_output=True,
            )
            cli_raw = out_dir / f"etymonline-online-{v1}.raw.txt"
            assert cli_raw.read_bytes() == raw1
            cli_html = out_dir / f"etymonline-online-{v1}.txt"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "gen_tabfile_online.py"),
                    str(cli_raw),
                    str(cli_html),
                    "--audit",
                    str(out_dir / "audit.md"),
                ],
                check=True,
                capture_output=True,
            )
            check_tabfile.check(cli_html.read_text(encoding="utf-8"))
            assert (out_dir / "audit.md").is_file()

            # Re-import with unchanged lastmod keeps 'done'; changed lastmod resets 'new'.
            sync_online.import_sitemap(db, sitemap_xml, "https://s")
            status = db.conn.execute(
                "SELECT status FROM entries WHERE word='bo tree'"
            ).fetchone()[0]
            assert status == "done"
            sitemap_xml.write_text(
                sitemap_xml.read_text(encoding="utf-8").replace(
                    "2024-01-02T00:00:00Z", "2025-01-02T00:00:00Z"
                ),
                encoding="utf-8",
            )
            sync_online.import_sitemap(db, sitemap_xml, "https://s")
            row = db.conn.execute(
                "SELECT status, lastmod FROM entries WHERE word='bo tree'"
            ).fetchone()
            assert row == ("new", "2025-01-02T00:00:00Z"), row

        for bad_version in ("Bad Version", "1/x", "", "..a"):
            with sync_online.DB(db_path) as db:
                try:
                    sync_online.build_export(db, bad_version)
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"accepted bad version {bad_version!r}")

        assert json.loads(json.dumps(man1))["version"] == v1


def main() -> None:
    check_fixtures_to_tabfile()
    check_finalized_text_rules()
    check_compare_online()
    check_edge_cases_and_db()
    print("OK: online scraper DB/export/Tabfile conversion and text-rule checks")


if __name__ == "__main__":
    main()
