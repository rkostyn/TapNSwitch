"""The glossary check on HTML: which words a visitor would read are flagged, and which pass.

Each test runs the script as CI does, in a repo of its own with this repo's GLOSSARY.md.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def check(tmp_path):
    """Add a file to a fresh repo and return what the check prints about it ("" when it passes)."""
    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test-user@example.com", *args],
            cwd=tmp_path, check=True, capture_output=True,
        )

    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "GLOSSARY.md", tmp_path)
    shutil.copy(ROOT / "scripts" / "check-glossary.py", tmp_path / "scripts")
    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "Start")

    def run(html: str, name: str = "page.html") -> str:
        (tmp_path / name).write_text(html)
        result = subprocess.run(
            [sys.executable, "scripts/check-glossary.py", "HEAD"],
            cwd=tmp_path, capture_output=True, text=True,
        )
        assert result.stderr == ""
        assert result.returncode == (1 if result.stdout else 0)
        return result.stdout
    return run


def test_an_avoid_word_in_visible_text_is_flagged(check):
    assert 'page.html:2: "reservation" is an _Avoid_ word; use Booking' in check("<h1>Hi</h1>\n<p>Bring your reservation</p>\n")


def test_an_avoid_word_in_an_alt_attribute_is_flagged(check):
    assert 'page.html:1: "reservation"' in check('<img src="a.png" alt="Your reservation">\n')


@pytest.mark.parametrize("html", [
    '<a href="/" title="See your reservation">Go</a>',
    '<nav aria-label="Your reservation"></nav>',
    '<meta name="description" content="Score a reservation">',
    "<img alt='Your reservation'>",
    '<img title="a > b" alt="Your reservation">',
])
def test_the_other_attributes_people_see_or_hear_are_read_too(check, html):
    assert 'page.html:1: "reservation"' in check(html)


def test_a_word_in_a_tag_over_several_lines_is_reported_on_its_own_line(check):
    assert 'page.html:3: "reservation"' in check('<meta\n  name="description"\n  content="Score a reservation">\n')


@pytest.mark.parametrize("html", [
    "<style>\n.x { content: 'your reservation' }\n</style>",
    '<a href="https://reservation.example.com/reservation">Go</a>',
    '<img src="reservation.png" alt="">',
    '<meta property="og:url" content="https://my.reservation.example.com/">',
    '<meta property="og:image" content="img/reservation.png">',
    '<meta property="og:image" content="reservation.png">',
    '<a title="Write to reservation@example.com">Go</a>',
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    '<div class="reservation" data-title="reservation" id="reservation"></div>',
])
def test_a_word_in_css_a_url_a_path_or_a_code_name_passes(check, html):
    assert check(html) == ""


def test_glossary_ok_exempts_only_its_own_line(check):
    found = check('<img alt="Your reservation"> <!-- glossary-ok -->\n<p>Your reservation</p>\n')
    assert "page.html:1:" not in found
    assert "page.html:2:" in found


def test_a_jinja_template_is_read_without_its_expressions(check):
    assert check("""<a title="{{ 'my reservation' }}" {% if reservation %}hidden{% endif %}>{{ reservation }}</a>""") == ""
    assert 'page.html:1: "reservation"' in check('<a title="{{ user.name }} reservation">Go</a>')


def test_prose_in_a_script_is_still_read(check):
    found = check('<script>\nconst reservation = 1\nalert("No reservation found")\n</script>\n')
    assert "page.html:2:" not in found
    assert "page.html:3:" in found
