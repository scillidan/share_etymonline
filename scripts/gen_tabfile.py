# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
# Authors: GPT-4o mini🧙, scillidan🤡
# Usage: uv run scripts/gen_tabfile.py <input_file> <output_file>

import re
import sys
from html import unescape
from pathlib import Path


def match_remove(text):
    # Remove ANSI control character U+0085 (NEL)
    text = text.replace("\x85", "")

    # Remove "bword://" from <a ...>
    def rm_bword(m):
        url = m.group(1)
        inner_text = m.group(2)
        url = url.removeprefix("bword://")
        return f'<a href="{url}">{inner_text}</a>'

    text = re.sub(r'<a href="([^"]+)">(.*?)</a>', rm_bword, text, flags=re.DOTALL)
    # Remove <dd></dd>
    text = re.sub(r"</?dd>", "", text)
    # Remove <dt>...</dt>
    text = re.sub(r"<dt>.*?</dt>", "", text, flags=re.DOTALL)
    # Unwrap right-aligned x-small citation paragraph
    text = re.sub(
        r'<p style="font-style:\s*normal;\s*font-size:\s*x-small;\s*text-align:\s*right">(.*?)</p>',
        r"\1",
        text,
        flags=re.DOTALL,
    )
    # Remove empty <span></span>
    text = re.sub(r"<span[^>]*>\s*</span>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = text.replace("\\n", "<br>")
    # Normalize all <br> variants and collapse repeated <br>
    text = re.sub(r"<br\s*/?>", "<br>", text, flags=re.IGNORECASE)
    text = re.sub(r"(<br>\s*)+", "<br>", text)
    # Replace repeated spaces with one space
    return re.sub(r" {2,}", " ", text)


def match_replace(text):
    color_pattern = re.compile(
        r'<span\s+style="[^"]*color\s*:\s*#47A\s*;?[^"]*">(.*?)</span>',
        flags=re.DOTALL | re.IGNORECASE,
    )

    def replace_span(match: re.Match) -> str:
        return f'<span style="color:green;">{match.group(1)}</span>'

    return color_pattern.sub(replace_span, text)


def match_convert(text):
    # Convert <ol></ol> to a numbering list separated by <br><br>
    def repl(match):
        li_tags = re.findall(
            r"<li>(.*?)</li>", match.group(1), flags=re.DOTALL | re.IGNORECASE
        )
        items = [f"{i + 1}. {item.strip()}" for i, item in enumerate(li_tags)]
        return "<br><br>".join(items)

    return re.sub(r"<ol>(.*?)</ol>", repl, text, flags=re.DOTALL | re.IGNORECASE)


def format(line):
    if "\t" not in line:
        return line.strip()
    parts = line.split("\t", 1)
    word = parts[0]
    meaning = parts[1].strip()

    meaning = match_remove(meaning)
    meaning = match_replace(meaning)
    meaning = match_convert(meaning)
    meaning = unescape(meaning)
    meaning = meaning.strip()

    return f"{word}\t{meaning}"


def convert_text(content: str) -> str:
    # Split only on LF so NEL (U+0085) stays in its entry and is removed by match_remove.
    lines = content.split("\n")
    trailing = bool(lines) and lines[-1] == ""
    if trailing:
        lines.pop()
    if lines == [""]:
        lines = []
    result = "\n".join(format(line) for line in lines)
    if trailing and result:
        result += "\n"
    return result


def main():
    if len(sys.argv) != 3:
        print(f"Usage: python {sys.argv[0]} <input_file> <output_file>")
        sys.exit(1)
    input_file = Path(sys.argv[1])
    output_file = Path(sys.argv[2])

    with open(input_file, "r", encoding="utf-8") as f:
        content = f.read()
    result = convert_text(content)
    output_file.write_bytes(result.encode("utf-8"))


if __name__ == "__main__":
    main()
