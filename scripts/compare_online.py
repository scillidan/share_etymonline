# /// script
# requires-python = ">=3.11"
# dependencies = ["beautifulsoup4"]
# ///
"""Compare an online export Tabfile with the FireDict baseline Tabfile.

Usage:
  uv run scripts/compare_online.py --online data/etymonline-online-<ver>.txt \
    --firedict data/etymonline-w46133.txt --words sample-words.txt \
    --manifest download/.../etymonline-online-<ver>.manifest.json --out report.md
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

FORBIDDEN_PATTERNS = (
    "Just a moment",
    "请稍候",
    "__cf_chl",
    "Entries linking to",
    "More to explore",
    "div-gpt-ad",
)


def parse_tabfile(text: str) -> list[tuple[str, str]]:
    rows = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        word, sep, meaning = line.partition("\t")
        if sep:
            rows.append((word, meaning))
    return rows


def build_firedict_index(rows: list[tuple[str, str]]) -> dict[str, list[str]]:
    """Map casefolded key parts (with and without trailing '(N)') to meanings."""
    idx: dict[str, list[str]] = {}
    for key, meaning in rows:
        for part in key.split("|"):
            part = part.strip()
            for variant in {part, re.sub(r"\(\d+\)$", "", part)}:
                if variant:
                    bucket = idx.setdefault(variant.casefold(), [])
                    if meaning not in bucket:
                        bucket.append(meaning)
    return idx


def plain_len(html: str) -> int:
    return len(" ".join(BeautifulSoup(html, "html.parser").get_text(" ").split()))


def sense_count_online(html: str) -> int:
    # Online converter only emits <span style="color:green;"> for POS headers (R2).
    return html.count('<span style="color:green;">')


def quantiles(values: list[float]) -> dict[str, float]:
    s = sorted(values)
    n = len(s)

    def pct(p: float) -> float:
        return s[min(n - 1, int(p * n))]

    return {
        "min": s[0],
        "p10": pct(0.10),
        "median": pct(0.50),
        "p90": pct(0.90),
        "max": s[-1],
        "mean": sum(s) / n,
    }


def compare(
    online_text: str,
    firedict_text: str,
    sample_words: list[str] | None = None,
    min_words: int = 200,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    online_rows = parse_tabfile(online_text)
    fd_rows = parse_tabfile(firedict_text)
    online_map = {w.casefold(): (w, m) for w, m in online_rows}
    fd_index = build_firedict_index(fd_rows)

    leaks = []
    for w, m in online_rows:
        for pat in FORBIDDEN_PATTERNS:
            if pat in m:
                leaks.append(f"{w}: {pat}")
    if leaks:
        raise AssertionError(
            f"online Tabfile contains non-entry artifacts: {leaks[:5]}"
        )

    targets = (
        [w for w in sample_words if w.strip()]
        if sample_words is not None
        else [w for w, _ in online_rows]
    )
    online_found = sum(1 for w in targets if w.casefold() in online_map)
    firedict_found = sum(1 for w in targets if w.casefold() in fd_index)

    pairs = []
    for w in targets:
        o = online_map.get(w.casefold())
        fd_defs = fd_index.get(w.casefold())
        if not o or not fd_defs:
            continue
        oname, ohtml = o
        olen = plain_len(ohtml)
        flen = sum(plain_len(m) for m in fd_defs)
        osenses = sense_count_online(ohtml)
        pairs.append(
            {
                "word": oname,
                "online_chars": olen,
                "firedict_chars": flen,
                "ratio": round(olen / max(1, flen), 3),
                "online_senses": osenses,
                "firedict_homographs": len(fd_defs),
            }
        )

    if len(pairs) < min_words:
        raise ValueError(
            f"only {len(pairs)} words present in both sources; need >= {min_words}"
        )

    ratios = [p["ratio"] for p in pairs]
    low = sorted(pairs, key=lambda p: p["ratio"])[:15]
    summary = {
        "provenance": provenance or {},
        "sample_requested": len(targets),
        "online_found": online_found,
        "firedict_found": firedict_found,
        "both_found_compared": len(pairs),
        "artifact_leaks": len(leaks),
        "ratio_online_over_firedict_text_len": {
            k: round(v, 3) for k, v in quantiles(ratios).items()
        },
        "online_at_least_firedict_len": sum(1 for r in ratios if r >= 1.0),
        "online_shorter_than_half": sum(1 for r in ratios if r < 0.5),
        "mean_online_senses": round(
            sum(p["online_senses"] for p in pairs) / len(pairs), 3
        ),
        "mean_firedict_homographs": round(
            sum(p["firedict_homographs"] for p in pairs) / len(pairs), 3
        ),
        "lowest_ratio_examples": low,
        "lowest_ratio_lt_0_3": [p for p in pairs if p["ratio"] < 0.3],
    }
    return summary


def render_markdown(summary: dict[str, Any]) -> str:
    prov = summary["provenance"]
    rq = summary["ratio_online_over_firedict_text_len"]
    lines = [
        "# Online sample vs FireDict w46133 comparison",
        "",
        f"- source_base_url: `{prov.get('source_base_url', '-')}`",
        f"- version: `{prov.get('version', '-')}` (replay source is a sample substitute, not live-latest data)",
        f"- online word_count / sense_count: `{prov.get('word_count', '-')}` / `{prov.get('sense_count', '-')}`",
        "",
        "| metric | value |",
        "| --- | --- |",
        f"| sample words requested | {summary['sample_requested']} |",
        f"| found in online export | {summary['online_found']} |",
        f"| found in FireDict w46133 | {summary['firedict_found']} |",
        f"| present in both (compared) | {summary['both_found_compared']} |",
        f"| non-entry artifact leaks (CF/sidebar/chart) | {summary['artifact_leaks']} |",
        f"| mean senses (online) vs mean homographs (FireDict) | {summary['mean_online_senses']} vs {summary['mean_firedict_homographs']} |",
        f"| online text >= FireDict text length | {summary['online_at_least_firedict_len']} |",
        f"| online text < 50% of FireDict length | {summary['online_shorter_than_half']} |",
        "",
        "## Definition text-length ratio (plain text, online / FireDict)",
        "",
        f"min={rq['min']}, p10={rq['p10']}, median={rq['median']}, mean={rq['mean']}, p90={rq['p90']}, max={rq['max']}",
        "",
        "Note: FireDict w46133 is a 2016 snapshot; live/Wayback 2025 pages reflect ~9 years of editorial additions/revisions, and FireDict merges synonyms via `.syn` rows. Length ratios are a screening signal, not a 1:1 diff.",
        "",
        "## 15 lowest text-length ratios (manual inspection list)",
        "",
        "| word | online chars | FireDict chars | ratio | online senses | FireDict homographs |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for p in summary["lowest_ratio_examples"]:
        lines.append(
            f"| {p['word']} | {p['online_chars']} | {p['firedict_chars']} | {p['ratio']} | {p['online_senses']} | {p['firedict_homographs']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", type=Path, required=True)
    parser.add_argument("--firedict", type=Path, required=True)
    parser.add_argument("--words", type=Path, default=None)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--min-words", type=int, default=200)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    prov = {}
    if args.manifest:
        prov = json.loads(args.manifest.read_text(encoding="utf-8"))
    words = (
        args.words.read_text(encoding="utf-8-sig").splitlines() if args.words else None
    )
    summary = compare(
        args.online.read_text(encoding="utf-8"),
        args.firedict.read_text(encoding="utf-8"),
        sample_words=words,
        min_words=args.min_words,
        provenance=prov,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_markdown(summary), encoding="utf-8", newline="\n")
    if args.json_out:
        args.json_out.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    print(
        f"compare_online: compared {summary['both_found_compared']} words, "
        f"median ratio={summary['ratio_online_over_firedict_text_len']['median']} -> {args.out}"
    )


if __name__ == "__main__":
    main()
