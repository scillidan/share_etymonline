# /// script
# requires-python = ">=3.9"
# dependencies = ["beautifulsoup4"]
# ///
"""Convert online-scraped raw Tabfile (from sync_online.py export) to HTML Tabfile.

Usage: uv run scripts/gen_tabfile_online.py <input.raw.txt> <output.txt> [--audit rules.md]

Text rules are finalized per the Q1-Q7 review; pass --audit to
write a separate per-rule before/after audit report with the reviewed decisions.
"""

from __future__ import annotations

import argparse
import re
import sys
from html import escape, unescape
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_tabfile

RULES = [
    ("R1-scope", "entry scope", "keep only section.prose-lg senses from entry_html"),
    (
        "R2-header",
        "sense header",
        (
            '<h2><span class="hyphens-auto">w</span><span>(n.)</span></h2> -> '
            '<b>w</b> <span style="color:green;">(n.)</span>'
        ),
    ),
    (
        "R3-inline",
        "inline tags",
        "<i> kept (class stripped); <strong> -> <b>; generic <span> unwrapped",
    ),
    (
        "R4-crossref",
        "internal crossref links",
        'a[href="/word/<slug>"] -> <a href="<unquoted word>">',
    ),
    (
        "R5-other-links",
        "search & external links",
        '"/search?" links (also-from) unwrapped to plain text; external <a> unwrapped',
    ),
    ("R6-images", "chart images", "<img> omitted (not in ALLOWED_TAG; Q1)"),
    (
        "R7-blocks",
        "<p> / <blockquote> layout",
        "<p> unwrapped into blocks; <blockquote> kept; blocks joined with <br><br> (<br/> normalized)",
    ),
    (
        "R8-cleanup",
        "layout wrappers / comments / entities",
        "<div>/<section> unwrapped, comments & attrs stripped, html.unescape at end",
    ),
]

DECISIONS = [
    "Q1 chart <img>: omitted (no long CDN URLs in entries or ANSI output).",
    "Q2 'also from <date>': kept as plain text (search link and svg arrow unwrapped).",
    'Q3 crossref href: "<unquoted word>" without fragment and without bword:// (matches legacy gen_tabfile.py and ANSI href display).',
    "Q4 separator: <br><br> between senses and paragraphs (matches gen_tabfile.py <ol> spacing).",
    "Q5 attribution: no per-entry footer line; copyright/source lives in .ifo description via gen_patch.py.",
    "Q6 source description: legacy data/description.md untouched; online builds use data/description_online.md via gen_patch.py --description-md.",
    "Q7 headword: one Tabfile row per /word/<slug> page with field 0 = unquote(slug) case preserved; senses merged inside; lookup verified with sdcv.",
]


def norm_text_nodes(root: Tag) -> None:
    for s in list(root.find_all(string=True)):
        if isinstance(s, NavigableString):
            collapsed = re.sub(r"\s+", " ", str(s))
            s.replace_with(collapsed)


def outer_html(el: object, limit: int = 220) -> str:
    s = str(el).replace("\n", " ")
    return s if len(s) <= limit else s[: limit - 3] + "..."


