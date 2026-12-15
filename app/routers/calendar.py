"""Calendar: the signed-in user's protocols projected onto month / week / day views."""

import time
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import clock, secretbox
from app.auth.deps import current_user_id
from app.calendar.ical import build_calendar
from app.calendar.layout import initials, month_rows, month_weeks
from app.calendar.schedule import DueItem, Occurrence, as_needed, occurrences, week_number, week_start
from app.db import get_session
from app.ingest.tokens import RateLimiter
from app.models import DoseLog, DoseStatus, Protocol, ProtocolItem, TimeOfDay, User
from app.routers.protocols import get_today
from app.templating import templates

router = APIRouter()
feed_limiter = RateLimiter(60, 60.0)      # feed fetches per minute from one address: a calendar app polls hourly, a guesser far faster

VIEWS = ("month", "week", "day")
SLOTS = [(m, m.value) for m in TimeOfDay]
PALETTE_SIZE = 8


def _url(view: str, day: date) -> str:
    return f"/calendar?view={view}&date={day.isoformat()}"


def _add_months(day: date, n: int) -> date:
    month = day.month - 1 + n
    year, month = day.year + month // 12, month % 12 + 1
    for d in (day.day, 30, 29, 28):  # keep the day, or the month's last day
        try:
            return date(year, month, d)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def _dose_text(item: DueItem) -> str:
    return f"{item.dose:g} {item.unit}" if item.dose is not None else "Dose not set"


def _item_json(item: DueItem, logged: bool = False) -> dict:
    return {"peptide": item.peptide, "dose": _dose_text(item), "step": item.step, "item_id": item.protocol_item_id, "logged": logged,
            "time": item.time_of_day.label, "route": item.route, "inventory": item.inventory}


def _details(occs: list[Occurrence], colors: dict[int, int], adherence: dict[str, str], item_adherence: dict | None = None, today: date | None = None) -> dict:
    item_adherence = item_adherence or {}
    return {
        f"{o.protocol_id}|{o.date.isoformat()}": {
            "name": o.protocol_name, "date": f"{o.date:%A, %B} {o.date.day}, {o.date.year}",
            "color": colors.get(o.protocol_id, 0),
            "status": adherence.get(f"{o.protocol_id}|{o.date.isoformat()}", "upcoming"),
            "edit_url": f"/protocols/{o.protocol_id}/edit", "today": o.date == today,
            "items": [_item_json(i, item_adherence.get((i.protocol_item_id, o.date)) in ("on_time", "late")) for i in o.items],
        }
        for o in occs
    }


def _by_slot(occ: Occurrence, slot: TimeOfDay) -> list[DueItem]:
    return [i for i in occ.items if i.time_of_day is slot]


def _item_status(item_logs: list[DoseLog], occ_date: date, today: date) -> str:
    """The effective status of a single due item for one occurrence date: 'missed' | 'late' |
    'upcoming' | 'on_time'. Mirrors missed_items()' logged/unlogged distinction, but per item
    rather than per occurrence -- a day is only 'on_time' when *every* item due that day was
    logged on time (see the spec's "all logged on-time -> on_time" rule)."""
    if not item_logs:
        return "missed" if occ_date < today else "upcoming"
    if any(l.status == DoseStatus.SKIPPED and l.labs_skip for l in item_logs):
        return "on_time"                      # skipped on purpose for labs: not a missed dose
    if any(l.status == DoseStatus.MISSED or l.status == DoseStatus.SKIPPED for l in item_logs):
        return "missed"
    if any(l.status == DoseStatus.LATE for l in item_logs):
        return "late"
    return "on_time"


