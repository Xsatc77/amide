"""The five-group menu: its order, Food and Body as tabs of Track, Fitness Test inside Workouts, About under More."""

import re


def labels(page):
    nav = page.split('aria-label="Main"')[1].split("</nav>")[0]
    return [re.sub(r"<[^>]+>", "", m).strip() for m in re.findall(r"<a [^>]*>(.*?)</a>", nav, flags=re.S)]


def test_menu_order(client, db):
    assert labels(client.get("/dashboard").text) == ["Today", "Plan", "Track", "Supplies", "More"]


def _strip(page):
    return page.split('aria-label="Section"')[1].split("</nav>")[0]


def test_fitness_test_is_a_workouts_tab_and_not_a_menu_item(client, db):
    page = client.get("/fitness-test").text
    assert 'href="/fitness-test" class="wk-tab active"' in page
    assert 'href="/fitness-test"' not in page.split('aria-label="Main"')[1].split("</nav>")[0]
    assert "Fitness Test" in client.get("/workouts").text
    assert re.search(r'aria-current="page"[^>]*>Workouts<', _strip(page))


def test_food_highlights_on_the_food_tab_and_body_elsewhere(client, db):
    food = _strip(client.get("/measurements?tab=food").text)
    assert re.search(r'aria-current="page"[^>]*>Food<', food) and not re.search(r'aria-current="page"[^>]*>Body<', food)
    assert re.search(r'aria-current="page"[^>]*>Body<', _strip(client.get("/measurements").text))


def test_about_is_a_tab_of_more_and_the_profile_menu_keeps_settings_and_log_out(client, db):
    panel = client.get("/dashboard").text.split('class="user-menu-panel"')[1].split("</div>")[0]
    assert panel.index('href="/settings"') < panel.index("Log out") and 'href="/about"' not in panel
    page = client.get("/about")
    assert page.status_code == 200 and "Six Flags" in page.text and "About Amide" in page.text
    assert "About" in _strip(page.text) and "Learn" in _strip(page.text)
