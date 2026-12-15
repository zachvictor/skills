"""Tests for slackwrite/scripts/slackcopy.

slackcopy sets the clipboard through osascript. Each test puts a fake
osascript first on PATH. The fake writes the two flavors that slackcopy hands
it to files, so no test touches the clipboard, and the tests run on Linux too.
The tests need zsh and pandoc; CI installs both on Linux.
"""

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

SLACKCOPY = Path(__file__).parents[2] / "slackwrite" / "scripts" / "slackcopy"

# The fake osascript runs through its shebang, which Windows cannot do.
pytestmark = pytest.mark.skipif(
    os.name == "nt" or not (shutil.which("zsh") and shutil.which("pandoc")),
    reason="slackcopy needs zsh and pandoc on a POSIX system",
)

FAKE_OSASCRIPT = """\
#!/bin/sh
printf '%s' "$SLACKCOPY_HTML" > "$CAPTURE/html"
printf '%s' "$SLACKCOPY_PLAIN" > "$CAPTURE/plain"
"""

Copy = Callable[..., tuple[str, str]]


Run = Callable[[str, str, tuple[str, ...]], subprocess.CompletedProcess[str]]
Fail = Callable[..., tuple[int, str]]


@pytest.fixture
def capture(tmp_path: Path) -> Path:
    """The directory where the fake osascript writes the two flavors."""
    path = tmp_path / "capture"
    path.mkdir()
    return path


@pytest.fixture
def run_slackcopy(tmp_path: Path, capture: Path) -> Run:
    """Return a function that writes a draft and runs slackcopy on it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "osascript"
    fake.write_bytes(FAKE_OSASCRIPT.encode("utf-8"))
    fake.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CAPTURE": str(capture),
    }

    def run(
        source: str, name: str, args: tuple[str, ...]
    ) -> subprocess.CompletedProcess[str]:
        draft = tmp_path / name
        draft.write_bytes(source.encode("utf-8"))
        # -f skips the user's startup files, which could put the real
        # osascript back in front of the fake.
        return subprocess.run(
            ["zsh", "-f", str(SLACKCOPY), str(draft), *args],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    return run


@pytest.fixture
def slackcopy(run_slackcopy: Run, capture: Path) -> Copy:
    """Return a function that runs slackcopy and returns (HTML, plain)."""

    def copy(source: str, *args: str, name: str = "draft.md") -> tuple[str, str]:
        proc = run_slackcopy(source, name, args)
        assert proc.returncode == 0, proc.stderr
        return (
            (capture / "html").read_text(encoding="utf-8"),
            (capture / "plain").read_text(encoding="utf-8"),
        )

    return copy


@pytest.fixture
def slackcopy_fails(run_slackcopy: Run, capture: Path) -> Fail:
    """Return a function that runs slackcopy where it must fail, and returns
    (exit code, stderr). A failing run must not set the clipboard."""

    def fail(source: str, *args: str, name: str = "draft.md") -> tuple[int, str]:
        proc = run_slackcopy(source, name, args)
        assert proc.returncode != 0, proc.stdout
        assert not (capture / "html").exists()
        return proc.returncode, proc.stderr

    return fail


def test_a_hard_break_has_no_newline_after_it(slackcopy: Copy):
    # Slack pastes a newline after <br /> as a space at the start of the line.
    html, _ = slackcopy("one  \ntwo  \n_three_\n")
    assert html == "<p>one<br />two<br /><em>three</em></p>"


def test_spaces_beside_a_link_become_nbsp(slackcopy: Copy):
    html, _ = slackcopy("see [MR !1](https://e.com/1) now\n")
    assert html == '<p>see&nbsp;<a href="https://e.com/1">MR !1</a>&nbsp;now</p>'


def test_top_level_blocks_are_separated_and_list_items_are_not(slackcopy: Copy):
    html, _ = slackcopy("Intro\n\n- a\n- b\n\nOutro\n")
    assert html.splitlines() == [
        "<p>Intro</p>",
        "<p><br></p>",
        "<ul>",
        "<li>a</li>",
        "<li>b</li>",
        "</ul>",
        "<p><br></p>",
        "<p>Outro</p>",
    ]


def test_the_plain_flavor_of_markdown_is_the_source(slackcopy: Copy):
    _, plain = slackcopy("one  \n[x](https://e.com)\n")
    assert plain == "one  \n[x](https://e.com)"


def test_html_is_copied_verbatim_with_a_text_render(slackcopy: Copy):
    source = '<p>one<br />\ntwo <a href="https://e.com">x</a></p>'
    html, plain = slackcopy(source, name="draft.html")
    assert html == source
    assert plain == "one\ntwo x"


def test_a_code_block_under_its_lead_in_has_no_separator(slackcopy: Copy):
    html, _ = slackcopy("Attached:\n```\na\n```\n\nGap:\n\n```\nb\n```\n")
    assert html.splitlines() == [
        "<p>Attached:</p>",
        "<pre><code>a</code></pre>",
        "<p><br></p>",
        "<p>Gap:</p>",
        "<p><br></p>",
        "<pre><code>b</code></pre>",
    ]


def test_a_tilde_fence_is_not_closed_by_backticks(slackcopy: Copy):
    html, _ = slackcopy("Lead:\n~~~\n``` x\n~~~\n")
    assert html.splitlines() == ["<p>Lead:</p>", "<pre><code>``` x</code></pre>"]


def test_an_indented_code_block_is_refused(slackcopy_fails: Fail):
    code, err = slackcopy_fails("Para.\n\n    indented\n")
    assert code == 1
    assert "indented code blocks" in err


# Two sections. The second holds a rule inside a code block and a setext
# heading, which must not split it.
SECTIONED = (
    "Title\n\nSummary.\n\n---\n\n\n"
    "Detail:\n```\nx\n\n---\ny\n```\n\n"
    "Heading\n---\n\nEnd.\n"
)


def test_a_section_copies_only_that_section(slackcopy: Copy):
    html, plain = slackcopy(SECTIONED, "1")
    assert plain == "Title\n\nSummary."
    assert "<hr" not in html


def test_a_section_drops_its_leading_blank_lines(slackcopy: Copy):
    _, plain = slackcopy(SECTIONED, "2")
    assert plain.startswith("Detail:\n```")


def test_a_rule_in_a_code_block_or_under_text_does_not_split(slackcopy: Copy):
    html, plain = slackcopy(SECTIONED, "2")
    assert "x\n\n---\ny" in plain
    assert '<h2 id="heading">Heading</h2>' in html
    assert plain.endswith("End.")


def test_without_a_section_the_whole_file_is_copied(slackcopy: Copy):
    html, plain = slackcopy(SECTIONED)
    assert plain == SECTIONED.rstrip("\n")
    assert html.count("<hr />") == 1


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (("3",), 1, "no section 3"),
        (("0",), 2, "usage"),
        (("x",), 2, "usage"),
        (("1", "2"), 2, "usage"),
    ],
)
def test_a_bad_section_is_refused(
    slackcopy_fails: Fail, args: tuple[str, ...], code: int, message: str
):
    got_code, err = slackcopy_fails(SECTIONED, *args)
    assert got_code == code
    assert message in err


def test_a_section_needs_markdown(slackcopy_fails: Fail):
    code, err = slackcopy_fails("<p>x</p>", "1", name="draft.html")
    assert code == 2
    assert "only with Markdown" in err
