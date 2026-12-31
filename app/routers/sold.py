"""The Sold page: every sale of the signed-in person's items in one list, so an item whose last unit was sold (and so is gone from Stock) can still be found."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import current_user_id
from app.db import get_session
from app.models import InventoryItem, Sale
from app.templating import templates

router = APIRouter()


@router.get("/inventory/sold")
def sold_page(request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    sales = session.scalars(select(Sale).join(InventoryItem).where(InventoryItem.owner_id == uid)
                            .order_by(Sale.sale_date.desc(), Sale.id.desc())).all()
    known = [s.gain for s in sales if s.gain is not None]
    return templates.TemplateResponse(request, "inventory/sold.html", {
        "sales": sales,
        "total_gain": sum(known),
        "total_revenue": sum(s.price for s in sales),
        "unknown": len(sales) - len(known),
    })
