"""The Orders page adds up what each order cost: its items, shipping and tax."""

import html
import re

from sqlalchemy import select

from app.db import SessionLocal
from app.models import InventoryItem, Order, User


def _order(client, tracking, shipping="", tax="", costs=("16.00", "3.00")):       # the price of one; five of each
    data = {"order_date": "2026-09-01", "tracking_number": tracking, "shipping": shipping, "tax": tax}
    for n, cost in enumerate(costs):
        data |= {f"lines-{n}-mode": "new", f"lines-{n}-category": "BAC Water", f"lines-{n}-name": f"{tracking} water {n}",
                 f"lines-{n}-quantity": "5", f"lines-{n}-cost": cost}
    assert client.post("/inventory/orders", data=data, follow_redirects=False).status_code == 303
    with SessionLocal() as s:
        return s.scalar(select(Order.id).where(Order.tracking_number == tracking))


def _card(client, order_id):
    text = html.unescape(client.get("/inventory/orders", params={"status": "all"}).text)
    card = text.split(f'id="order-{order_id}"')[1].split("</article>")[0]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", card))


def test_a_card_adds_items_shipping_and_tax(client, db):
    card = _card(client, _order(client, "TOTAL1", shipping="10.00", tax="5.00"))
    assert "Items $95.00 · Shipping $10.00 · Tax $5.00 · Total $110.00" in card
    assert "× 5 vials at $16.00 = $80.00" in card and "× 5 vials at $3.00 = $15.00" in card
    assert "incomplete" not in card


def test_shipping_and_tax_that_were_not_entered_show_a_dash(client, db):
    card = _card(client, _order(client, "TOTAL2"))
    assert "Items $95.00 · Shipping — · Tax — · Total $95.00" in card


def test_a_line_without_a_cost_marks_the_total_incomplete(client, db):
    card = _card(client, _order(client, "TOTAL3", shipping="10.00", costs=("16.00", "")))
    assert "Total $90.00" in card and "incomplete: 1 item has no cost entered" in card


def test_an_order_with_no_costs_says_so(client, db):
    card = _card(client, _order(client, "TOTAL4", costs=("", "")))
    assert "No costs entered for this order." in card and "Total" not in card


def test_in_a_shared_order_only_your_share_of_shipping_and_tax_is_counted(client, db):
    order_id = _order(client, "TOTAL5", shipping="10.00", tax="5.00", costs=("12.00", "8.00"))
    with SessionLocal() as s:                        # hand the $40 line to someone else
        other = User(username="TotalsOther", username_key="totalsother", password_hash="x")
        s.add(other)
        s.flush()
        s.scalar(select(InventoryItem).where(InventoryItem.name == "TOTAL5 water 1")).owner_id = other.id
        s.commit()
    assert "Items $60.00 · Your shipping share $6.00 · Your tax share $3.00 · Total $69.00" in _card(client, order_id)
