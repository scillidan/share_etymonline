# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Set StarDict description from etymonline, version and data/description.md."""

import argparse
import re
from pathlib import Path

BOOKNAME = "etymonline"
DESCRIPTION_MD = Path(__file__).resolve().parent.parent / "data" / "description.md"


def make_description(
    version: str,
    description_md: Path = DESCRIPTION_MD,
    bookname: str = BOOKNAME,
) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", version):
        raise ValueError(f"invalid internal version: {version!r}")
    if ".." in version:
        raise ValueError(f"invalid internal version: {version!r}")
    body = " ".join(description_md.read_text(encoding="utf-8").split())
    if not body:
        raise ValueError(f"empty description source: {description_md}")
    return f"{bookname} {version} | {body}"


def patch_ifo(
    ifo: Path,
    version: str,
    *,
    bookname: str = BOOKNAME,
    description_md: Path = DESCRIPTION_MD,
) -> None:
    description = make_description(version, description_md, bookname)
    lines = ifo.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line.startswith("description="):
            lines[index] = f"description={description}"
            break
    else:
        lines.append(f"description={description}")
    ifo.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ifo", type=Path)
    parser.add_argument("version")
    parser.add_argument("--bookname", default=BOOKNAME)
    parser.add_argument("--description-md", type=Path, default=DESCRIPTION_MD)
    args = parser.parse_args()
    try:
        patch_ifo(
            args.ifo,
            args.version,
            bookname=args.bookname,
            description_md=args.description_md,
        )
    except (OSError, UnicodeError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
