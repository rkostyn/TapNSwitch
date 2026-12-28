"""What the Splash Page promises its visitors: its button, its links, its footer, and no script."""
from html.parser import HTMLParser
from pathlib import Path

import pytest

SPLASH = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/rkostyn/TapNSwitch"
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Element:
    def __init__(self, tag: str, attrs: dict[str, str | None]):
        self.tag, self.attrs = tag, attrs
        self.children: list["Element | str"] = []

    def find_all(self, *tags: str) -> list["Element"]:
        found = []
        for child in self.children:
            if isinstance(child, Element):
                found += [child] if not tags or child.tag in tags else []
                found += child.find_all(*tags)
        return found

    @property
    def text(self) -> str:
        joined = "".join(c if isinstance(c, str) else c.text for c in self.children)
        return " ".join(joined.split())


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = Element("page", {})
        self.open = [self.root]

    def handle_starttag(self, tag, attrs):
        element = Element(tag, dict(attrs))
        self.open[-1].children.append(element)
        if tag not in VOID:
            self.open.append(element)

    def handle_startendtag(self, tag, attrs):
        self.open[-1].children.append(Element(tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag not in VOID:
            assert self.open[-1].tag == tag, f"</{tag}> closes <{self.open[-1].tag}>"
            self.open.pop()

    def handle_data(self, data):
        self.open[-1].children.append(data)


@pytest.fixture(scope="module")
def page() -> Element:
    parser = PageParser()
    parser.feed((SPLASH / "index.html").read_text(encoding="utf-8"))
    parser.close()
    return parser.root


def links(element: Element) -> dict[str, str]:
    """Each link's address by the text a visitor taps."""
    return {a.text: a.attrs["href"] for a in element.find_all("a")}


def test_the_main_button_opens_the_app(page):
    assert links(page)["Open TapNSwitch"] == "https://app.tapnswitch.com"


def test_the_contact_link_writes_to_the_project_address(page):
    mail = [href for href in links(page).values() if href.startswith("mailto:")]
    assert mail == ["mailto:hello@tapnswitch.com"]


def test_self_hosting_links_to_the_repo_the_deploy_guide_and_the_licensing_page(page):
    [section] = [
        s for s in page.find_all("section")
        if "Host it yourself" in [h.text for h in s.find_all("h2")]
    ]
    assert {
        REPO_URL,
        f"{REPO_URL}/blob/main/deploy/README.md",
        f"{REPO_URL}/blob/main/LICENSING.md",
    } <= set(links(section).values())


def test_the_footer_names_the_copyright_holder(page):
    [footer] = page.find_all("footer")
    assert "© ButHow.Dev" in footer.text


def test_the_page_ships_no_script(page):
    assert page.find_all("script") == []


def test_every_local_file_the_page_uses_exists_and_is_published(page):
    used = [
        value.lstrip("/") for element in page.find_all() for name in ("href", "src")
        if (value := element.attrs.get(name)) and not value.startswith(("https://", "mailto:", "#"))
    ]
    published = [
        line[1:] for line in (SPLASH / ".assetsignore").read_text(encoding="utf-8").splitlines()
        if line.startswith("!")
    ]
    assert used
    assert [path for path in used if not (SPLASH / path).is_file()] == []
    assert [path for path in used if path not in published] == []
