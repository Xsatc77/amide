"""A dose bigger than what is left in the open vial: Today warns, offers a new vial, and the draw is split across the vials so each one is right."""

import html
from datetime import date

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import ActiveVial, DoseLog, DoseUnit, InventoryItem, User
from test_dosing import _setup_protocol_with_vial          # one 5 mg/mL vial with 2.0 mL, a 2 mg daily dose (0.4 mL, 40 units)


def second_vial(item_name="Retatrutide", conc=5.0, left=2.0, discard_by=date(2099, 6, 1)):
    with SessionLocal() as s:
        uid = s.scalar(select(User.id).where(User.username_key == "tester"))
        item_id = s.scalar(select(InventoryItem.id).where(InventoryItem.name == item_name))
        vial = ActiveVial(owner_id=uid, inventory_item_id=item_id, concentration_mg_ml=conc, water_ml=2.0, dose_value=2.0, dose_unit=DoseUnit.MG, doses_total=5,
                          date_mixed=date.today(), discard_by=discard_by, volume_remaining_ml=left)
        s.add(vial)
        s.commit()
        return vial.id


def set_left(vial_id, ml):
    with SessionLocal() as s:
        s.get(ActiveVial, vial_id).volume_remaining_ml = ml
        s.commit()


def log(client, protocol_id, pitem_id):
    return client.post("/today/log", data={"protocol_id": str(protocol_id), "protocol_item_id": str(pitem_id), "scheduled_date": date.today().isoformat()},
                       follow_redirects=False)


def left(vial_id):
    with SessionLocal() as s:
        return s.get(ActiveVial, vial_id).volume_remaining_ml


