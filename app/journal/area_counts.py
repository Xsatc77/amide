"""How often each body area was marked for a side effect: the numbers behind the Journal's over-time body picture. Own entries only."""

from datetime import date

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from app.models import JournalEffectArea, JournalEntry

RANGES = {"30": 30, "90": 90, "all": None}          # days back from today; None is everything
DEFAULT_RANGE = "90"


def range_key(raw: str | None) -> str:
    return raw if raw in RANGES else DEFAULT_RANGE


def area_counts(session: Session, uid: int, effect: str | None, since: date | None) -> dict[str, int]:
    """{area key: number of days it was marked} over this person's entries on or after `since` (all when None), for one side effect or, when `effect`
    is None, for any (a day counts once per area however many side effects marked it)."""
    query = (select(JournalEffectArea.area, func.count(distinct(JournalEffectArea.entry_id)))
             .join(JournalEntry, JournalEntry.id == JournalEffectArea.entry_id)
             .where(JournalEntry.owner_id == uid).group_by(JournalEffectArea.area))
    if effect:
        query = query.where(JournalEffectArea.effect == effect)
    if since is not None:
        query = query.where(JournalEntry.entry_date >= since)
    return {area: n for area, n in session.execute(query)}


def side_effects_marked(session: Session, uid: int) -> list[str]:
    """The side effect names this person has marked areas for, sorted."""
    rows = session.scalars(select(distinct(JournalEffectArea.effect)).join(JournalEntry, JournalEntry.id == JournalEffectArea.entry_id)
                           .where(JournalEntry.owner_id == uid))
    return sorted(rows, key=str.casefold)
