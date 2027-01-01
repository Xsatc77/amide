"""A protocol line with no inventory item never uses up stock, so Today says so on that line and links to the protocol to fix it."""

import html

from sqlalchemy import select

from app.db import SessionLocal
from app.models import ProtocolItem
from test_dosing import _setup_protocol_with_vial


def _unlink(pitem_id):
    with SessionLocal() as s:
        s.get(ProtocolItem, pitem_id).inventory_item_id = None
        s.commit()


def test_an_unlinked_line_says_it_will_not_use_up_stock_and_links_to_its_protocol(client, db):
    protocol_id, pitem_id, _vial = _setup_protocol_with_vial(client, db)
    _unlink(pitem_id)
    t = html.unescape(client.get("/today").text)
    assert "Not linked to an inventory item" in t
    assert "won't use up any stock" in t
    assert f'href="/protocols/{protocol_id}/edit"' in t


def test_a_linked_line_has_no_warning(client, db):
    _setup_protocol_with_vial(client, db)
    t = html.unescape(client.get("/today").text)
    assert "Not linked to an inventory item" not in t


def test_logging_an_unlinked_line_still_works(client, db):
    from datetime import date
    protocol_id, pitem_id, _vial = _setup_protocol_with_vial(client, db)
    _unlink(pitem_id)
    r = client.post("/today/log", data={"protocol_id": str(protocol_id), "protocol_item_id": str(pitem_id),
                                        "scheduled_date": date.today().isoformat()}, follow_redirects=False)
    assert r.status_code == 303
