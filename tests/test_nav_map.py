"""The navigation map: five groups, one home for every page, longest path match wins."""

from app.nav import GROUPS, build


def test_five_groups_in_order():
    assert [g.label for g in GROUPS] == ["Today", "Plan", "Track", "Supplies", "More"]


def test_every_item_href_resolves_to_itself():
    for group in GROUPS:
        for item in group.items:
            path, _, query = item.href.partition("?")
            tab = query.split("tab=")[1] if "tab=" in query else None
            view = build(path, tab, flags=frozenset({"apple"}))
            assert view.item is not None and view.item.key == item.key, item.href
            assert view.group.key == group.key


def test_longest_prefix_wins():
    assert build("/inventory/orders/3").item.key == "orders"
    assert build("/inventory/12").item.key == "stock"
    assert build("/library/stacks").item.key == "stacks"
    assert build("/library/7").item.key == "library"


def test_measurements_tabs():
    assert build("/measurements", "food").item.key == "food"
    assert build("/measurements", "macros").item.key == "food"
    assert build("/measurements", "journal").item.key == "journal"
    assert build("/measurements", "labs").item.key == "labs"
    assert build("/measurements", None).item.key == "body"
    assert build("/measurements", "measurements").item.key == "body"


def test_unlisted_pages_keep_their_group():
    view = build("/protocols/5/edit")
    assert view.group.label == "Plan" and view.item.key == "protocols"
    assert build("/settings/ingest").group.label == "More"
    nothing = build("/nope")
    assert nothing.group is None and nothing.item is None and nothing.items == ()


def test_apple_item_only_with_its_flag():
    assert "apple" not in [i.key for i in build("/body").items]
    assert "apple" in [i.key for i in build("/body", flags=frozenset({"apple"})).items]
