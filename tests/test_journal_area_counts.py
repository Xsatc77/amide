"""The over-time body picture: how many days each area was marked, for one side effect or all of them."""

import html
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.journal.area_counts import area_counts, side_effects_marked
from app.models import JournalCustomEffect, JournalEntry, User
from photo_helpers import other_client

TODAY = date.today()


@pytest.fixture(autouse=True)
def _clean(client, me):
    def wipe():
        with SessionLocal() as s:
            s.query(JournalEntry).filter(JournalEntry.owner_id.in_(select(User.id))).delete(synchronize_session=False)
            s.query(JournalCustomEffect).filter(JournalCustomEffect.owner_id == me).delete()
            s.commit()
    wipe()
    yield
    wipe()


def mark(client, days_ago, effect, *areas, tick="side_effects"):
    day = (TODAY - timedelta(days=days_ago)).isoformat()
    data = {"entry_date": day, tick: effect, "areas": [f"{a}@{effect}" for a in areas]}
    assert client.post("/journal/entries", data=data, follow_redirects=False).status_code == 303


def counts(me, effect=None, since=None):
    with SessionLocal() as s:
        return area_counts(s, me, effect, since)


def page(client, **params):
    return html.unescape(client.get("/measurements", params={"tab": "journal", **params}).text)


def test_counts_distinct_days_per_area(client, db, me):
    for ago in (1, 2, 3):
        mark(client, ago, "Headache", "neck")
    mark(client, 4, "Headache", "head", "neck")
    assert counts(me) == {"neck": 4, "head": 1}


def test_a_day_with_two_effects_on_one_area_counts_once(client, db, me):
    day = TODAY.isoformat()
    client.post("/journal/entries", data={"entry_date": day, "side_effects": ["Headache", "Nausea"], "areas": ["head@Headache", "head@Nausea"]})
    assert counts(me) == {"head": 1}


def test_an_effect_filter_limits_the_counts(client, db, me):
    mark(client, 1, "Headache", "head")
    mark(client, 2, "Joint pain", "knee_l", "head")
    assert counts(me, "Joint pain") == {"knee_l": 1, "head": 1} and counts(me, "Headache") == {"head": 1}
    with SessionLocal() as s:
        assert side_effects_marked(s, me) == ["Headache", "Joint pain"]


def test_the_range_excludes_older_days(client, db, me):
    mark(client, 100, "Headache", "head")
    mark(client, 5, "Headache", "neck")
    assert counts(me, since=TODAY - timedelta(days=90)) == {"neck": 1}
    assert counts(me, since=None) == {"head": 1, "neck": 1}
    assert page(client, fx_days="all").count('data-count="1"') >= 2


def test_other_users_marks_are_never_counted(client, db, me):
    mark(client, 1, "Headache", "head")
    with other_client("areasother") as stranger:
        mark(stranger, 1, "Headache", "knee_l")
        mark(stranger, 2, "Nausea", "upper_abdomen")
    assert counts(me) == {"head": 1}
    text = page(client)
    assert 'data-area="knee_l"' in text and 'data-count="0"' in text
    assert "Nausea" not in text.split('id="journal-areas-heading"')[1].split("</section>")[0]


def test_a_removed_custom_effect_still_counts(client, db, me):
    mark(client, 1, "Metallic taste", "face", tick="new_custom_effect")
    with SessionLocal() as s:
        effect_id = s.scalar(select(JournalCustomEffect.id).where(JournalCustomEffect.owner_id == me))
    client.post(f"/journal/custom-effects/{effect_id}/delete")
    assert counts(me, "Metallic taste") == {"face": 1}
    with SessionLocal() as s:
        assert side_effects_marked(s, me) == ["Metallic taste"]


def test_the_page_shades_by_count_and_hides_with_no_marks(client, db, me):
    assert "journal-areas-heading" not in page(client)
    mark(client, 1, "Headache", "neck", "head")
    mark(client, 2, "Headache", "neck")
    mark(client, 3, "Headache", "neck")
    section = page(client).split('id="journal-areas-heading"')[1].split("</section>")[0]
    assert 'data-area="neck"' in section and 'data-count="3"' in section and "Neck: 3 days" in section and "Head: 1 day" in section


def test_an_unknown_range_falls_back_to_90_days(client, db, me):
    mark(client, 100, "Headache", "head")
    mark(client, 2, "Headache", "neck")
    section = page(client, fx_days="bogus").split('id="journal-areas-heading"')[1].split("</section>")[0]
    assert "Neck: 1 day" in section and "Head: 1 day" not in section
    assert '<option value="90" selected>' in section


def test_the_effect_filter_applies_on_the_page(client, db, me):
    mark(client, 1, "Headache", "head")
    mark(client, 1, "Joint pain", "knee_l")
    section = page(client, fx="Joint pain").split('id="journal-areas-heading"')[1].split("</section>")[0]
    assert "Left Knee: 1 day" in section and "Head: 1 day" not in section and '<option value="Joint pain" selected>' in section
