"""The Year Plan page: every protocol that has not ended on one twelve-month chart, on screen and as a PDF."""

import html
from datetime import timedelta
from io import BytesIO

from pypdf import PdfReader

from app import clock
from app.db import SessionLocal
from app.models import DoseUnit, Frequency, Peptide, PeptideSource, Protocol, ProtocolItem, Route


def protocol_with(me, name, peptide, ended=False, dose=2.0):
    with SessionLocal() as s:
        pep = s.query(Peptide).filter(Peptide.name == peptide).first() or Peptide(name=peptide, source=PeptideSource.CUSTOM, category="Repair blend")
        s.add(pep)
        s.flush()
        today = clock.today()
        p = Protocol(name=name, start_date=today, end_date=today + timedelta(days=29), owner_id=me, short_days=30, repeat_months=3, anchor_start=today, run_number=1,
                     ended_on=today if ended else None)
        s.add(p)
        s.flush()
        s.add(ProtocolItem(protocol_id=p.id, peptide_id=pep.id, dose=dose, dose_unit=DoseUnit.MG, frequency=Frequency.DAILY, route=Route.SUBQ,
                           run_days=10, start_day=1, repeat_months=3))
        s.commit()


def test_the_page_shows_a_row_a_yearly_total_and_a_legend(client, db, me):
    protocol_with(me, "Year One", "Year Plan Peptide")
    t = html.unescape(client.get("/protocols/year-plan").text)
    assert "Year Plan Peptide" in t and "80 mg per year" in t and "20 mg" in t and "Repair blend" in t and "M12" in t and "D1-10" in t


def test_the_same_peptide_in_two_protocols_stays_in_each_with_its_own_total(client, db, me):
    protocol_with(me, "Year One", "Twice Peptide")
    protocol_with(me, "Year Two", "Twice Peptide", dose=1.0)
    t = html.unescape(client.get("/protocols/year-plan").text)
    assert t.count("<strong>Twice Peptide</strong>") == 2 and "80 mg per year" in t and "40 mg per year" in t and "120 mg per year" not in t
    assert t.index("Year One") < t.index("Year Two")


def test_an_ended_protocol_is_left_out(client, db, me):
    protocol_with(me, "Done", "Ended Peptide", ended=True)
    assert "Ended Peptide" not in client.get("/protocols/year-plan").text


def test_with_nothing_to_show_the_page_says_so_and_the_pdf_is_a_404(client, db, me):
    assert "Nothing to show yet" in client.get("/protocols/year-plan").text
    assert client.get("/protocols/year-plan.pdf").status_code == 404


def test_the_pdf_carries_the_rows_totals_and_legend(client, db, me):
    protocol_with(me, "Year One", "Pdf Plan Peptide")
    r = client.get("/protocols/year-plan.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    text = "\n".join(pg.extract_text() for pg in PdfReader(BytesIO(r.content)).pages)
    assert "Year Plan" in text and "Pdf Plan Peptide" in text and "80 mg per year" in text and "Repair blend" in text


def test_the_protocols_page_links_to_it(client, db, me):
    assert 'href="/protocols/year-plan"' in client.get("/protocols").text


def test_nobody_sees_someone_elses_protocols_on_it(client, db, me):
    from photo_helpers import other_client
    protocol_with(me, "Mine", "Private Peptide")
    with other_client("yearother") as member:
        assert "Private Peptide" not in member.get("/protocols/year-plan").text
