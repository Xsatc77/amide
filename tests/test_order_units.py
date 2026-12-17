"""An order line is entered as vials or kits, a quantity of them, and the price of one. Stock stays counted in vials and the line keeps its total."""

import html

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import InventoryItem, Order, OrderItem

NAME = "Unitorder"


@pytest.fixture(autouse=True)
def clean(client, me):
    yield
    with SessionLocal() as s:
        s.query(InventoryItem).filter(InventoryItem.name.like(f"{NAME}%")).delete(synchronize_session=False)
        s.query(Order).filter(~Order.items.any()).delete(synchronize_session=False)
        s.commit()


def new_line(name, **over):
    base = {"order_date": "2026-09-01", "lines-0-mode": "new", "lines-0-category": "Medicine", "lines-0-name": name,
            "lines-0-medium": "Lyophilized", "lines-0-vial_size_mg": "5", "lines-0-ordered_as": "individual",
            "lines-0-quantity": "2", "lines-0-cost": "40.00"}
    base.update(over)
    return base


def order_new(client, name, **over):
    r = client.post("/inventory/orders", data=new_line(name, **over), follow_redirects=False)
    assert r.status_code == 303


def lines(name):
    """(quantity in vials, line total in cents, ordered as) for every order line of items with this name, oldest first."""
    with SessionLocal() as s:
        found = s.scalars(select(OrderItem).join(InventoryItem, OrderItem.inventory_item_id == InventoryItem.id)
                          .where(InventoryItem.name == name).order_by(OrderItem.id)).all()
        return [(li.quantity, li.cost_cents, li.ordered_as.value if li.ordered_as else None) for li in found]


def first(name):
    with SessionLocal() as s:
        item = s.scalar(select(InventoryItem).where(InventoryItem.name == name).order_by(InventoryItem.id))
        li = item.order_items[0]
        return item.id, li.id, li.order_id


def orders_text(client):
    return " ".join(html.unescape(client.get("/inventory/orders").text).split())


def test_two_vials_at_forty_is_eighty(client):
    order_new(client, f"{NAME} A")
    assert lines(f"{NAME} A") == [(2, 8000, "individual")]


def test_three_kits_are_thirty_vials_at_three_times_the_kit_price(client):
    order_new(client, f"{NAME} B", **{"lines-0-ordered_as": "kit_of_10", "lines-0-quantity": "3", "lines-0-cost": "100.00"})
    assert lines(f"{NAME} B") == [(30, 30000, "kit_of_10")]


def test_a_restock_can_be_ordered_as_kits_even_if_the_item_was_bought_as_vials(client):
    order_new(client, f"{NAME} C")
    item_id, _, _ = first(f"{NAME} C")
    r = client.post("/inventory/orders", data={"order_date": "2026-09-10", "lines-0-mode": "existing", "lines-0-item_id": str(item_id),
                                               "lines-0-ordered_as": "kit_of_10", "lines-0-quantity": "1", "lines-0-cost": "90.00"}, follow_redirects=False)
    assert r.status_code == 303
    assert lines(f"{NAME} C")[-1] == (10, 9000, "kit_of_10")


def test_adding_an_item_to_an_order_counts_kits_and_multiplies_the_price(client):
    order_new(client, f"{NAME} D")
    order_new(client, f"{NAME} E")
    _, _, order_id = first(f"{NAME} D")
    other_id, _, _ = first(f"{NAME} E")
    r = client.post(f"/inventory/orders/{order_id}/lines", data={"inventory_item_id": str(other_id), "ordered_as": "kit_of_10", "quantity": "2",
                                                                 "cost": "50.00"}, follow_redirects=False)
    assert r.status_code == 303
    assert lines(f"{NAME} E")[-1] == (20, 10000, "kit_of_10")


def test_the_item_page_order_form_multiplies_the_price(client):
    order_new(client, f"{NAME} F")
    item_id, _, _ = first(f"{NAME} F")
    client.post(f"/inventory/{item_id}/orders", data={"ordered_as": "individual", "quantity": "3", "cost": "10.00", "order_date": "2026-09-11"},
                follow_redirects=False)
    assert lines(f"{NAME} F")[-1] == (3, 3000, "individual")


def test_the_add_item_dialog_multiplies_the_price(client):
    r = client.post("/inventory", data={"category": "Medicine", "name": f"{NAME} G", "medium": "Lyophilized", "vial_size_mg": "5",
                                        "purchasing_unit": "kit_of_10", "quantity": "2", "cost": "60.00", "order_date": "2026-09-01"}, follow_redirects=False)
    assert r.status_code == 303
    assert lines(f"{NAME} G") == [(20, 12000, "kit_of_10")]