def test_a_dose_bigger_than_the_vial_takes_the_rest_from_the_next_open_vial(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    set_left(first, 0.3)                                   # 30 units left; the dose needs 40
    second = second_vial()
    r = log(client, protocol_id, pitem_id)
    assert r.status_code == 303 and f"empty_vial={first}" in r.headers["location"]
    assert left(first) == 0 and left(second) == pytest.approx(1.9)           # 0.1 mL (10 units) from the new one
    with SessionLocal() as s:
        [entry] = s.scalars(select(DoseLog)).all()
        assert entry.volume_ml == pytest.approx(0.4) and entry.active_vial_id == first
        assert [(d["vial_id"], round(d["ml"], 4)) for d in entry.vial_draws] == [(first, 0.3), (second, 0.1)]


def test_undo_gives_each_vial_its_own_share_back(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    set_left(first, 0.3)
    second = second_vial()
    log(client, protocol_id, pitem_id)
    with SessionLocal() as s:
        entry_id = s.scalar(select(DoseLog.id))
    assert client.post("/today/undo", data={"dose_log_id": str(entry_id)}, follow_redirects=False).status_code == 303
    assert left(first) == pytest.approx(0.3) and left(second) == pytest.approx(2.0)


def test_the_split_follows_each_vials_own_strength(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    set_left(first, 0.2)                                   # 1 mg of the 2 mg dose
    second = second_vial(conc=2.5)                         # the other 1 mg is 0.4 mL of the weaker vial
    log(client, protocol_id, pitem_id)
    assert left(first) == 0 and left(second) == pytest.approx(1.6)


def test_with_no_other_vial_the_dose_still_logs_and_the_vial_empties(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    set_left(first, 0.3)
    assert log(client, protocol_id, pitem_id).status_code == 303
    assert left(first) == 0
    with SessionLocal() as s:
        assert s.scalar(select(DoseLog.vial_draws)) is None


def test_a_dose_that_fits_is_not_split(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    second = second_vial()
    log(client, protocol_id, pitem_id)
    assert left(first) == pytest.approx(1.6) and left(second) == 2.0
    with SessionLocal() as s:
        assert s.scalar(select(DoseLog.vial_draws)) is None


def today(client):
    return " ".join(html.unescape(client.get("/today").text).split())


def test_today_warns_that_the_vial_will_run_out_and_offers_a_new_one(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    set_left(first, 0.3)
    page = today(client)
    assert "About 30 units left in this vial; this dose needs 40 units." in page
    assert "vial-short" in page and "Reconstitute A New Vial</a></div>" in page


def test_with_a_second_vial_open_today_says_where_the_rest_comes_from(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    set_left(first, 0.3)
    second_vial()
    page = today(client)
    assert "30 units from this vial, then 10 units from your next open vial" in page
    assert "Reconstitute A New Vial</a></div>" not in page


def test_no_warning_when_the_vial_covers_the_dose(client, db):
    _setup_protocol_with_vial(client, db)
    page = today(client)
    assert "left in this vial" not in page and "vial-short" not in page.split("</style>")[-1].split("<dialog")[0]


def test_the_injection_picker_gets_the_vial_amounts_to_warn_as_the_units_change(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    set_left(first, 0.3)
    page = html.unescape(client.get("/today").text)
    assert '"vial_left_ml": 0.3' in page and '"vial_next": false' in page and "data-site-vial" in page


# ---------------------------------------------------------------- fixing a dose that was already logged against one vial

def logged_against_one_vial(client, db, first_left=0.3):
    """Today's case: the dose was logged while only the first vial was known (it gave all it had), then a second vial was mixed."""
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db, dose=4.0)       # 4 mg at 5 mg/mL is 0.8 mL, 80 units
    set_left(first, first_left)
    log(client, protocol_id, pitem_id)
    with SessionLocal() as s:
        entry_id = s.scalar(select(DoseLog.id))
    return entry_id, first, second_vial()


def split(client, entry_id, other, units="30"):
    return client.post("/today/split-draw", data={"dose_log_id": str(entry_id), "other_vial_id": str(other), "first_units": units}, follow_redirects=False)


def test_the_new_vial_takes_what_the_first_one_could_not_give(client, db):
    entry_id, first, second = logged_against_one_vial(client, db)
    assert split(client, entry_id, second).status_code == 303
    assert left(first) == 0 and left(second) == pytest.approx(1.5)                     # 80 units drawn: 30 from the first, 50 from the second
    with SessionLocal() as s:
        entry = s.get(DoseLog, entry_id)
        assert [(d["vial_id"], round(d["ml"], 4)) for d in entry.vial_draws] == [(first, 0.3), (second, 0.5)]


def test_a_first_vial_that_was_drawn_the_whole_dose_gets_the_difference_back(client, db):
    entry_id, first, second = logged_against_one_vial(client, db, first_left=2.0)       # it gave all 0.8 mL, leaving 1.2
    split(client, entry_id, second)
    assert left(first) == pytest.approx(1.7) and left(second) == pytest.approx(1.5)


def test_a_fixed_dose_can_still_be_undone(client, db):
    entry_id, first, second = logged_against_one_vial(client, db)
    split(client, entry_id, second)
    client.post("/today/undo", data={"dose_log_id": str(entry_id)})
    assert left(second) == pytest.approx(2.0)


def test_the_fix_refuses_nonsense(client, db):
    entry_id, first, second = logged_against_one_vial(client, db)
    assert split(client, entry_id, second, units="80").status_code == 422             # the whole dose cannot have come from the first vial
    assert split(client, entry_id, second, units="abc").status_code == 422
    assert split(client, entry_id, first).status_code == 422                          # not the same vial
    assert split(client, entry_id, 999999).status_code == 422
    assert left(second) == 2.0
    assert split(client, entry_id, second).status_code == 303
    assert split(client, entry_id, second).status_code == 422                         # already split: undo it and log again to change it


def test_someone_elses_dose_cannot_be_fixed(client, db):
    from photo_helpers import other_client
    entry_id, first, second = logged_against_one_vial(client, db)
    with other_client("splitother") as stranger:
        assert stranger.post("/today/split-draw", data={"dose_log_id": str(entry_id), "other_vial_id": str(second), "first_units": "30"}).status_code == 404


def test_today_offers_the_fix_on_a_dose_when_another_vial_is_open(client, db):
    entry_id, first, second = logged_against_one_vial(client, db)
    assert "Drew From Two Vials" in today(client)
    split(client, entry_id, second)
    assert "Drew From Two Vials" not in today(client)


def test_today_does_not_offer_the_fix_with_no_other_vial(client, db):
    protocol_id, pitem_id, first = _setup_protocol_with_vial(client, db)
    log(client, protocol_id, pitem_id)
    assert "Drew From Two Vials" not in today(client)
