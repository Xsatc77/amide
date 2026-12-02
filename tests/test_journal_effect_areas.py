"""Saving where each ticked side effect is felt from the journal entry form."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import JournalCustomEffect, JournalEffectArea, JournalEntry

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


def marks(me, day=TODAY):
    with SessionLocal() as s:
        entry = s.scalar(select(JournalEntry).where(JournalEntry.owner_id == me, JournalEntry.entry_date == day))
        return sorted((m.effect, m.area) for m in entry.effect_areas) if entry else None


def test_marks_are_saved_for_a_ticked_built_in_effect(client, db, me):
    r = client.post("/journal/entries", data={"side_effects": "Headache", "areas": ["head@Headache", "neck@Headache"]}, follow_redirects=False)
    assert r.status_code == 303
    assert marks(me) == [("Headache", "head"), ("Headache", "neck")]


def test_marks_for_a_ticked_custom_effect_keep_an_awkward_name_intact(client, db, me):
    name = "Pins @ needles | odd"
    client.post("/journal/entries", data={"new_custom_effect": name, "areas": "hand_l@" + name})
    assert marks(me) == [(name, "hand_l")]


def test_unticking_an_effect_drops_its_marks(client, db, me):
    client.post("/journal/entries", data={"side_effects": "Headache", "areas": "head@Headache"})
    assert marks(me) == [("Headache", "head")]
    client.post("/journal/entries", data={"mood": "3"})                       # re-saved with the tick removed
    assert marks(me) == []


def test_a_tampered_key_is_refused_and_nothing_is_saved(client, db, me):
    r = client.post("/journal/entries", data={"side_effects": "Headache", "new_custom_effect": "Brand new", "areas": ["bogus@Headache"]})
    assert r.status_code == 422
    assert marks(me) is None
    with SessionLocal() as s:
        assert s.scalars(select(JournalCustomEffect).where(JournalCustomEffect.owner_id == me)).all() == []


def test_a_malformed_value_is_refused(client, db, me):
    assert client.post("/journal/entries", data={"side_effects": "Headache", "areas": ["head"]}).status_code == 422


def test_marks_for_an_effect_that_is_not_ticked_are_ignored(client, db, me):
    r = client.post("/journal/entries", data={"side_effects": "Nausea", "areas": ["head@Headache", "upper_abdomen@Nausea"]}, follow_redirects=False)
    assert r.status_code == 303
    assert marks(me) == [("Nausea", "upper_abdomen")]


def test_resaving_replaces_the_marks(client, db, me):
    client.post("/journal/entries", data={"side_effects": "Headache", "areas": ["head@Headache", "neck@Headache"]})
    client.post("/journal/entries", data={"side_effects": "Headache", "areas": ["face@Headache"]})
    assert marks(me) == [("Headache", "face")]


def test_a_removed_custom_effect_keeps_its_marks_on_past_days(client, db, me):
    day = (TODAY - timedelta(days=1)).isoformat()
    client.post("/journal/entries", data={"entry_date": day, "new_custom_effect": "Metallic taste", "areas": ["face@Metallic taste"]})
    with SessionLocal() as s:
        effect_id = s.scalar(select(JournalCustomEffect.id).where(JournalCustomEffect.owner_id == me))
    assert client.post(f"/journal/custom-effects/{effect_id}/delete", follow_redirects=False).status_code == 303
    assert marks(me, TODAY - timedelta(days=1)) == [("Metallic taste", "face")]


def test_the_whole_body_can_be_marked_with_other_areas(client, db, me):
    client.post("/journal/entries", data={"side_effects": "Fatigue", "areas": ["whole_body@Fatigue", "head@Fatigue"]})
    assert marks(me) == [("Fatigue", "head"), ("Fatigue", "whole_body")]
