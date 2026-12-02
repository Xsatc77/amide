"""The journal entries list names where each side effect was felt, and offers the picture."""

import html
from datetime import date

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import JournalCustomEffect, JournalEntry, Share, ShareCategory, User
from app.models import naive_utcnow as _accepted_now
from tests.test_measurements_page import _logged_in_client

TODAY = date.today()


@pytest.fixture(autouse=True)
def _clean(client, me):
    def wipe():
        with SessionLocal() as s:
            s.query(JournalEntry).filter(JournalEntry.owner_id == me).delete()
            s.query(JournalCustomEffect).filter(JournalCustomEffect.owner_id == me).delete()
            s.commit()
    wipe()
    yield
    wipe()


def cell(client):
    page = html.unescape(client.get("/measurements", params={"tab": "journal"}).text)
    return page.split('data-label="Side effects">')[1].split("</td>")[0]


def test_the_side_effects_cell_names_the_marked_areas(client, db, me):
    client.post("/journal/entries", data={"side_effects": ["Headache", "Nausea"], "areas": ["head@Headache", "neck@Headache"]})
    text = " ".join(cell(client).split())
    assert "Headache (Head, Neck)" in text and "Nausea" in text and "Nausea (" not in text


def test_an_effect_without_marks_reads_as_before(client, db, me):
    client.post("/journal/entries", data={"side_effects": ["Headache", "Nausea"], "side_effects_other": "Itchy"})
    text = " ".join(cell(client).split())
    assert text.startswith("Headache, Nausea, Itchy") and "(" not in text and "View on Body" not in text


def test_custom_effects_show_their_areas_too(client, db, me):
    client.post("/journal/entries", data={"new_custom_effect": "Metallic taste", "areas": "face@Metallic taste"})
    assert "Metallic taste (Face)" in " ".join(cell(client).split())


def test_each_marked_effect_has_a_view_on_body_button(client, db, me):
    client.post("/journal/entries", data={"side_effects": "Headache", "areas": ["head@Headache", "neck@Headache"]})
    c = cell(client)
    assert 'data-action="view-effect-body"' in c and 'data-areas="head neck"' in c and 'data-effect="Headache"' in c


def test_a_shared_viewer_sees_the_areas(client, db, me):
    other = _logged_in_client("AreasSharePartner")
    with SessionLocal() as s:
        other_id = s.scalar(select(User.id).where(User.username_key == "areassharepartner"))
    try:
        other.post("/journal/entries", data={"side_effects": "Joint pain", "areas": ["knee_l@Joint pain"]})
        with SessionLocal() as s:
            s.add(Share(owner_id=other_id, grantee_id=me, category=ShareCategory.PERSONAL_DATA, accepted_at=_accepted_now()))
            s.commit()
        assert "Joint pain (Left Knee)" in " ".join(cell(client).split())
    finally:
        with SessionLocal() as s:
            s.query(Share).filter_by(owner_id=other_id, grantee_id=me, category=ShareCategory.PERSONAL_DATA).delete()
            s.query(JournalEntry).filter_by(owner_id=other_id).delete()
            s.commit()
