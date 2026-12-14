"""Holding a titrated medicine at one dose, then continuing the titration."""

import html
from datetime import date, timedelta
from types import SimpleNamespace as NS

from sqlalchemy import select

from app.db import SessionLocal
from app.models import DoseUnit, Frequency, Peptide, Protocol, ProtocolItem, Route, TitrationHold, TitrationStep, User
from app.protocols import hold

START = date(2026, 3, 1)
STEPS = [(1, 4, 2.5), (5, 8, 5.0), (9, None, 7.5)]


def _fake(holds=()):
    item = NS(dose=2.5, steps=[NS(start_week=a, end_week=b, dose=d) for a, b, d in STEPS], holds=list(holds))
    return NS(titration_enabled=True, start_date=START), item


def _day(n):
    return START + timedelta(days=n)


def test_without_a_hold_the_dose_follows_the_weeks():
    p, item = _fake()
    assert hold.dose_on(p, item, _day(0)) == (2.5, 1)
    assert hold.dose_on(p, item, _day(28)) == (5.0, 2)


def test_an_open_hold_keeps_the_chosen_dose():
    p, item = _fake([NS(start_date=_day(21), end_date=None, dose=2.5, resume_day=21)])
    assert hold.dose_on(p, item, _day(20)) == (2.5, 1)
    assert hold.dose_on(p, item, _day(200)) == (2.5, 1)


def test_continuing_picks_up_where_the_schedule_paused():
    p, item = _fake([NS(start_date=_day(21), end_date=_day(70), dose=2.5, resume_day=21)])     # one week of step 1 was left
    assert hold.dose_on(p, item, _day(69)) == (2.5, 1)
    assert hold.dose_on(p, item, _day(76)) == (2.5, 1)
    assert hold.dose_on(p, item, _day(77)) == (5.0, 2)


def test_holding_at_another_step_continues_from_that_step():
    p, item = _fake([NS(start_date=_day(7), end_date=_day(14), dose=5.0, resume_day=28)])      # held at step 2 while in step 1
    assert hold.dose_on(p, item, _day(10)) == (5.0, 2)
    assert hold.dose_on(p, item, _day(14)) == (5.0, 2)
    assert hold.dose_on(p, item, _day(42)) == (7.5, 3)                                          # step 2 has had its four weeks


def test_holds_apply_only_while_titration_is_on():
    p, item = _fake([NS(start_date=_day(0), end_date=None, dose=7.5, resume_day=56)])
    p.titration_enabled = False
    assert hold.dose_on(p, item, _day(1)) == (2.5, None)


# ---------------------------------------------------------------- the Today page

def _titrated(start_days_ago=14, titration=True, steps=STEPS):
    with SessionLocal() as s:
        uid = s.scalar(select(User.id).where(User.username_key == "tester"))
        peptide = s.scalar(select(Peptide).where(Peptide.name == "Retatrutide"))
        if peptide is None:
            peptide = Peptide(name="Retatrutide")
            s.add(peptide)
            s.flush()
        protocol = Protocol(name="Climb", start_date=date.today() - timedelta(days=start_days_ago), owner_id=uid, titration_enabled=titration)
        s.add(protocol)
        s.flush()
        item = ProtocolItem(protocol_id=protocol.id, peptide_id=peptide.id, dose=2.5, dose_unit=DoseUnit.MG, frequency=Frequency.DAILY, route=Route.ORAL,
                            steps=[TitrationStep(start_week=a, end_week=b, dose=d) for a, b, d in steps] if titration else [])
        s.add(item)
        s.commit()
        return protocol.id, item.id


def _page(client, url="/today"):
    return html.unescape(client.get(url).text)


def _hold(client, protocol_id, item_id, step):
    return client.post("/today/hold", data={"protocol_id": protocol_id, "protocol_item_id": item_id, "step": step}, follow_redirects=False)


def _continue(client, protocol_id, item_id):
    return client.post("/today/continue", data={"protocol_id": protocol_id, "protocol_item_id": item_id}, follow_redirects=False)


def _holds():
    with SessionLocal() as s:
        return [(h.start_date, h.end_date, h.dose) for h in s.scalars(select(TitrationHold))]


def test_a_titrated_medicine_has_a_hold_button_listing_its_step_doses(client, db):
    _titrated()
    page = _page(client)
    assert 'data-action="open-hold"' in page
    for text in ("2.5 mg", "5 mg", "7.5 mg", "Weeks 1–4", "Weeks 5–8", "Week 9 Onward"):
        assert text in page


def test_a_medicine_without_titration_has_no_hold_button(client, db):
    _titrated(titration=False)
    assert "open-hold" not in _page(client)


def test_hold_keeps_the_chosen_dose_and_offers_continue(client, db):
    pid, item = _titrated()
    assert _hold(client, pid, item, 2).status_code == 303
    assert _holds() == [(date.today(), None, 5.0)]
    page = _page(client)
    assert "<td>5.0 mg" in page and "Held" in page
    assert "Continue Titration" in page and "open-hold" not in page


def test_a_held_dose_is_what_gets_logged(client, db):
    pid, item = _titrated()
    _hold(client, pid, item, 3)
    client.post("/today/log", data={"protocol_id": pid, "protocol_item_id": item, "scheduled_date": date.today().isoformat()})
    assert "7.5 mg" in _page(client)


