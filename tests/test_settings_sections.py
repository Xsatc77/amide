"""Settings opens as a short list of sections; each section is its own page with only its own cards."""

import re

import pytest

from tests.test_auth_flow import accept, fresh, register  # noqa: F401

# one form each section owns (and the others must not show)
OWN = {
    "account": "/settings/username",
    "reminders": "/settings/reminders",
    "food-body": "/settings/body-profile",
    "inventory": "/settings/labels",
    "sharing": "/settings/sharing/",
    "display": "/settings/display",
    "data": "/backup",
    "admin": "/settings/admin/registration",
}


def _page(client, section):
    return client.get(f"/settings?section={section}")


def test_the_index_lists_every_section_as_a_link(client, db):
    page = client.get("/settings").text
    for key in OWN:
        assert f'href="/settings?section={key}"' in page
    for action in ("/settings/username", "/settings/labels", "/settings/body-profile"):
        assert f'action="{action}"' not in page          # the index holds no forms


@pytest.mark.parametrize("section", [k for k in OWN if k != "sharing"])
def test_each_section_has_its_own_form_and_not_the_others(client, db, section):
    page = _page(client, section)
    assert page.status_code == 200 and OWN[section] in page.text
    for other, marker in OWN.items():
        if other != section and other not in ("sharing", "data"):
            assert f'action="{marker}"' not in page.text, (section, other)


def test_the_sharing_section_has_the_sharing_controls(client, db):
    page = _page(client, "sharing").text
    assert "Sharing" in page and 'id="sharing"' in page


def test_a_section_page_offers_a_way_back_and_marks_itself_current(client, db):
    page = _page(client, "display").text
    assert 'href="/settings"' in page
    assert re.search(r'href="/settings\?section=display"[^>]*aria-current="true"', page)


def test_an_unknown_section_shows_the_list(client, db):
    page = client.get("/settings?section=nope").text
    assert 'href="/settings?section=account"' in page and 'action="/settings/username"' not in page


def test_a_person_who_is_not_the_admin_never_gets_the_admin_section(client, fresh, db):
    accept(fresh)
    register(fresh, "Sectioned1")
    index = fresh.get("/settings").text
    assert "section=admin" not in index
    page = fresh.get("/settings?section=admin").text
    assert "/settings/admin/" not in page and "Security Log" not in page


def test_the_security_log_is_in_the_admin_section(client, db):
    assert "Security Log" in _page(client, "admin").text
    assert "Security Log" not in _page(client, "account").text


@pytest.mark.parametrize("path,data,section", [
    ("/settings/timezone", {"timezone": ""}, "account"),
    ("/settings/display", {"colorway": "teal"}, "display"),
    ("/settings/dashboard-thresholds", {}, "reminders"),
    ("/settings/shopping", {}, "inventory"),
])
def test_saving_returns_to_the_section_it_came_from(client, db, path, data, section):
    r = client.post(path, data=data, follow_redirects=False)
    assert r.status_code in (303, 422)
    if r.status_code == 303:
        assert r.headers["location"].startswith(f"/settings?section={section}")


def test_a_form_error_shows_in_its_own_section(client, db):
    r = client.post("/settings/username", data={"username": ""})
    assert r.status_code == 422 and 'action="/settings/username"' in r.text and 'action="/settings/labels"' not in r.text
