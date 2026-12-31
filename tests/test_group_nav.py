"""The five-group bar, the tab strip of the current group, and the phone layout of the bar."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

CSS = (Path(__file__).resolve().parent.parent / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")


def _nav(page, label):
    return page.split(f'aria-label="{label}"')[1].split("</nav>")[0]


def _labels(fragment):
    return [re.sub(r"<[^>]+>", "", m).strip() for m in re.findall(r"<a [^>]*>(.*?)</a>", fragment, flags=re.S)]


def test_the_main_bar_has_five_groups_and_marks_the_current_one(client, db):
    bar = _nav(client.get("/dashboard").text, "Main")
    assert _labels(bar) == ["Today", "Plan", "Track", "Supplies", "More"]
    assert re.search(r'<a [^>]*aria-current="true"[^>]*>.*?Today', bar, flags=re.S)


def test_the_strip_lists_the_group_and_marks_the_current_tab(client, db):
    strip = _nav(client.get("/dashboard").text, "Section")
    assert _labels(strip) == ["Today", "Dashboard"]
    assert re.search(r'aria-current="page"[^>]*>Dashboard<', strip)
    supplies = _nav(client.get("/inventory/orders").text, "Section")
    assert _labels(supplies) == ["Stock", "Orders", "Spending", "Vendors", "Sold"]
    assert re.search(r'aria-current="page"[^>]*>Orders<', supplies)
    assert re.search(r'aria-current="page"[^>]*>Goal Stacks<', _nav(client.get("/library/stacks").text, "Section"))


def test_orders_spending_and_library_buttons_became_tabs(client, db):
    stock = client.get("/inventory").text
    assert 'class="btn" href="/inventory/orders"' not in stock and 'class="btn" href="/inventory/spending"' not in stock
    library = client.get("/library").text
    assert 'class="btn" href="/library/stacks"' not in library and 'class="btn" href="/library/learning"' not in library


@pytest.mark.parametrize("path", ["/dashboard", "/inventory", "/library/stacks", "/settings"])
def test_one_current_page_marker_per_page(client, db, path):
    assert client.get(path).text.count('aria-current="page"') == 1


def test_pages_in_no_group_and_unlisted_pages_do_not_crash(client, db):
    assert client.get("/nope").status_code == 404
    assert client.get("/protocols/999999/edit").status_code in (200, 303, 404)
    assert client.get("/settings/ingest").status_code in (200, 303, 404)


def test_signed_out_pages_show_no_bar():
    fresh = TestClient(app, follow_redirects=False)
    fresh.post("/notice", data={"understand": "1"})
    for path in ("/login", "/legal/terms"):
        page = fresh.get(path).text
        assert 'aria-label="Main"' not in page and 'aria-label="Section"' not in page


def test_the_bar_sits_at_the_bottom_of_a_phone_and_is_not_printed():
    phone = CSS.split("@media (max-width: 720px)")
    assert any(re.search(r"\.nav\s*\{[^}]*position:\s*fixed[^}]*bottom:\s*0", block) for block in phone)
    assert "env(safe-area-inset-bottom)" in CSS
    assert re.search(r"body\s*\{[^}]*padding-bottom", "".join(phone))
    print_block = CSS.split("@media print")[1]
    assert ".nav" in print_block and ".subnav" in print_block