def _adherence(session: Session, uid: int, occs: list[Occurrence],
               today: date) -> tuple[dict[str, str], dict[tuple[int, date], str]]:
    """Two views of the same per-item logs: an aggregate 'on_time'|'late'|'missed'|'upcoming' per
    '{protocol_id}|{date}' key (the worst status across every item due that occurrence -- used by
    the Day view's one-card-per-protocol dot and the click-through detail dialog), and a second,
    finer-grained dict keyed by (protocol_item_id, date) giving each individual due item's own
    status (used by the Month/Week views' per-item marks, so a logged AM dose and a silently missed
    PM dose on the same protocol/day show as two differently-colored marks instead of collapsing to
    one aggregate dot).

    Logs are grouped by (protocol_item_id, scheduled_date) rather than (protocol_id,
    scheduled_date): grouping by protocol alone would let one logged item on a multi-item day mask
    a sibling item that was never logged (a real display bug found in review -- e.g. an AM item
    logged on time and a PM item silently missed would otherwise show a green dot). Every DoseLog
    created via /today/log always sets protocol_item_id, never None, so this key is reliable.
    """
    protocol_ids = {o.protocol_id for o in occs}
    if not protocol_ids:
        return {}, {}
    logs = session.scalars(
        select(DoseLog).where(DoseLog.owner_id == uid, DoseLog.protocol_id.in_(protocol_ids))).all()
    by_key: dict[tuple[int, date], list[DoseLog]] = {}
    for log in logs:
        by_key.setdefault((log.protocol_item_id, log.scheduled_date), []).append(log)

    precedence = {"missed": 0, "late": 1, "upcoming": 2, "on_time": 3}
    aggregate, per_item = {}, {}
    for occ in occs:
        item_statuses = []
        for item in occ.items:
            key = (item.protocol_item_id, occ.date)
            status = _item_status(by_key.get(key, []), occ.date, today)
            per_item[key] = status
            item_statuses.append(status)
        agg = min(item_statuses, key=lambda s: precedence[s]) if item_statuses else \
            ("missed" if occ.date < today else "upcoming")
        aggregate[f"{occ.protocol_id}|{occ.date.isoformat()}"] = agg
    return aggregate, per_item


@router.get("/calendar/feed/{token}.ics", include_in_schema=False)
def calendar_feed(token: str, request: Request, session: Session = Depends(get_session)):
    """The private iCal feed: the owner's doses from a week ago to three months ahead. Authenticated by the secret in the address alone,
    so it is rate limited per client address (a wrong guess counts too) and never cached or leaked through a Referer header."""
    if not feed_limiter.allow(request.client.host if request.client else "-", time.monotonic()):
        raise HTTPException(429, "Too many requests", headers={"Retry-After": "60"})
    user = session.scalar(select(User).where(User.calendar_token_hash == secretbox.token_hash(token))) if token else None
    if user is None:
        raise HTTPException(404)
    today = clock.today()
    protocols = session.scalars(select(Protocol).where(Protocol.owner_id == user.id).options(
        selectinload(Protocol.items).selectinload(ProtocolItem.peptide), selectinload(Protocol.items).selectinload(ProtocolItem.steps),
        selectinload(Protocol.items).selectinload(ProtocolItem.cycle_offs), selectinload(Protocol.items).selectinload(ProtocolItem.inventory_item))).all()
    body = build_calendar(occurrences(protocols, today - timedelta(days=7), today + timedelta(days=90)))
    return Response(body, media_type="text/calendar; charset=utf-8", headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})


