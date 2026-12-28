"""Today is the home screen: you land on it after signing in, and the four daily jobs are one tap away."""

import re


def test_the_front_page_after_signing_in_is_today():
    from app.routers.auth import HOME
    assert HOME == "/today"


def test_dashboard_still_opens(client, db):
    assert client.get("/dashboard").status_code == 200


def test_today_has_a_row_of_the_four_daily_jobs(client, db):
    page = client.get("/today").text
    row = page.split('class="quick-actions"')[1].split("</div>")[0]
    links = dict((re.sub(r"<[^>]+>", "", label).strip(), href) for href, label in re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', row, flags=re.S))
    assert list(links) == ["Log Dose", "Weigh In", "Log Meal", "Start Workout"]
    assert links["Log Dose"] == "#doses"
    assert links["Weigh In"] == "/measurements?tab=measurements&amp;new=1"
    assert links["Log Meal"] == "/measurements?tab=food"
    assert links["Start Workout"] == "/workouts"
    assert 'id="doses"' in page


def test_the_weigh_in_link_opens_the_measurement_form(client, db):
    assert "data-open-on-load" in client.get("/measurements?tab=measurements&new=1").text.split('id="measurement-dialog"')[1].split(">")[0]
    assert "data-open-on-load" not in client.get("/measurements?tab=measurements").text.split('id="measurement-dialog"')[1].split(">")[0]