class TabfileBuilder:
    def __init__(self) -> None:
        self.stats = {
            "senses": 0,
            "img_removed": 0,
            "search_links_unwrapped": 0,
            "external_links_unwrapped": 0,
            "crossref_links_rewritten": 0,
            "generic_spans_unwrapped": 0,
            "strong_converted": 0,
            "em_converted": 0,
        }
        self.examples: dict[str, tuple[str, str]] = {}

    def note(self, rule_id: str, before: str, after: str) -> None:
        if rule_id not in self.examples:
            self.examples[rule_id] = (before, after)

    def sense_html(self, sec: Tag) -> str:
        clone = BeautifulSoup(str(sec), "html.parser").find("section")
        assert clone is not None
        self.stats["senses"] += 1

        # Capture before-snippets before mutation for audit.
        h2 = clone.find("h2")
        h2_before = outer_html(h2) if h2 is not None else ""
        bq = clone.find("blockquote")
        bq_before = outer_html(bq) if bq is not None else ""
        first_i = clone.find("i")
        i_before = outer_html(first_i, 80) if first_i is not None else ""
        first_cross = next(
            (a for a in clone.find_all("a") if re.search(r"/word/", a.get("href", ""))),
            None,
        )
        cross_before = outer_html(first_cross) if first_cross is not None else ""
        first_img = clone.find("img")
        img_before = outer_html(first_img) if first_img is not None else ""
        first_search = next(
            (a for a in clone.find_all("a") if "/search?" in a.get("href", "")),
            None,
        )
        search_before = outer_html(first_search) if first_search is not None else ""
        search_text = (
            first_search.get_text(" ", strip=True) if first_search is not None else ""
        )

        for tag in clone.find_all(["script", "style", "noscript", "svg"]):
            tag.decompose()
        for c in clone.find_all(string=lambda t: isinstance(t, Comment)):
            c.extract()

        imgs = clone.find_all("img")
        self.stats["img_removed"] += len(imgs)
        for img in imgs:
            img.decompose()

        for a in list(clone.find_all("a")):
            href = a.get("href", "")
            if "/search?" in href:
                a.unwrap()
                self.stats["search_links_unwrapped"] += 1

        if h2 is not None:
            spans = h2.find_all("span")
            hw = (
                spans[0].get_text(strip=True) if spans else h2.get_text(" ", strip=True)
            )
            pos = (
                " ".join(
                    s.get_text(strip=True) for s in spans[1:] if s.get_text(strip=True)
                )
                if len(spans) > 1
                else ""
            )
            parent_div = h2.parent
            h2.decompose()
            if (
                parent_div is not None
                and isinstance(parent_div, Tag)
                and parent_div.name == "div"
                and not parent_div.find(["p", "blockquote", "section"])
                and not parent_div.get_text(strip=True)
            ):
                parent_div.decompose()
        else:
            hw, pos = "", ""

        generic_spans = clone.find_all("span")
        self.stats["generic_spans_unwrapped"] += len(generic_spans)
        for sp in generic_spans:
            sp.unwrap()

        strongs = clone.find_all("strong")
        self.stats["strong_converted"] += len(strongs)
        for st in strongs:
            st.name = "b"

        ems = clone.find_all("em")
        self.stats["em_converted"] += len(ems)
        for em in ems:
            em.name = "i"

        for a in list(clone.find_all("a")):
            href = a.get("href", "")
            m = re.search(r"/word/([^/?#]+)", href)
            if m:
                target = (
                    unquote(m.group(1))
                    .replace('"', "%22")
                    .replace("<", "%3C")
                    .replace(">", "%3E")
                )
                a.attrs = {"href": target}
                self.stats["crossref_links_rewritten"] += 1
            else:
                a.unwrap()
                self.stats["external_links_unwrapped"] += 1

        for t in clone.find_all(["div", "section"]):
            t.unwrap()
        norm_text_nodes(clone)
        for t in clone.find_all(True):
            if t.name == "a" and "href" in t.attrs:
                t.attrs = {"href": t.attrs["href"]}
            else:
                t.attrs = {}

        # Build blocks: <p> -> text block, <blockquote> -> kept blockquote, inline runs.
        blocks: list[str] = []
        inline_run: list[str] = []

        def flush_inline() -> None:
            text = "".join(inline_run).strip()
            inline_run.clear()
            if text:
                blocks.append(text)

        for child in list(clone.contents):
            if isinstance(child, NavigableString):
                if str(child).strip():
                    inline_run.append(str(child))
                continue
            if not isinstance(child, Tag):
                continue
            inner = re.sub(r"<br\s*/?>", "<br>", child.decode_contents())
            # Strip edge <br> so spacer <p><br></p> vanishes and blocks don't double-break.
            inner = re.sub(r"^(?:\s*<br>)+|(?:<br>\s*)+$", "", inner).strip()
            if child.name == "p":
                flush_inline()
                if inner:
                    blocks.append(inner)
            elif child.name == "blockquote":
                flush_inline()
                if inner:
                    blocks.append(f"<blockquote>{inner}</blockquote>")
            else:
                inline_run.append(str(child))
        flush_inline()

        head = f"<b>{escape(hw, quote=False)}</b>"
        if pos:
            head += f' <span style="color:green;">{escape(pos, quote=False)}</span>'
        if blocks:
            joined = "<br><br>".join(blocks)
            # Drop spaces immediately around <br> (keeps blockquote indent in ANSI clean).
            joined = re.sub(r"\s*(<br>)\s*", r"\1", joined)
            joined = re.sub(r"(?:<br>){3,}", "<br><br>", joined)
            body = f"{head}<br><br>{joined}" if hw else joined
        else:
            body = head

        parsed_body = BeautifulSoup(body, "html.parser")
        if h2_before:
            self.note("R2-header", h2_before, head)
        if i_before:
            after_i = parsed_body.find("i")
            self.note("R3-inline", i_before, str(after_i) if after_i else i_before)
        if bq_before:
            found_bq = parsed_body.find("blockquote")
            self.note(
                "R7-blocks", bq_before, outer_html(found_bq) if found_bq else body
            )
        if cross_before:
            m = re.search(r"/word/([^/?#]+)", cross_before)
            if m:
                target = unquote(m.group(1))
                after_a = parsed_body.find("a", href=target)
                self.note(
                    "R4-crossref",
                    cross_before,
                    str(after_a) if after_a is not None else body,
                )
        if img_before:
            self.note("R6-images", img_before, "(removed)")
        if search_before:
            self.note(
                "R5-other-links", search_before, f"(plain text kept: {search_text})"
            )
        return body

    def convert_entry(self, word: str, entry_html: str) -> str:
        soup = BeautifulSoup(entry_html, "html.parser")
        senses = soup.find_all("section", class_="prose-lg")
        if not senses:
            raise ValueError(f"entry_html for {word!r} has no section.prose-lg")
        parts = [self.sense_html(sec) for sec in senses]
        body = "<br><br>".join(parts)
        return unescape(body).strip()