def test_continue_ends_the_hold(client, db):
    pid, item = _titrated()
    with SessionLocal() as s:
        s.add(TitrationHold(protocol_item_id=item, start_date=date.today() - timedelta(days=7), end_date=None, dose=2.5, resume_day=7))
        s.commit()
    assert _continue(client, pid, item).status_code == 303
    assert _holds() == [(date.today() - timedelta(days=7), date.today(), 2.5)]
    assert 'data-action="open-hold"' in _page(client)


def test_continuing_on_the_day_of_the_hold_takes_it_back(client, db):
    pid, item = _titrated()
    _hold(client, pid, item, 3)
    _continue(client, pid, item)
    assert _holds() == []


def test_hold_refuses_a_step_that_is_not_there_and_a_second_hold(client, db):
    pid, item = _titrated()
    for bad in ("0", "4", "x"):
        assert _hold(client, pid, item, bad).status_code == 422
    _hold(client, pid, item, 1)
    _hold(client, pid, item, 2)
    assert [h[2] for h in _holds()] == [2.5]


def test_nobody_else_can_hold_or_continue(client, db):
    pid, item = _titrated()
    with SessionLocal() as s:
        other = User(username="holdother", username_key="holdother", password_hash="x")
        s.add(other)
        s.flush()
        s.get(Protocol, pid).owner_id = other.id
        s.commit()
    assert _hold(client, pid, item, 2).status_code == 404
    assert _continue(client, pid, item).status_code == 404


def test_a_hold_survives_editing_the_protocol(client, db):
    pid, item = _titrated()
    _hold(client, pid, item, 2)
    with SessionLocal() as s:
        peptide = s.get(ProtocolItem, item).peptide_id
    form = {"name": "Climb renamed", "start_date": (date.today() - timedelta(days=14)).isoformat(), "weeks": "12", "titration": "1", "goal": "fat-loss",
            "items-0-peptide_id": str(peptide), "items-0-dose": "2.5", "items-0-dose_unit": "mg", "items-0-frequency": "daily", "items-0-route": "oral",
            "items-0-steps-0-start_week": "1", "items-0-steps-0-end_week": "4", "items-0-steps-0-dose": "2.5",
            "items-0-steps-1-start_week": "5", "items-0-steps-1-dose": "5"}
    assert client.post(f"/protocols/{pid}", data=form, follow_redirects=False).status_code == 303
    assert [h[2] for h in _holds()] == [5.0]


def test_the_protocols_page_says_when_a_hold_pushes_a_step_past_the_end(client, db):
    pid, item = _titrated(start_days_ago=0)
    with SessionLocal() as s:
        s.get(Protocol, pid).end_date = date.today() + timedelta(days=69)                        # step 3 starts on day 56
        s.commit()
    assert "past the end date" not in _page(client, "/protocols")
    with SessionLocal() as s:
        s.add(TitrationHold(protocol_item_id=item, start_date=date.today(), end_date=date.today() + timedelta(days=21), dose=2.5, resume_day=0))
        s.commit()
    assert "past the end date" in _page(client, "/protocols")


def _edit(client, pid, item, *, unit="mg", second="5", time_of_day="any"):
    with SessionLocal() as s:
        peptide = s.get(ProtocolItem, item).peptide_id
    form = {"name": "Climb", "start_date": (date.today() - timedelta(days=14)).isoformat(), "weeks": "12", "titration": "1", "goal": "fat-loss",
            "items-0-peptide_id": str(peptide), "items-0-dose": "2.5", "items-0-dose_unit": unit, "items-0-frequency": "daily", "items-0-route": "oral",
            "items-0-time_of_day": time_of_day,
            "items-0-steps-0-start_week": "1", "items-0-steps-0-end_week": "4", "items-0-steps-0-dose": "2.5",
            "items-0-steps-1-start_week": "5", "items-0-steps-1-dose": second}
    assert client.post(f"/protocols/{pid}", data=form, follow_redirects=False).status_code == 303


def _held_a_week(item, dose=5.0):
    with SessionLocal() as s:
        s.add(TitrationHold(protocol_item_id=item, start_date=date.today() - timedelta(days=7), end_date=None, dose=dose, resume_day=7))
        s.commit()


def test_a_hold_follows_its_medicine_when_the_time_of_day_is_edited(client, db):
    pid, item = _titrated()
    _held_a_week(item)
    _edit(client, pid, item, time_of_day="am")
    assert _holds() == [(date.today() - timedelta(days=7), None, 5.0)]


def test_editing_away_the_held_dose_ends_the_hold_and_keeps_the_delay(client, db):
    pid, item = _titrated()
    _held_a_week(item)
    _edit(client, pid, item, second="6")
    assert _holds() == [(date.today() - timedelta(days=7), date.today(), 5.0)]
    assert "<td>2.5 mg" in _page(client)


def test_changing_the_dose_unit_ends_the_hold(client, db):
    pid, item = _titrated()
    _held_a_week(item)
    _edit(client, pid, item, unit="mcg")
    assert [h[1] for h in _holds()] == [date.today()]


def test_holds_travel_in_a_protocol_backup_file(client, db):
    pid, item = _titrated()
    _held_a_week(item)
    from app.routers import backup
    with SessionLocal() as s:
        row = backup._protocol_row(s.get(Protocol, pid))
    assert row["items"][0]["holds"] == [{"start_date": (date.today() - timedelta(days=7)).isoformat(), "end_date": None, "dose": 5.0, "resume_day": 7}]
