"""A sale shows what it made or lost: the price taken minus what the units sold cost (their share of the order's shipping and tax included). Invented numbers."""

import html
from datetime import date, timedelta

import pytest

from app.db import SessionLocal
from app.models import Category, InventoryItem, Medium, Order, OrderItem, Sale

TODAY = date.today()


@pytest.fixture(autouse=True)
def _clean(client, me):
    yield
    with SessionLocal() as s:
        s.query(Order).delete()
        s.query(InventoryItem).filter(InventoryItem.name.like("Gain%")).delete(synchronize_session=False)
        s.commit()


def stocked(uid, name, *, vials=10, cost=100.0, shipping=20.0):
    """`vials` vials arrived for `cost` dollars plus `shipping`: with the defaults one vial cost $12."""
    with SessionLocal() as s:
        item = InventoryItem(name=name, category=Category.MEDICINE, owner_id=uid, count=0, medium=Medium.LYOPHILIZED, vial_size_mg=10.0)
        s.add(item)
        s.flush()
        order = Order(order_date=TODAY - timedelta(days=20), arrival_date=TODAY - timedelta(days=15), shipping_cents=round(shipping * 100))
        s.add(order)
        s.flush()
        line_cost = None if cost is None else round(cost * 100)
        order.items.append(OrderItem(inventory_item_id=item.id, quantity=vials, received_quantity=vials, cost_cents=line_cost))
        s.commit()
        return item.id


def sell(item_id, quantity, price):
    with SessionLocal() as s:
        item = s.get(InventoryItem, item_id)
        item.sold_count += quantity
        item.sales.append(Sale(quantity=quantity, sale_date=TODAY - timedelta(days=1), price_cents=round(price * 100)))
        s.commit()


def test_a_sale_above_cost_is_a_gain_and_below_cost_a_loss(me):
    item_id = stocked(me, "Gain Alpha")
    sell(item_id, 4, 70.0)       # cost 4 x $12 = $48
    sell(item_id, 2, 10.0)       # cost 2 x $12 = $24
    with SessionLocal() as s:
        first, second = s.get(InventoryItem, item_id).sales
        assert first.cost == pytest.approx(48.0) and first.gain == pytest.approx(22.0)
        assert second.cost == pytest.approx(24.0) and second.gain == pytest.approx(-14.0)


def test_cost_is_the_average_over_every_order_of_the_item(me):
    item_id = stocked(me, "Gain Beta", vials=10, cost=100.0, shipping=0.0)              # $10 a vial
    with SessionLocal() as s:
        order = Order(order_date=TODAY - timedelta(days=10), arrival_date=TODAY - timedelta(days=5))
        s.add(order)
        s.flush()
        order.items.append(OrderItem(inventory_item_id=item_id, quantity=10, received_quantity=10, cost_cents=20000))     # $20 a vial
        s.commit()
    sell(item_id, 2, 40.0)                                                              # average $15 a vial: cost $30
    with SessionLocal() as s:
        [sale] = s.get(InventoryItem, item_id).sales
        assert sale.gain == pytest.approx(10.0)


def test_a_sale_of_an_item_with_no_recorded_cost_has_no_gain_figure(me):
    item_id = stocked(me, "Gain Gamma", cost=None, shipping=0.0)
    sell(item_id, 1, 25.0)
    with SessionLocal() as s:
        [sale] = s.get(InventoryItem, item_id).sales
        assert sale.cost is None and sale.gain is None


def test_the_sale_history_table_has_a_gain_loss_column_with_signs(client, me):
    item_id = stocked(me, "Gain Delta")
    sell(item_id, 4, 70.0)
    sell(item_id, 2, 10.0)
    page = html.unescape(client.get(f"/inventory/{item_id}").text)
    table = page.split('id="sales-heading"', 1)[1]
    assert "<th>Gain/Loss</th>" in table
    assert "+$22.00" in table and "-$14.00" in table


def test_a_sale_with_no_cost_to_compare_shows_a_dash(client, me):
    item_id = stocked(me, "Gain Epsilon", cost=None, shipping=0.0)
    sell(item_id, 1, 25.0)
    table = html.unescape(client.get(f"/inventory/{item_id}").text).split('id="sales-heading"', 1)[1]
    assert "<th>Gain/Loss</th>" in table and "&mdash;" not in table and "—" in table
