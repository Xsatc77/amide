"""The Sold page: every sale of the signed-in person's items in one list, newest first, with each sale's cost and gain or loss, even when the sale
took the last of an item and it no longer shows in Stock. Invented numbers."""

import html
from datetime import date, timedelta

import pytest

from app.db import SessionLocal
from app.models import Category, InventoryItem, Medium, Order, OrderItem, Sale
from photo_helpers import other_client

TODAY = date.today()


@pytest.fixture(autouse=True)
def _clean(client, me):
    yield
    with SessionLocal() as s:
        s.query(Order).delete()
        s.query(InventoryItem).filter(InventoryItem.name.like("Sold%")).delete(synchronize_session=False)
        s.commit()


def sold(uid, name, *, vials, cost, sales, lot="LOT-A"):
    """An item of `vials` vials bought for `cost` dollars, then each (quantity, price, days ago) in `sales` sold."""
    with SessionLocal() as s:
        item = InventoryItem(name=name, category=Category.MEDICINE, owner_id=uid, count=0, medium=Medium.LYOPHILIZED, vial_size_mg=10.0)
        s.add(item)
        s.flush()
        order = Order(order_date=TODAY - timedelta(days=60), arrival_date=TODAY - timedelta(days=55))
        s.add(order)
        s.flush()
        order.items.append(OrderItem(inventory_item_id=item.id, quantity=vials, received_quantity=vials, cost_cents=round(cost * 100), lot_number=lot))
        for quantity, price, ago in sales:
            item.sold_count += quantity
            item.sales.append(Sale(quantity=quantity, sale_date=TODAY - timedelta(days=ago), price_cents=round(price * 100)))
        s.commit()
        return item.id


def page(client):
    return html.unescape(client.get("/inventory/sold").text)


def test_a_fully_sold_items_sale_is_listed_with_a_link_to_it(client, me):
    item_id = sold(me, "Sold Alpha", vials=10, cost=100.0, sales=[(10, 130.0, 3)])
    text = page(client)
    assert "Sold Alpha" in text and f'href="/inventory/{item_id}"' in text
    assert "LOT-A" in text and "+$30.00" in text


def test_sales_are_newest_first_with_a_total_gain_or_loss(client, me):
    sold(me, "Sold Older", vials=10, cost=100.0, sales=[(2, 10.0, 20)])          # cost $20: -$10
    sold(me, "Sold Newer", vials=10, cost=100.0, sales=[(2, 50.0, 2)])           # cost $20: +$30
    text = page(client)
    assert text.index("Sold Newer") < text.index("Sold Older")
    top = text.split("<table", 1)[0]                                              # the total sits above the list
    assert "Total Gain/Loss" in top and "+$20.00" in top                          # 30 - 10


def test_a_sale_with_no_known_cost_shows_a_dash_and_stays_out_of_the_total(client, me):
    with SessionLocal() as s:
        item = InventoryItem(name="Sold NoCost", category=Category.MEDICINE, owner_id=me, count=0, medium=Medium.LYOPHILIZED, vial_size_mg=10.0)
        item.sales.append(Sale(quantity=1, sale_date=TODAY - timedelta(days=1), price_cents=2500))
        s.add(item)
        s.commit()
    text = page(client)
    assert "Sold NoCost" in text and "—" in text
    assert "Total Gain/Loss" in text.split("<table", 1)[0] and "$0.00" in text.split("<table", 1)[0]


def test_the_page_says_so_when_nothing_has_been_sold(client, me):
    assert "No sales yet" in page(client)


def test_nobody_sees_someone_elses_sales(client, me):
    sold(me, "Sold Private", vials=10, cost=100.0, sales=[(1, 20.0, 1)])
    with other_client("soldother") as member:
        assert "Sold Private" not in member.get("/inventory/sold").text


def test_supplies_has_a_sold_tab_after_vendors_and_it_is_the_current_one_here(client, me):
    text = client.get("/inventory/sold").text
    strip = text.split('aria-label="Section"', 1)[1].split("</nav>", 1)[0]
    assert strip.index("Vendors") < strip.index("Sold") and 'href="/inventory/sold"' in strip
    assert 'aria-current="page"' in strip.split("Sold", 1)[0].rsplit("<a", 1)[1]