def test_a_supply_is_priced_per_one_and_never_a_kit(client):
    order_new(client, f"{NAME} H", **{"lines-0-category": "Supply", "lines-0-ordered_as": "kit_of_10", "lines-0-quantity": "4", "lines-0-cost": "2.50"})
    assert lines(f"{NAME} H") == [(4, 1000, "individual")]


def test_editing_a_line_takes_units_and_the_price_of_one(client):
    order_new(client, f"{NAME} I")
    item_id, line_id, _ = first(f"{NAME} I")
    r = client.post(f"/inventory/{item_id}/orders/{line_id}", data={"ordered_as": "kit_of_10", "quantity": "2", "cost": "50.00", "order_date": "2026-09-01"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert lines(f"{NAME} I") == [(20, 10000, "kit_of_10")]


def test_saving_an_old_line_unchanged_keeps_a_total_that_does_not_divide_evenly(client):
    order_new(client, f"{NAME} J", **{"lines-0-quantity": "3"})
    item_id, line_id, _ = first(f"{NAME} J")
    with SessionLocal() as s:
        li = s.get(OrderItem, line_id)
        li.cost_cents, li.ordered_as = 10000, None
        s.commit()
    page = html.unescape(client.get(f"/inventory/{item_id}").text)
    assert '"cost": "33.33"' in page
    client.post(f"/inventory/{item_id}/orders/{line_id}", data={"ordered_as": "individual", "quantity": "3", "cost": "33.33", "order_date": "2026-09-01"},
                follow_redirects=False)
    assert lines(f"{NAME} J")[0][:2] == (3, 10000)


def test_the_orders_page_shows_what_was_ordered_and_the_multiplication(client):
    order_new(client, f"{NAME} K")
    order_new(client, f"{NAME} L", **{"lines-0-ordered_as": "kit_of_10", "lines-0-quantity": "3", "lines-0-cost": "100.00"})
    text = orders_text(client)
    assert "× 2 vials at $40.00 = $80.00" in text
    assert "× 3 kits (30 vials) at $100.00 = $300.00" in text


def test_an_old_kit_line_still_reads_as_kits(client):
    order_new(client, f"{NAME} M", **{"lines-0-ordered_as": "kit_of_10", "lines-0-quantity": "2", "lines-0-cost": "100.00"})
    _, line_id, _ = first(f"{NAME} M")
    with SessionLocal() as s:
        s.get(OrderItem, line_id).ordered_as = None
        s.commit()
    assert "× 2 kits (20 vials)" in orders_text(client)


def test_price_recall_is_the_price_of_one_and_keeps_kits_apart(client):
    with SessionLocal() as s:
        from app.models import Vendor
        vendor = s.scalar(select(Vendor).where(Vendor.name == f"{NAME} Vendor")) or Vendor(name=f"{NAME} Vendor")
        s.add(vendor)
        s.commit()
        vendor_id = vendor.id
    order_new(client, f"{NAME} N", **{"is_new_vendor": "no", "vendor_id": str(vendor_id)})
    order_new(client, f"{NAME} N", **{"is_new_vendor": "no", "vendor_id": str(vendor_id), "lines-0-ordered_as": "kit_of_10", "lines-0-quantity": "2",
                                      "lines-0-cost": "300.00"})
    import json
    import re
    blob = json.loads(re.search(r'id="price-recall-data">(.*?)</script>', client.get("/inventory").text, re.S).group(1))[str(vendor_id)]
    assert blob[f"{NAME.lower()} n"] == 40.0 and blob[f"{NAME.lower()} n|kit_of_10"] == 300.0


def test_the_order_forms_ask_ordered_as_then_quantity_then_price(client):
    order_new(client, f"{NAME} O")
    item_id, _, _ = first(f"{NAME} O")
    page = client.get("/inventory").text
    template = page[page.index('id="new-order-line-template"'):]
    assert template.index('name="lines-__I__-ordered_as"') < template.index('name="lines-__I__-quantity"') < template.index('name="lines-__I__-cost"')
    assert "Sold as" not in page
    for url in ("/inventory/orders", f"/inventory/{item_id}"):
        assert 'name="ordered_as"' in client.get(url).text


def test_the_json_export_keeps_what_a_line_was_ordered_as(client):
    order_new(client, f"{NAME} P", **{"lines-0-ordered_as": "kit_of_10", "lines-0-quantity": "1"})
    from app.routers.backup import _order_row
    with SessionLocal() as s:
        assert _order_row(s.get(OrderItem, first(f"{NAME} P")[1]))["ordered_as"] == "kit_of_10"
