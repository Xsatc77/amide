"""Body, Food, Journal and Labs are separate pages; the old /measurements?tab=... links keep working."""

import re

import pytest

PAGES = {"/body": 'id="overview-heading"', "/food": 'id="food-heading"', "/journal": 'id="journal-heading"', "/labs": 'id="labs-heading"'}
def STRIP(page):
    return page.split('aria-label="Section"')[1].split("</nav>")[0]


@pytest.mark.parametrize("path", PAGES)
def test_each_page_opens_on_its_own_with_its_own_content(client, db, path):
    page = client.get(path)
    assert page.status_code == 200 and PAGES[path] in page.text
    for other, marker in PAGES.items():
        if other != path:
            assert marker not in page.text


@pytest.mark.parametrize("tab,target", [("measurements", "/body"), ("food", "/food"), ("journal", "/journal"), ("labs", "/labs"), ("macros", "/food")])
def test_a_plain_old_tab_link_redirects_to_the_new_page(client, db, tab, target):
    r = client.get(f"/measurements?tab={tab}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == target
    assert client.get("/measurements", follow_redirects=False).headers["location"] == "/body"


def test_old_links_with_extra_parts_still_open_the_right_tab(client, db):
    assert PAGES["/journal"] in client.get("/measurements?tab=journal&edit=2026-12-01").text
    assert PAGES["/labs"] in client.get("/measurements?tab=labs&peptide=1").text
    assert PAGES["/food"] in client.get("/measurements?tab=food&range=30").text
    assert PAGES["/body"] in client.get("/measurements?tab=measurements&imported=2").text


def test_the_track_strip_marks_the_current_page_and_links_to_clean_urls(client, db):
    strip = STRIP(client.get("/food").text)
    assert re.search(r'aria-current="page"[^>]*>Food<', strip)
    for href in ("/body", "/food", "/journal", "/labs", "/workouts"):
        assert f'href="{href}"' in strip
    assert re.search(r'aria-current="page"[^>]*>Body<', STRIP(client.get("/body").text))


def test_the_page_has_no_second_tab_strip_of_its_own(client, db):
    assert 'class="tabs"' not in client.get("/body").text


def test_the_apple_item_appears_only_for_people_with_apple_data(client, db):
    assert "Apple Health" not in STRIP(client.get("/body").text)