def convert_text(content: str, audit_path: Path | None = None) -> str:
    builder = TabfileBuilder()
    out_lines = ["##name\tetymonline"]
    for lineno, line in enumerate(content.split("\n"), 1):
        if not line:
            continue
        if line.startswith("#"):
            continue
        word, sep, html = line.partition("\t")
        if not sep or not word.strip():
            raise ValueError(f"line {lineno}: expected '<word>\\t<entry_html>'")
        out_lines.append(f"{word.strip()}\t{builder.convert_entry(word, html)}")

    result = "\n".join(out_lines) + "\n"
    check_tabfile.check(result)

    if audit_path is not None:
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.write_text(
            build_audit_report(builder), encoding="utf-8", newline="\n"
        )
    return result


def build_audit_report(builder: TabfileBuilder) -> str:
    lines = [
        "# Online HTML -> Project Tabfile: text-rule audit (reviewed)",
        "",
        "Generated by `scripts/gen_tabfile_online.py --audit ...` (deterministic for a given raw export).",
        "",
        "## Stats on this input",
        "",
        "| metric | count |",
        "| --- | --- |",
    ]
    for k, v in builder.stats.items():
        lines.append(f"| {k} | {v} |")
    lines += [
        "",
        "## Applied prototype rules and real before/after samples",
        "",
        "| Rule | Scope | Prototype action | Real before | Real after |",
        "| --- | --- | --- | --- | --- |",
    ]
    for rule_id, scope, action in RULES:
        before, after = builder.examples.get(
            rule_id, ("-", "(not triggered on this input)")
        )
        if rule_id == "R1-scope":
            before = after = "main section.prose-lg (verified at Playwright extraction)"
        lines.append(f"| {rule_id} | {scope} | {action} | `{before}` | `{after}` |")

    lines += ["", "## Reviewed rule decisions (Q1-Q7)", ""]
    lines += [f"- {d}" for d in DECISIONS]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--audit", type=Path, default=None)
    args = parser.parse_args()

    content = args.input.read_text(encoding="utf-8")
    result = convert_text(content, args.audit)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(result.encode("utf-8"))
    print(f"gen_tabfile_online: {args.input} -> {args.output}")


if __name__ == "__main__":
    main()
