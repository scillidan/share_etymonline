# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""etymonline-specific conversion, Tabfile and .ifo description checks."""

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import check_tabfile
import check_tabfile_ansi
import gen_patch
import gen_tabfile
import gen_tabfile_ansi


def assert_raises(fn, *args, category=None):
    try:
        fn(*args)
    except ValueError as error:
        if category is not None and f"[{category}]" not in str(error):
            raise AssertionError(
                f"expected [{category}] in error from {fn.__name__}, got: {error}"
            ) from error
        return
    raise AssertionError(f"expected ValueError from {fn.__name__}{args!r}")


def check_rules() -> None:
    assert gen_tabfile.match_remove("\x85a") == "a"
    assert (
        gen_tabfile.match_remove('<a href="bword://them">them</a>')
        == '<a href="them">them</a>'
    )
    assert gen_tabfile.match_remove("<dt>w</dt><dd><b>x</b></dd>") == "<b>x</b>"
    assert (
        gen_tabfile.match_remove(
            '<p style="font-style: normal; font-size: x-small; text-align: right">[cite]</p>'
        )
        == "[cite]"
    )
    assert gen_tabfile.match_remove("<span>  </span><span>x</span>") == "<span>x</span>"
    assert gen_tabfile.match_remove("a\\n<br/><BR />  <br> b  c") == "a<br>b c"
    assert (
        gen_tabfile.match_replace('<span style="color: #47A">day</span>')
        == '<span style="color:green;">day</span>'
    )
    assert (
        gen_tabfile.match_convert("<ol><li> one </li><li>two</li></ol>")
        == "1. one<br><br>2. two"
    )
    assert (
        gen_tabfile.format(
            'word\t<dt>w</dt><dd>  A &amp; B <span style="color: #47A"> q </span>\\n<ol><li>one</li></ol> </dd>  '
        )
        == 'word\tA & B <span style="color:green;"> q </span><br>1. one'
    )
    assert gen_tabfile.format("  plain text  ") == "plain text"
    assert (
        gen_tabfile.convert_text("w1\t<b>a</b>\x85b\nw2\tc<br/>d\n")
        == "w1\t<b>a</b>b\nw2\tc<br>d\n"
    )
    assert "\r" not in gen_tabfile.convert_text("w\t<x>\r\nz\t<y>\r\n")

    ansi = gen_tabfile_ansi.convert
    assert ansi("<blockquote>x</blockquote><br>y") == "    x\\ny"
    assert ansi('<span style="color:green;">g</span>') == "\x1b[32mg\x1b[0m"
    assert ansi('<span style="color: #47A">g</span>') == "\x1b[32mg\x1b[0m"
    assert ansi("<i>i</i><b>b</b><strong>s</strong>") == (
        "\x1b[3mi\x1b[0m\x1b[1mb\x1b[0m\x1b[1ms\x1b[0m"
    )
    assert ansi("<hr/>") == r"\n"
    assert ansi("<p>x</p>") == r"\nx"
    assert ansi('<span class="other">t</span>') == "t\x1b[0m"
    assert ansi("<table><tr><td>a</td><td>b</td></tr></table>") == (r"\n\n a  b \n\n")
    assert "\n" not in ansi("<table><tr><td>a</td></tr></table>")
    # Baseline link rule colors match.group(1), the href URL (bword:// already removed):
    assert ansi('<a href="word">shown</a>') == "\x1b[4;34mword\x1b[0m"
    assert ansi("<div>keep</div>") == "keep"

    html_line = gen_tabfile.format(
        'word\t<dt>w</dt><dd><span style="color: #47A">etym</span><br/>see <i>orig</i></dd>'
    )
    ansi_line = gen_tabfile_ansi.convert(html_line)
    assert (
        html_line == 'word\t<span style="color:green;">etym</span><br>see <i>orig</i>'
    )
    assert ansi_line == "word\t\x1b[32metym\x1b[0m\\nsee \x1b[3morig\x1b[0m"

    for line in (
        'alpha\t<dt>alpha</dt><dd><span style="color: #47A">first</span> letter &amp; sign<br/>next</dd>',
        'beta\t<ol><li>one</li><li>two</li></ol> <a href="bword://alpha">alpha</a>',
    ):
        html = gen_tabfile.format(line)
        assert gen_tabfile_ansi.convert(html) == ansi(html)


