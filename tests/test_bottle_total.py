"""A liquid's Amount is the whole bottle's drug (strength x volume), and the form says so. Changing the Amount rescales "Taken so far" so what was
already taken stays the same real amount, and the item page warns when one dose would need more than a full syringe."""

from datetime import date, timedelta

import pytest

from app.db import SessionLocal
from app.inventory.rules import field_label
from app.models import (Category, DoseLog, DoseUnit, Frequency, InventoryItem, Medium, Order, OrderItem, Peptide, PeptideSource, Protocol, ProtocolItem, Route)

TODAY = date.today()


@pytest.fixture(autouse=True)
def clean(client, me):
    yield
    with SessionLocal() as s:
        s.query(DoseLog).delete()
        s.query(Protocol).filter(Protocol.name.like("Bottletotal%")).delete(synchronize_session=False)
        s.query(Order).delete()
        s.query(InventoryItem).filter(InventoryItem.name.like("Bottletotal%")).delete(synchronize_session=False)
        s.query(Peptide).filter(Peptide.name.like("Bottletotal%")).delete(synchronize_session=False)
        s.commit()


def make(uid, *, size=250.0, volume=10.0, taken=1.81, dose=66.25, medium=Medium.LIQUID, with_protocol=True):
    with SessionLocal() as s:
        item = InventoryItem(name="Bottletotal Oil", category=Category.MEDICINE, owner_id=uid, count=0, medium=medium, vial_size_mg=size,
                             vial_size_unit=DoseUnit.MG, volume_ml=volume, dosed_units=taken)
        s.add(item)
        s.flush()
        order = Order(order_date=TODAY - timedelta(days=20), arrival_date=TODAY - timedelta(days=10))
        s.add(order)
        s.flush()
        order.items.append(OrderItem(inventory_item_id=item.id, quantity=8, received_quantity=8, lot_number="L1"))
        if with_protocol:
            pep = Peptide(name="Bottletotal Peptide", source=PeptideSource.CUSTOM)
            s.add(pep)
            s.flush()
            p = Protocol(name="Bottletotal Protocol", start_date=TODAY - timedelta(days=5), owner_id=uid)
            s.add(p)
            s.flush()
            s.add(ProtocolItem(protocol_id=p.id, peptide_id=pep.id, dose=dose, dose_unit=DoseUnit.MG, frequency=Frequency.DAILY, route=Route.SUBQ,
                               inventory_item_id=item.id))
        s.commit()
        return item.id


def edit(client, item_id, **over):
    data = {"name": "Bottletotal Oil", "category": "Medicine", "medium": "Liquid", "vial_size_mg": "250", "vial_size_unit": "mg", "volume_ml": "10",
            "dosed_units": "1.81"}
    data.update(over)
    return client.post(f"/inventory/{item_id}", data=data, follow_redirects=False)


def dosed(item_id):
    with SessionLocal() as s:
        return s.get(InventoryItem, item_id).dosed_units


def test_a_liquids_amount_is_labelled_as_the_whole_bottle():
    assert "whole bottle" in field_label("vial_size_mg", Medium.LIQUID)
    assert field_label("vial_size_mg", Medium.PILL) == "Amount per pill"          # the other media keep theirs


def test_the_page_hands_the_liquid_label_to_the_form(client, me):
    item_id = make(me)
    assert "Total amount in the whole bottle" in client.get(f"/inventory/{item_id}").text


def test_changing_the_amount_rescales_what_was_taken(client, me):
    item_id = make(me)                                                            # 1.81 of a 250 mg bottle is 452.5 mg
    assert edit(client, item_id, vial_size_mg="2500").status_code == 303
    assert dosed(item_id) == pytest.approx(0.181, abs=1e-4)                       # the same 452.5 mg of a 2500 mg bottle


def test_a_taken_figure_typed_in_the_same_edit_wins(client, me):
    item_id = make(me)
    edit(client, item_id, vial_size_mg="2500", dosed_units="0.5")
    assert dosed(item_id) == pytest.approx(0.5)


def test_an_edit_that_leaves_the_amount_alone_leaves_taken_alone(client, me):
    item_id = make(me)
    edit(client, item_id, name="Bottletotal Oil")
    assert dosed(item_id) == pytest.approx(1.81)


def test_a_blank_taken_box_still_rescales(client, me):
    item_id = make(me)
    edit(client, item_id, vial_size_mg="2500", dosed_units="")
    assert dosed(item_id) == pytest.approx(0.181, abs=1e-4)


def test_the_item_page_warns_when_one_dose_needs_more_than_a_syringe(client, me):
    item_id = make(me)                                                            # 250 mg in 10 mL is 25 mg/mL: 66.25 mg is 2.65 mL, 265 units
    page = client.get(f"/inventory/{item_id}").text
    assert "265 units" in page and "whole bottle" in page


def test_no_warning_when_the_dose_fits_in_a_syringe(client, me):
    item_id = make(me, size=2500.0, taken=0.18)                                   # 250 mg/mL: 0.265 mL, 26.5 units
    assert "more than one full syringe" not in client.get(f"/inventory/{item_id}").text


def test_no_warning_without_a_protocol_or_for_other_media(client, me):
    item_id = make(me, with_protocol=False)
    assert "more than one full syringe" not in client.get(f"/inventory/{item_id}").text
