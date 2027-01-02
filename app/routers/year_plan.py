"""The Year Plan: a twelve-month chart for each protocol that has not ended, on screen and as a PDF. Each protocol stands alone: its peptides,
every cycle of a peptide on that peptide's one row, and nothing from another protocol."""

from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import clock
from app.auth.deps import current_user_id
from app.db import get_session
from app.models import Protocol, ProtocolItem
from app.portfolio.pdf import build_year_plan
from app.portfolio.timeline import PALETTE, protocol_charts, x_fraction
from app.templating import templates

router = APIRouter()


def _charts(session: Session, uid: int) -> list:
    protocols = session.scalars(select(Protocol).where(Protocol.owner_id == uid, Protocol.ended_on.is_(None)).order_by(Protocol.start_date, Protocol.id).options(
        selectinload(Protocol.items).selectinload(ProtocolItem.peptide), selectinload(Protocol.items).selectinload(ProtocolItem.steps),
        selectinload(Protocol.items).selectinload(ProtocolItem.cycle_offs))).all()
    return protocol_charts(protocols, clock.today())


@router.get("/protocols/year-plan")
def year_plan(request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    today = clock.today()
    sections = []
    for protocol, chart in _charts(session, uid):
        months = chart["months"]
        for row in chart["rows"]:
            row["bars"] = [{**b, "left": round(100 * x_fraction(months, b["begin"]), 3),
                            "width": round(100 * ((1.0 if b["end"] is None else x_fraction(months, b["end"] + timedelta(days=1))) - x_fraction(months, b["begin"])), 3)}
                           for b in row["blocks"]]
        sections.append({"protocol": protocol, "chart": chart,
                         "today_left": round(100 * x_fraction(months, today), 3) if months[0] <= today else None})
    return templates.TemplateResponse(request, "protocols/year_plan.html", {"sections": sections, "palette": PALETTE})


@router.get("/protocols/year-plan.pdf")
def year_plan_pdf(session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    charts = [(p.name, chart) for p, chart in _charts(session, uid)]
    if not charts:
        return Response("Nothing to show: no protocol has a peptide yet.", status_code=404)
    return Response(build_year_plan(charts, clock.today()), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="year-plan.pdf"', "Cache-Control": "no-store"})