@router.get("/calendar")
def calendar_page(request: Request, view: str = "month", date_param: str | None = Query(None, alias="date"),
                  session: Session = Depends(get_session), today: date = Depends(get_today),
                  uid: int = Depends(current_user_id)):
    view = view if view in VIEWS else "month"
    try:
        anchor = date.fromisoformat(date_param) if date_param else today
    except ValueError:
        anchor = today

    protocols = session.scalars(
        select(Protocol).where(Protocol.owner_id == uid).order_by(Protocol.id).options(
            selectinload(Protocol.items).selectinload(ProtocolItem.peptide),
            selectinload(Protocol.items).selectinload(ProtocolItem.steps),
            selectinload(Protocol.items).selectinload(ProtocolItem.cycle_offs),
            selectinload(Protocol.items).selectinload(ProtocolItem.inventory_item),
        )).all()
    colors = {p.id: i % PALETTE_SIZE for i, p in enumerate(protocols)}

    from app.goals import GOALS_BY_SLUG
    goal_color = {p.id: GOALS_BY_SLUG[g].color for p in protocols for g in p.goal_slugs[:1] if g in GOALS_BY_SLUG}      # the colour of the protocol's first goal tile
    ctx: dict = {"view": view, "anchor": anchor, "today": today, "colors": colors, "slots": SLOTS, "url": _url,
                 "goal_color": goal_color}
    from app.calendar.schedule import item_edges
    edges = {item_id: pair for p in protocols for item_id, pair in item_edges(p).items()}
    ctx["item_first"] = {i: first for i, (first, _last) in edges.items()}        # the first dose of each medicine: its own start, not the protocol's
    ctx["item_last"] = {i: last for i, (_first, last) in edges.items() if last is not None}
    if view == "month":
        weeks = month_weeks(anchor)
        first, last = weeks[0][0], weeks[-1][-1]
        prev, nxt = _add_months(anchor, -1), _add_months(anchor, 1)
        title = f"{anchor:%B %Y}"
    elif view == "week":
        first = week_start(anchor)
        last = first + timedelta(days=6)
        prev, nxt = anchor - timedelta(days=7), anchor + timedelta(days=7)
        span = f"{first:%b} {first.day}–{last.day}" if first.month == last.month \
            else f"{first:%b} {first.day} – {last:%b} {last.day}"
        title = f"Week {week_number(first)} · {span}, {last.year}"
    else:
        first = last = anchor
        prev, nxt = anchor - timedelta(days=1), anchor + timedelta(days=1)
        title = f"{anchor:%A, %B} {anchor.day}, {anchor.year}"

    occs = occurrences(protocols, first, last)
    adherence, item_adherence = _adherence(session, uid, occs, today)
    ctx |= {"title": title, "prev_url": _url(view, prev), "next_url": _url(view, nxt),
            "today_url": _url(view, today), "data": {"occurrences": _details(occs, colors, adherence, item_adherence, today)},
            "adherence": adherence, "item_adherence": item_adherence, "initials": initials}

    from app.routers.fitness_test import fitness_test_logged_dates  # deferred: mirrors workouts' own
    from app.routers.workouts import scheduled_workout_titles  # deferred imports, same reasoning
    ctx["workout_titles"] = scheduled_workout_titles(session, uid, first, last)
    ctx["workout_dates"] = set(ctx["workout_titles"])
    from app.workouts import moves as workout_moves  # deferred, like the imports above
    ctx["workouts_early"] = workout_moves.coming_on(session, uid, anchor, today) if view == "day" else []
    ctx["fitness_test_dates"] = fitness_test_logged_dates(session, uid, first, last)
    from app.routers.journal import journal_logged_dates  # deferred, like the two above
    ctx["journal_dates"] = journal_logged_dates(session, uid, first, last)
    from app import photo_reminders
    ctx["photo_entries"] = photo_reminders.calendar_entries(session, uid, first, last)
    ctx["photo_marks"] = {day: [text for text, _ in entries] for day, entries in ctx["photo_entries"].items()}
    from app.protocols import repeat                  # deferred, like the ones above
    ctx["course_marks"] = repeat.calendar_dates(session, uid, first, last)

    if view == "month":
        ctx["rows"] = month_rows(weeks, occs, colors)
    elif view == "week":
        days = [first + timedelta(days=i) for i in range(7)]
        cells = {key: [[(o, it) for o in occs if o.date == d for it in _by_slot(o, slot)] for d in days]
                 for slot, key in SLOTS}
        used = [(slot, key) for slot, key in SLOTS if any(cells[key])]          # a slot nothing is due in takes no row: the later ones move up
        ctx |= {"days": days, "cells": cells, "slots": used}
    else:
        ctx["sections"] = [(slot, key, [(o, _by_slot(o, slot)) for o in occs if _by_slot(o, slot)])
                           for slot, key in SLOTS]
        ctx["as_needed"] = as_needed(protocols, anchor)
        ctx["dose_text"] = _dose_text
        ctx["nothing"] = not occs and not ctx["as_needed"]
    return templates.TemplateResponse(request, "calendar/calendar.html", ctx)
