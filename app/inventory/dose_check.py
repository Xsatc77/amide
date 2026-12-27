"""A liquid's strength is its Amount over its Volume, so an Amount that is really the strength (250 mg of a 10 mL bottle that holds 2,500 mg) makes every
dose look ten times too big. This finds the doses on the person's running protocols that would not fit in one full 1 mL syringe, so the item page can say so."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.dosing import syringe
from app.models import Category, InventoryItem, Medium, Protocol, ProtocolItem

FULL_SYRINGE_ML = 1.0


def oversized_doses(session: Session, uid: int, item: InventoryItem) -> list[dict]:
    """One entry per distinct dose of this liquid, on the person's running protocols, that needs more than a full syringe: the dose, its mL and its units."""
    if item.category != Category.MEDICINE or item.medium != Medium.LIQUID:
        return []
    conc = syringe.concentration(None, item)
    if conc is None:
        return []
    lines = session.execute(
        select(ProtocolItem.dose, ProtocolItem.dose_unit).join(Protocol, Protocol.id == ProtocolItem.protocol_id)
        .where(Protocol.owner_id == uid, Protocol.ended_on.is_(None), Protocol.paused.is_(False),
               ProtocolItem.inventory_item_id == item.id, ProtocolItem.dose.is_not(None))).all()
    out, seen = [], set()
    for dose, unit in lines:
        ml = syringe.volume_for(dose, unit, conc)
        if ml is None or ml <= FULL_SYRINGE_ML + 1e-9 or (dose, unit) in seen:
            continue
        seen.add((dose, unit))
        out.append({"dose": f"{dose:g} {unit.value}", "ml": round(ml, 2), "units": round(ml * syringe.DEFAULT_UNITS_PER_ML), "per_ml": round(conc.per_ml, 2),
                    "per_ml_unit": conc.unit})
    return out