def check_tabfiles_and_ifo() -> None:
    for obsolete in ("build.py", "check.py", "text_format.py", "html_to_ansi.py"):
        assert not (SCRIPTS / obsolete).exists(), (
            f"obsolete script still present: {obsolete}"
        )

    assert_raises(check_tabfile.check, "", category="no-entries")
    assert_raises(check_tabfile.check, "##name\tetymonline\n", category="no-entries")
    assert_raises(check_tabfile.check, "word-only\n", category="entry-fields")
    assert_raises(check_tabfile.check, "\tdefinition\n", category="entry-empty")
    assert_raises(check_tabfile.check, "word\t\n", category="entry-empty")
    assert_raises(check_tabfile.check, "word\tdef\textra\n", category="entry-fields")
    assert_raises(check_tabfile.check, "word\tbad\x1b[31m\n", category="ansi-escape")
    assert_raises(check_tabfile.check, "word\tdef\r\n", category="crlf")
    for bad_html in (
        "word\t<div>x</div>\n",
        "word\t< font>bad</ font>\n",
        "word\t<br/>x\n",
        "word\t<a\n",
        "word\t<!-- comment -->\n",
        "#meta <font>x</font>\nword\tok\n",
    ):
        assert_raises(check_tabfile.check, bad_html, category="html-tag")
    assert_raises(check_tabfile.check, "word\ta&nbsp;b\n", category="html-entity")
    assert_raises(check_tabfile.check, "word\ta\\nb\n", category="literal-backslash-n")
    check_tabfile.check(
        '##name\tetymonline\nword\t<span style="color:green;">a</span><br><i>b</i> <related:>c</related:>\n'
    )

    check_tabfile_ansi.check_ansi("word\t\x1b[32mg\x1b[0m\\n\x1b[4;34murl\x1b[0m\n")
    for bad_ansi in (
        "word\t<br>bad\n",
        "word\t<i>bad</i>\n",
        "word\t<span class='x'>bad</span>\n",
    ):
        assert_raises(check_tabfile_ansi.check_ansi, bad_ansi, category="html-tag")
    for bad_esc in (
        "word\tlone \x1b esc\n",
        "word\tincomplete \x1b[31\n",
        "word\tnon-sgr \x1b[2J clear\n",
    ):
        assert_raises(check_tabfile_ansi.check_ansi, bad_esc, category="ansi-escape")
    assert_raises(check_tabfile_ansi.check_ansi, "word\tdef\r\n", category="crlf")

    good_html = 'word\t<span style="color:green;">one</span><br>two\nsecond\t<i>x</i>\n'
    good_ansi = gen_tabfile_ansi.convert(good_html)
    check_tabfile_ansi.check_roundtrip(good_html, good_ansi)
    assert_raises(
        check_tabfile_ansi.check_roundtrip,
        good_html,
        good_ansi.replace(r"\n", "<br>"),
        category="roundtrip-conversion",
    )
    assert_raises(
        check_tabfile_ansi.check_roundtrip,
        good_html,
        good_ansi + "extra\tline\n",
        category="roundtrip-line-count",
    )
    assert_raises(
        check_tabfile_ansi.check_roundtrip,
        good_html,
        good_ansi.replace("word\t", "other\t"),
        category="roundtrip-headword",
    )
    assert_raises(
        check_tabfile_ansi.check_roundtrip,
        good_html,
        good_ansi.rstrip("\n"),
        category="roundtrip-eof-newline",
    )

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        empty = tmp_path / "empty.txt"
        empty.write_bytes(b"##name\tetymonline\n")
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_tabfile.py"), str(empty)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0
        assert f"{empty}:1: [no-entries]" in result.stderr, result.stderr

        crlf_file = tmp_path / "crlf.txt"
        crlf_file.write_bytes(b"w\tok\nw2\tdef\r\n")
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_tabfile.py"), str(crlf_file)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0
        assert f"{crlf_file}:2: [crlf]" in result.stderr, result.stderr

        raw = tmp_path / "raw.txt"
        html = tmp_path / "html.txt"
        ansi_file = tmp_path / "ansi.txt"
        raw.write_text(
            "##name\tetymonline\n"
            'word\t<dt>word</dt><dd><span style="color: #47A">family</span><br/>orig <i>stem</i>\\nline2</dd>\n',
            encoding="utf-8",
            newline="\n",
        )
        subprocess.run(
            [sys.executable, str(SCRIPTS / "gen_tabfile.py"), str(raw), str(html)],
            check=True,
        )
        subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "gen_tabfile_ansi.py"),
                str(html),
                str(ansi_file),
            ],
            check=True,
        )
        assert b"\r" not in html.read_bytes(), "HTML Tabfile must be LF on disk"
        assert b"\r" not in ansi_file.read_bytes(), "ANSI Tabfile must be LF on disk"
        html_text = html.read_text(encoding="utf-8")
        ansi_text = ansi_file.read_text(encoding="utf-8")
        assert html_text == (
            '##name\tetymonline\nword\t<span style="color:green;">family</span><br>orig <i>stem</i><br>line2\n'
        ), repr(html_text)
        check_tabfile.check(html_text)
        check_tabfile_ansi.check_ansi(ansi_text)
        check_tabfile_ansi.check_roundtrip(html_text, ansi_text)

        bad_ansi_file = tmp_path / "bad-ansi.txt"
        bad_ansi_file.write_bytes(("<i>bad</i>" + ansi_text).encode("utf-8"))
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "check_tabfile_ansi.py"),
                str(bad_ansi_file),
                str(html),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        assert (
            result.returncode != 0
            and "html-tag" in result.stderr
            and "roundtrip-" in result.stderr
        ), result.stderr

        ifo = tmp_path / "sample.ifo"
        ifo.write_bytes(b"bookname=etymonline\r\ndescription=old\r\nidxfilesize=10\r\n")
        version = "w46133"
        subprocess.run(
            [sys.executable, str(SCRIPTS / "gen_patch.py"), str(ifo), version],
            check=True,
        )
        md_text = (SCRIPTS.parent / "data" / "description.md").read_text(
            encoding="utf-8"
        )
        assert version not in md_text
        expected = (
            f"bookname=etymonline\ndescription={gen_patch.make_description(version)}\n"
            "idxfilesize=10\n"
        ).encode()
        assert ifo.read_bytes() == expected
        assert b"\r" not in ifo.read_bytes()
        assert_raises(gen_patch.make_description, "bad/version")
        assert_raises(gen_patch.make_description, "BadVersion")


def main() -> None:
    check_rules()
    check_tabfiles_and_ifo()
    print("OK: etymonline conversion, Tabfile and description checks")


if __name__ == "__main__":
    main()
