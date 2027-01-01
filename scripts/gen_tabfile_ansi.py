# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
# Usage: uv run scripts/gen_tabfile_ansi.py <input_file> <output_file>

import re
import sys
from pathlib import Path

CONVERT_DICT = {
    "<blockquote>": "    ",
    "</blockquote>": "",
    "<br>": r"\n",
    '<span style="color:green;">': "\033[32m",
    '<span style="color: #47A">': "\033[32m",
    "</span>": "\033[0m",
    "<i>": "\033[3m",
    "</i>": "\033[0m",
    "<b>": "\033[1m",
    "</b>": "\033[0m",
    "<strong>": "\033[1m",
    "</strong>": "\033[0m",
    "<hr/>": r"\n",
    "<p>": r"\n",
    "</p>": "",
}


def convert(text):
    for html, ansi in CONVERT_DICT.items():
        text = text.replace(html, ansi)

    text = re.sub(r"<span[^>]*>", "", text)

    # Emit literal \n (like <br>) rather than a real newline inside a Tabfile entry.
    text = re.sub(r"</?table[^>]*>", r"\\n", text)
    text = re.sub(r"</?tr[^>]*>", r"\\n", text)
    text = re.sub(r"</?td[^>]*>", " ", text)

    def convert_link(match):
        return f"\033[4;34m{match.group(1)}\033[0m"

    text = re.sub(r'<a\s+href="([^"]*)">(.*?)</a>', convert_link, text, flags=re.DOTALL)
    return re.sub(r"<[^>]+>", "", text)


def convert_text(content: str) -> str:
    return convert(content)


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
