import zoneinfo
from datetime import date, datetime, timedelta, timezone as dt_timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.datastructures import UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app import clock, config, journal_compare, journal_photos
from app.auth.deps import current_user_id
from app.security_headers import FILE_HEADERS
from app.db import get_session
from app.templating import templates
from app.sharing import accepted_owner_ids
from app.models import (
    DoseLog, JournalCustomEffect, JournalEffectArea, JournalEntry, JournalEntryCustomEffect, JournalEntrySideEffect, JournalPhoto, JournalQuickNote, JournalSideEffect,
    Share, ShareCategory, User,
)
from app.journal.body_areas import AREAS, area_keys

router = APIRouter()

RATING_FIELDS = ("mood", "energy", "sleep_quality", "appetite")

# The Trends chart: one dotted line per rating, each in its own colour (chosen to read on both the light and the dark colourways).
RATING_SERIES = (
    {"key": "mood", "label": "Mood", "color": "#3b82f6"},
    {"key": "energy", "label": "Energy", "color": "#f59e0b"},
    {"key": "sleep_quality", "label": "Sleep quality", "color": "#a855f7"},
    {"key": "appetite", "label": "Appetite (lower is better)", "color": "#ec4899"},
)
TREND_WIDTH, TREND_HEIGHT, TREND_PAD_X, TREND_PAD_Y = 1100, 300, 28, 26
TREND_NUDGE = 7            # chart units between two lines that share a spot; the pair stays centred on the true height


def rating_chart(series: list[dict]) -> dict | None:
    """The geometry of the Journal's one trend chart. `series` is [{"key", "points": [(date, rating)]}] in RATING_SERIES order; every rating is 1 to 5, so
    all lines share one fixed 1-5 axis and read against each other. Lines whose points land on the same day and rating are moved a little up or down
    (centred on the true height) so none is hidden behind another; a point nobody shares stays exactly where it belongs."""
    from app.routers.measurements import PAD_LEFT, _scaled_points          # deferred: measurements imports this module at load time
    if not series:
        return None
    dates = [d for s in series for d, _ in s["points"]]
    min_d, max_d = min(dates), max(dates)
    info = {item["key"]: item for item in RATING_SERIES}
    placed = {}                                          # (day, rating) -> the keys of the lines that have a point there
    for s in series:
        for d, v in s["points"]:
            placed.setdefault((d, v), []).append(s["key"])
    lines = []
    for s in series:
        points = sorted(s["points"])
        coords = _scaled_points(points, min_d, max_d, 1.0, 5.0, TREND_WIDTH, TREND_HEIGHT, TREND_PAD_X, TREND_PAD_Y, PAD_LEFT)
        shifted = []
        for (d, v), (x, y) in zip(points, coords):
            sharing = placed[(d, v)]
            shifted.append((x, round(y + (sharing.index(s["key"]) - (len(sharing) - 1) / 2) * TREND_NUDGE, 1)))
        lines.append({"key": s["key"], "label": info[s["key"]]["label"], "color": info[s["key"]]["color"], "dash": "1 7",
                      "points": shifted, "raw": points, "poly": " ".join(f"{x},{y}" for x, y in shifted)})
    ticks = [{"value": str(v), "y": round(TREND_HEIGHT - TREND_PAD_Y - (v - 1) / 4 * (TREND_HEIGHT - 2 * TREND_PAD_Y), 1)} for v in (5, 4, 3, 2, 1)]
    return {"width": TREND_WIDTH, "height": TREND_HEIGHT, "series": lines, "min_d": min_d, "max_d": max_d,
            "y_axis": {"ticks": ticks, "left": PAD_LEFT, "right": TREND_WIDTH - TREND_PAD_X}}


def _journal_query(uid: int):
    """This user's journal entries (others' are never visible)."""
    return select(JournalEntry).where(JournalEntry.owner_id == uid).options(
        selectinload(JournalEntry.side_effects), selectinload(JournalEntry.custom_effects), selectinload(JournalEntry.effect_areas),
        selectinload(JournalEntry.quick_notes), selectinload(JournalEntry.photos))


def _shared_journal_query(uid: int):
    """Journal entries owned by anyone who granted this user Personal Data sharing."""
    shared_owner_ids = accepted_owner_ids(uid, ShareCategory.PERSONAL_DATA)
    return select(JournalEntry).where(JournalEntry.owner_id.in_(shared_owner_ids)).options(
        selectinload(JournalEntry.side_effects), selectinload(JournalEntry.custom_effects), selectinload(JournalEntry.effect_areas),
        selectinload(JournalEntry.quick_notes), selectinload(JournalEntry.photos))


def get_or_create_entry(session: Session, owner_id: int, entry_date: date) -> JournalEntry:
    """The existing row for this owner/date, or a newly flushed (not committed) one."""
    entry = session.scalar(
        _journal_query(owner_id).where(JournalEntry.entry_date == entry_date))
    if entry is not None:
        return entry
    entry = JournalEntry(owner_id=owner_id, entry_date=entry_date)
    session.add(entry)
    session.flush()
    return entry


def doses_for(session: Session, owner_id: int, entry_date: date) -> list[dict]:
    """That owner's logged doses on that date. For a shared entry, `owner_id` must be the entry's
    own owner (the sharing user), not the viewer -- the viewer's access to see the entry at all is
    already gated by the sharing query, so no additional check is needed here."""
    rows = session.scalars(
        select(DoseLog).where(DoseLog.owner_id == owner_id, DoseLog.scheduled_date == entry_date)).all()
    return [_dose_dict(r) for r in rows]


def _dose_dict(r) -> dict:
    return {"id": r.id, "peptide_name": r.peptide_name, "dose_value": r.dose_value, "dose_unit": r.dose_unit, "status": r.status}


DUE_WINDOW_DAYS = 30            # a day this recent that had doses due and nothing logged is offered in the Journal, so a forgotten day can be put right


def due_unlogged(session: Session, uid: int, first: date, last: date) -> dict[date, list[dict]]:
    """The doses that were due on each day in [first, last] with no log (taken or skipped) yet, from the person's protocol schedule."""
    from app.calendar.schedule import occurrences
    from app.models import DoseLog, Protocol, ProtocolItem
    protocols = session.scalars(select(Protocol).where(Protocol.owner_id == uid).options(
        selectinload(Protocol.items).selectinload(ProtocolItem.peptide), selectinload(Protocol.items).selectinload(ProtocolItem.steps),
        selectinload(Protocol.items).selectinload(ProtocolItem.cycle_offs), selectinload(Protocol.items).selectinload(ProtocolItem.inventory_item))).all()
    if not protocols:
        return {}
    logs = session.scalars(select(DoseLog).where(DoseLog.owner_id == uid, DoseLog.scheduled_date.between(first, last))).all()
    by_item = {(d.protocol_item_id, d.scheduled_date) for d in logs if d.protocol_item_id is not None}
    by_peptide = {(d.protocol_id, d.peptide_id, d.scheduled_date) for d in logs if d.protocol_item_id is None}      # a log whose line was rebuilt by a protocol edit
    out: dict[date, list[dict]] = {}
    for occ in occurrences(protocols, first, last):
        for it in occ.items:
            if (it.protocol_item_id, occ.date) in by_item or (occ.protocol_id, it.peptide_id, occ.date) in by_peptide:
                continue
            out.setdefault(occ.date, []).append({"protocol_id": occ.protocol_id, "protocol_item_id": it.protocol_item_id, "protocol_name": occ.protocol_name,
                                                 "peptide": it.peptide, "dose": it.dose, "unit": it.unit})
    return out


def workouts_for(session: Session, owner_id: int, entry_date: date) -> list[dict]:
    """That owner's completed workouts on that date, with their estimated calories (None when nothing was estimated).
    Query-time only, same ownership-check reasoning as doses_for: for a shared entry, owner_id must be the entry's own
    owner, not the viewer -- the viewer's access is already gated by the sharing query."""
    from app.models import WorkoutLog  # deferred: avoid a module-load cycle with app.routers.workouts
    rows = session.scalars(
        select(WorkoutLog).where(WorkoutLog.owner_id == owner_id, WorkoutLog.log_date == entry_date)
    ).all()
    return [_workout_dict(r) for r in rows]


def _workout_dict(r) -> dict:
    net = sum(el.net_kcal for el in r.exercise_logs if el.net_kcal)
    gross = sum(el.gross_kcal for el in r.exercise_logs if el.gross_kcal)
    return {
        "id": r.id,
        "edit_url": (f"/workouts/day/{r.plan_day_id}/log?log_date={r.log_date.isoformat()}&return_to=journal" if r.plan_day_id is not None
                     else f"/workouts/free/{r.id}/log?return_to=journal"),           # a plan day that is gone leaves a free-form log, which has its own editor
        "label": r.day_label or (r.plan_day.label if r.plan_day else "Workout"),
        "completed_count": sum(1 for el in r.exercise_logs if el.completed),
        "total_count": len(r.exercise_logs),
        "net_kcal": round(net) if net else None,
        "gross_kcal": round(gross) if gross else None,
    }


def _workout_only_views(session: Session, uid: int, entry_dates: set[date]) -> list[dict]:
    """Rows for the viewer's own days that have a logged workout but no journal entry, so a workout logged from the
    Journal always appears there. Shaped like _entry_view's output. Loaded in three queries however many days there
    are (the logs with their exercises, then that day's doses), not per day."""
    from app.models import DoseLog, WorkoutLog
    logs = session.scalars(
        select(WorkoutLog).where(WorkoutLog.owner_id == uid)
        .options(selectinload(WorkoutLog.exercise_logs), selectinload(WorkoutLog.plan_day))).all()
    by_day: dict[date, list] = {}
    for r in logs:
        if r.log_date not in entry_dates:
            by_day.setdefault(r.log_date, []).append(r)
    if not by_day:
        return []
    doses: dict[date, list] = {}
    for d in session.scalars(select(DoseLog).where(DoseLog.owner_id == uid, DoseLog.scheduled_date.in_(list(by_day)))):
        doses.setdefault(d.scheduled_date, []).append(_dose_dict(d))
    return [{
        "date": day, "mood": None, "energy": None, "sleep_quality": None, "appetite": None, "side_effects": [], "custom_effects": [], "effect_areas": {},
        "side_effects_other": None, "notes": None, "owner_name": None, "quick_notes": [],
        "doses": doses.get(day, []), "workouts": [_workout_dict(r) for r in day_logs], "has_entry": False,
    } for day, day_logs in by_day.items()]


def _workout_day_options(session: Session, uid: int) -> list[dict]:
    """The days of the viewer's active plan, for the Log Workout picker (there is only ever one active plan)."""
    from app.models import WorkoutPlan, WorkoutPlanDay
    rows = session.execute(
        select(WorkoutPlanDay.id, WorkoutPlanDay.label, WorkoutPlan.name)
        .join(WorkoutPlan, WorkoutPlanDay.plan_id == WorkoutPlan.id)
        .where(WorkoutPlan.owner_id == uid, WorkoutPlan.ended_on.is_(None))
        .order_by(WorkoutPlan.created_at.desc(), WorkoutPlanDay.position)).all()
    return [{"id": r[0], "label": r[1], "plan_name": r[2]} for r in rows]


def _local_time_str(dt: datetime, tz_name: str | None) -> str:
    """`dt` (stored/naive-UTC, mirroring app/routers/settings.py's `_format_last_login`) formatted
    as HH:MM in `tz_name` when given, else left as UTC."""
    aware = dt.replace(tzinfo=dt_timezone.utc)
    if tz_name:
        aware = aware.astimezone(zoneinfo.ZoneInfo(tz_name))
    return aware.strftime("%H:%M")


def _areas_by_effect(entry: JournalEntry) -> dict[str, list[str]]:
    """The marked body areas of each side effect on `entry`: {side effect name: [area keys in the area list's order]}."""
    from app.journal.body_areas import AREAS
    order = {a.key: i for i, a in enumerate(AREAS)}
    out: dict[str, list[str]] = {}
    for m in entry.effect_areas:
        out.setdefault(m.effect, []).append(m.area)
    return {effect: sorted(keys, key=lambda k: order.get(k, len(order))) for effect, keys in out.items()}


def _entry_view(entry: JournalEntry, doses: list[dict], workouts: list[dict], owner_name: str | None = None,
                viewer_tz: str | None = None) -> dict:
    return {
        "date": entry.entry_date,
        "mood": entry.mood,
        "energy": entry.energy,
        "sleep_quality": entry.sleep_quality,
        "appetite": entry.appetite,
        "side_effects": [se.side_effect.value for se in entry.side_effects],
        "custom_effects": sorted(c.name for c in entry.custom_effects),
        "side_effects_other": entry.side_effects_other,
        "effect_areas": _areas_by_effect(entry),
        "notes": entry.notes,
        "owner_name": owner_name,
        "quick_notes": [
            {"id": qn.id, "noted_at": qn.noted_at, "time_display": _local_time_str(qn.noted_at, viewer_tz), "text": qn.text}
            for qn in entry.quick_notes
        ],
        "doses": doses,
        "workouts": workouts,
        "photos": [] if owner_name else [{"id": ph.id, "caption": ph.caption} for ph in entry.photos],      # photos are never shown to someone the journal is shared with
        "has_entry": True,
    }


def _parse_areas(raw: list) -> list[tuple[str, str]]:
    """(side effect name, area key) pairs from the form's `areas` values, each written "<area key>@<side effect name>" (split at the first @, so a name may
    contain one). Raises ValueError for a value that is malformed or names an area that does not exist."""
    known = area_keys()
    pairs: list[tuple[str, str]] = []
    for value in raw:
        area, sep, effect = str(value).partition("@")
        if not sep or area not in known or not effect.strip():
            raise ValueError("Invalid body area.")
        pairs.append((effect.strip(), area))
    return pairs


EARLIEST_ENTRY = date(2000, 1, 1)
MAX_CUSTOM_EFFECTS, MAX_CUSTOM_LENGTH = 30, 40


def parse_entry_date(raw: str | None) -> date:
    """An entry's day: today or earlier, no older than 2000. Raises ValueError with a message for the form."""
    try:
        day = date.fromisoformat((raw or "").strip())
    except ValueError:
        raise ValueError("Pick a valid date for the entry.") from None
    if day > clock.today():
        raise ValueError("An entry cannot be for a day that has not happened yet.")
    if day < EARLIEST_ENTRY:
        raise ValueError("That date is too far back.")
    return day


def journal_tab_context(session: Session, viewer_uid: int, form_date: date | None = None, area_effect: str | None = None,
                        area_range: str | None = None) -> dict:
    from app.routers.measurements import _silhouette_shape        # deferred: measurements imports this module at load time
    from app.journal import area_counts as ac
    marked_effects = ac.side_effects_marked(session, viewer_uid)
    chosen_range = ac.range_key(area_range)
    days = ac.RANGES[chosen_range]
    area_effect = area_effect if area_effect in marked_effects else None
    viewer = session.get(User, viewer_uid)
    viewer_tz = viewer.timezone if viewer else None

    own_entries = session.scalars(
        _journal_query(viewer_uid).order_by(JournalEntry.entry_date.desc(), JournalEntry.id.desc())).all()

    shared_entries = session.scalars(
        _shared_journal_query(viewer_uid).order_by(
            JournalEntry.entry_date.desc(), JournalEntry.id.desc())).all()
    owner_ids = {e.owner_id for e in shared_entries}
    owner_names = {}
    if owner_ids:
        owner_names = dict(session.execute(select(User.id, User.username).where(User.id.in_(owner_ids))).all())

    views = [_entry_view(e, doses_for(session, e.owner_id, e.entry_date),
                         workouts_for(session, e.owner_id, e.entry_date), viewer_tz=viewer_tz)
            for e in own_entries]
    views += [
        _entry_view(e, doses_for(session, e.owner_id, e.entry_date),
                   workouts_for(session, e.owner_id, e.entry_date), owner_name=owner_names.get(e.owner_id),
                   viewer_tz=viewer_tz)
        for e in shared_entries
    ]
    views += _workout_only_views(session, viewer_uid, {e.entry_date for e in own_entries})
    today = clock.today()
    due_map = due_unlogged(session, viewer_uid, today - timedelta(days=DUE_WINDOW_DAYS), today)
    own_days = {v["date"] for v in views if not v["owner_name"]}
    for v in views:
        v["due"] = [] if v["owner_name"] else due_map.get(v["date"], [])
    from app.models import DoseLog               # a recent day with doses due, or with doses logged, has no entry yet but is still listed: its doses can be changed here
    logs_by_day: dict[date, list[dict]] = {}
    for r in session.scalars(select(DoseLog).where(DoseLog.owner_id == viewer_uid, DoseLog.scheduled_date.between(today - timedelta(days=DUE_WINDOW_DAYS), today - timedelta(days=1)))
                             .order_by(DoseLog.scheduled_date, DoseLog.id)):
        logs_by_day.setdefault(r.scheduled_date, []).append(_dose_dict(r))
    for day in sorted((d for d in set(due_map) | set(logs_by_day) if d < today and d not in own_days), reverse=True):
        logged = logs_by_day.get(day, [])
        views.append({"date": day, "mood": None, "energy": None, "sleep_quality": None, "appetite": None, "side_effects": [], "custom_effects": [], "effect_areas": {},
                      "side_effects_other": None, "notes": None, "owner_name": None, "quick_notes": [], "doses": logged, "workouts": [],
                      "photos": [], "has_entry": False, "due": due_map.get(day, [])})
    views.sort(key=lambda v: v["date"], reverse=True)
    if viewer is not None:
        from app.food.day_overview import day_overviews       # deferred: the food package imports routers' helpers at load time
        energy = day_overviews(session, viewer, [v["date"] for v in views if not v["owner_name"]])
        for v in views:
            v["day_totals"] = None if v["owner_name"] else energy.get(v["date"])   # not "energy": that key is the 1-5 energy rating

    # Today's own entry (if any), so the "New Entry" dialog can open pre-filled with what's already
    # there instead of blank -- re-saving must edit that same row, not silently wipe it (spec's
    # "Full entry form" section). Only the read side of get_or_create_entry's lookup; never create
    # a row here, since merely opening the dialog/viewing the tab must not touch the database.
    target = form_date or clock.today()                  # the day the entry dialog is for: today, or the earlier day being added or edited
    today_row = session.scalar(_journal_query(viewer_uid).where(JournalEntry.entry_date == target))
    today_entry = (
        _entry_view(today_row, doses_for(session, viewer_uid, target),
                   workouts_for(session, viewer_uid, target), viewer_tz=viewer_tz)
        if today_row is not None else None
    )

    plotted = []
    for item in RATING_SERIES:
        points = [(e.entry_date, float(getattr(e, item["key"]))) for e in own_entries if getattr(e, item["key"]) is not None]
        if len(points) >= 2:                                                   # one day is not a trend
            plotted.append({"key": item["key"], "points": points})
    journal_trend = rating_chart(plotted) if plotted else None

    return {
        "journal_trend": journal_trend,
        "journal_any_shared": any(v.get("owner_name") for v in views),            # the "Shared by" column is only worth its width when someone's entries are in the list
        "journal_entries": views,
        "today_entry": today_entry,
        "journal_form_date": target,
        "journal_form_is_today": target == clock.today(),
        "journal_side_effects": list(JournalSideEffect),
        "area_effects": marked_effects,                        # the Where Side Effects Show Up section appears only when something has been marked
        "area_effect": area_effect, "area_range": chosen_range,
        "area_counts": ac.area_counts(session, viewer_uid, area_effect, clock.today() - timedelta(days=days) if days else None) if marked_effects else {},
        "body_areas": AREAS,
        "body_shape": _silhouette_shape(viewer.sex.value if viewer and viewer.sex else None),
        "journal_custom_effects": session.scalars(select(JournalCustomEffect).where(JournalCustomEffect.owner_id == viewer_uid).order_by(JournalCustomEffect.name)).all(),
        "today_doses": doses_for(session, viewer_uid, clock.today()),
        "workout_day_options": _workout_day_options(session, viewer_uid),
        "today_iso": clock.today().isoformat(),
    }


@router.post("/journal/entries")
async def save_journal_entry(request: Request, session: Session = Depends(get_session),
                             uid: int = Depends(current_user_id)):
    form = await request.form()

    def _raw(field: str) -> str:
        return str(form.get(field, "")).strip()

    errors: dict[str, str] = {}
    values: dict[str, int | None] = {}
    for field in RATING_FIELDS:
        raw = _raw(field)
        if not raw:
            values[field] = None
            continue
        try:
            value = int(raw)
        except ValueError:
            errors[field] = f"{field.replace('_', ' ').title()} must be a whole number between 1 and 5."
            continue
        if not 1 <= value <= 5:
            errors[field] = f"{field.replace('_', ' ').title()} must be between 1 and 5."
            continue
        values[field] = value

    entry_day = clock.today()
    if _raw("entry_date"):
        try:
            entry_day = parse_entry_date(_raw("entry_date"))
        except ValueError as exc:
            errors["entry_date"] = str(exc)

    posted_side_effects = [str(v) for v in form.getlist("side_effects")]
    valid_values = {se.value for se in JournalSideEffect}
    for v in posted_side_effects:
        if v not in valid_values:
            errors["side_effects"] = "Invalid side effect."

    try:
        posted_areas = _parse_areas(form.getlist("areas"))
    except ValueError as exc:
        posted_areas = []
        errors["areas"] = str(exc)

    # The person's own side effects: tick some from their list and/or add one new name (kept in the list for next time).
    own = {c.name.casefold(): c for c in session.scalars(select(JournalCustomEffect).where(JournalCustomEffect.owner_id == uid))}
    ticked: list[str] = []
    for name in (str(v).strip() for v in form.getlist("custom_effects")):
        if not name:
            continue
        if name.casefold() not in own:
            errors["custom_effects"] = "That side effect is not on your list."
        elif own[name.casefold()].name not in ticked:
            ticked.append(own[name.casefold()].name)
    new_name = " ".join(_raw("new_custom_effect").split())
    if new_name:
        if len(new_name) > MAX_CUSTOM_LENGTH:
            errors["new_custom_effect"] = f"Use {MAX_CUSTOM_LENGTH} characters or fewer."
        elif new_name.casefold() not in own and len(own) >= MAX_CUSTOM_EFFECTS:
            errors["new_custom_effect"] = f"Your list can hold {MAX_CUSTOM_EFFECTS} side effects. Remove one first."

    if errors:
        # Re-render the Journal tab (same template/context as the normal GET), not a bare
        # HTTPException -- follows this app's established errors-dict-and-`err()`-macro convention
        # (see app/routers/measurements.py's create_measurement / _render).
        from app.routers import measurements  # deferred: measurements imports this module at load time
        return measurements._render(request, session, uid, tab="journal", errors=errors, status_code=422, extra={"journal_edit": _raw("entry_date")})

    entry = get_or_create_entry(session, uid, entry_day)
    entry.mood = values["mood"]
    entry.energy = values["energy"]
    entry.sleep_quality = values["sleep_quality"]
    entry.appetite = values["appetite"]
    entry.side_effects_other = _raw("side_effects_other") or None
    entry.notes = _raw("notes") or None

    # Replace the child rows -- delete-then-recreate, matching this app's usual convention (e.g.
    # app/routers/protocols.py's save_protocol clearing p.goals/p.items before rebuilding them).
    entry.side_effects.clear()
    session.flush()
    entry.side_effects = [JournalEntrySideEffect(side_effect=JournalSideEffect(v)) for v in posted_side_effects]
    if new_name:
        if new_name.casefold() not in own:
            session.add(JournalCustomEffect(owner_id=uid, name=new_name))
            ticked.append(new_name)
        elif own[new_name.casefold()].name not in ticked:
            ticked.append(own[new_name.casefold()].name)
    entry.custom_effects.clear()
    session.flush()
    entry.custom_effects = [JournalEntryCustomEffect(name=n) for n in ticked]

    # Where each ticked side effect is felt: only for effects that are ticked on this entry (unticking one drops its marks).
    ticked_names = {n.casefold(): n for n in [*posted_side_effects, *ticked]}
    entry.effect_areas.clear()
    session.flush()
    entry.effect_areas = [JournalEffectArea(effect=ticked_names[e.casefold()], area=a)
                          for e, a in dict.fromkeys(posted_areas) if e.casefold() in ticked_names]

    session.commit()
    return RedirectResponse("/measurements?tab=journal", status_code=303)


@router.post("/journal/entries/{entry_date}/delete")
def delete_journal_entry(entry_date: date, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """Delete one of the signed-in person's own journal entries (its side-effect ticks and quick notes go with it)."""
    entry = session.scalar(select(JournalEntry).where(JournalEntry.owner_id == uid, JournalEntry.entry_date == entry_date))
    if entry is None:
        raise HTTPException(404, "Journal entry not found")
    files = [ph.filename for ph in entry.photos]
    session.delete(entry)
    session.commit()
    for name in files:
        journal_photos.delete_file(name)
    return RedirectResponse("/measurements?tab=journal", status_code=303)


@router.post("/journal/custom-effects/{effect_id}/delete")
def delete_custom_effect(effect_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """Take a side effect off the person's own list. Days that already recorded it keep it."""
    effect = session.get(JournalCustomEffect, effect_id)
    if effect is None or effect.owner_id != uid:
        raise HTTPException(404, "Not found")
    session.delete(effect)
    session.commit()
    return RedirectResponse("/measurements?tab=journal", status_code=303)


@router.post("/journal/quick-note")
async def add_quick_note(request: Request, session: Session = Depends(get_session),
                         uid: int = Depends(current_user_id)):
    form = await request.form()
    text = str(form.get("text", "")).strip()
    if not text:
        # Silent no-op (spec's "Quick-capture box" section) -- no blank timestamped row, and no
        # raw JSON error page; just bounce back to the Dashboard as if nothing was submitted.
        return RedirectResponse("/dashboard", status_code=303)

    entry = get_or_create_entry(session, uid, clock.today())
    session.add(JournalQuickNote(entry_id=entry.id, text=text))
    session.commit()
    return RedirectResponse("/dashboard", status_code=303)


# ---- quick notes: change or remove one ------------------------------------------------------------------------------------------------------

def _own_quick_note(session: Session, note_id: int, uid: int) -> JournalQuickNote:
    note = session.get(JournalQuickNote, note_id)
    if note is None or note.entry.owner_id != uid:
        raise HTTPException(404, "Not found")          # never 403: that would confirm someone else's note exists
    return note


@router.post("/journal/quick-notes/{note_id}/edit")
async def edit_quick_note(note_id: int, request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    note = _own_quick_note(session, note_id, uid)
    text = str((await request.form()).get("text", "")).strip()
    if text:                                           # an emptied box changes nothing: Delete is the way to remove a note
        note.text = text
        session.commit()
    return RedirectResponse("/measurements?tab=journal", status_code=303)


@router.post("/journal/quick-notes/{note_id}/delete")
def delete_quick_note(note_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    session.delete(_own_quick_note(session, note_id, uid))
    session.commit()
    return RedirectResponse("/measurements?tab=journal", status_code=303)


# ---- photos kept with a journal day -----------------------------------------------------------------------------------------------------------

def _own_photo(session: Session, photo_id: int, uid: int) -> JournalPhoto:
    photo = session.get(JournalPhoto, photo_id)
    if photo is None or photo.entry.owner_id != uid:
        raise HTTPException(404, "Not found")          # never 403: that would confirm someone else's photo exists
    return photo


def _photo_file(photo: JournalPhoto):
    try:
        path = journal_photos.photo_path(photo.filename)
    except ValueError:
        raise HTTPException(404, "Not found") from None
    if not path.is_file():
        raise HTTPException(404, "Not found")
    return path


_NO_STORE = FILE_HEADERS             # no-store, nosniff, and a sandboxing Content-Security-Policy on every photo


@router.get("/journal/compare")
def compare_page(request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """Pick a day of the week: the four ratings for just that weekday across history, set against every other day. Only the viewer's own entries."""
    q = request.query_params
    today = clock.today()
    weekday = journal_compare.parse_weekday(q.get("day"), default=today.weekday())
    range_key = journal_compare.parse_range(q.get("range"))
    entries = journal_compare.entries_since(session.scalars(select(JournalEntry).where(JournalEntry.owner_id == uid)).all(), today, range_key)
    points = journal_compare.weekday_points(entries, weekday)
    shown = [{"key": item["key"], "points": points[item["key"]]} for item in RATING_SERIES if points[item["key"]]]
    stats = {s["key"]: s for s in journal_compare.weekday_stats(entries, weekday)}
    pattern = journal_compare.weekday_averages(entries)
    info = {item["key"]: item for item in RATING_SERIES}
    return templates.TemplateResponse(request, "journal/compare.html", {
        "weekdays": journal_compare.WEEKDAYS, "weekday": weekday, "weekday_name": journal_compare.WEEKDAYS[weekday][1],
        "ranges": journal_compare.RANGES, "range_key": range_key, "range_label": journal_compare.range_label(range_key),
        "chart": rating_chart(shown) if shown else None,
        "stats": [stats[k] | {"label": info[k]["label"], "color": info[k]["color"]} for k in journal_compare.RATINGS],
        "pattern": [{"label": info[k]["label"], "color": info[k]["color"], "averages": pattern[k]} for k in journal_compare.RATINGS]})


@router.get("/journal/photos/{photo_id}")
def photo_full(photo_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    path = _photo_file(_own_photo(session, photo_id, uid))
    return Response(path.read_bytes(), media_type="image/jpeg", headers=_NO_STORE)


@router.get("/journal/photos/{photo_id}/thumb")
def photo_thumb(photo_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    path = _photo_file(_own_photo(session, photo_id, uid))
    try:
        return Response(journal_photos.thumbnail_jpeg(path), media_type="image/jpeg", headers=_NO_STORE)
    except journal_photos.PhotoError:
        raise HTTPException(404, "Not found") from None


@router.post("/journal/photos")
async def add_photos(request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """Add one or more photos to a journal day (today unless a date is given), creating the day's entry if there is none yet."""
    from app.routers import measurements          # imported here: measurements imports this module
    form = await request.form()
    caption = str(form.get("caption", "")).strip()
    errors: list[str] = []
    try:
        day = parse_entry_date(str(form.get("entry_date", "")) or clock.today().isoformat())
    except ValueError as exc:
        day = None
        errors.append(str(exc))
    if len(caption) > 200:
        errors.append("The caption is 200 characters at most.")
    uploads = [f for f in form.getlist("file") if isinstance(f, UploadFile) and f.filename]
    if not uploads:
        errors.append("Choose a photo to upload.")
    existing = 0
    if day is not None:
        entry = session.scalar(_journal_query(uid).where(JournalEntry.entry_date == day))
        existing = len(entry.photos) if entry is not None else 0
        if existing + len(uploads) > journal_photos.MAX_PER_DAY:
            errors.append(f"A day can hold at most {journal_photos.MAX_PER_DAY} photos.")
    cleaned: list[bytes] = []
    if not errors:
        for upload in uploads:
            try:
                cleaned.append(journal_photos.process_upload(await upload.read(config.MAX_UPLOAD_BYTES + 1)))
            except journal_photos.PhotoError as exc:
                errors.append(f"{upload.filename}: {exc}")
    if errors:
        return measurements._render(request, session, uid, tab="journal", status_code=422, extra={"journal_photo_error": " ".join(errors),
                                                                                                 "journal_photo_posted": {"entry_date": str(form.get("entry_date", "")), "caption": caption}})
    entry = get_or_create_entry(session, uid, day)
    names = [journal_photos.store(jpeg) for jpeg in cleaned]
    for name in names:
        session.add(JournalPhoto(entry_id=entry.id, filename=name, caption=caption or None))
    try:
        session.commit()
    except Exception:
        session.rollback()
        for name in names:
            journal_photos.delete_file(name)
        raise
    return RedirectResponse("/measurements?tab=journal", status_code=303)


@router.post("/journal/photos/{photo_id}/delete")
def delete_photo(photo_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    photo = _own_photo(session, photo_id, uid)
    name = photo.filename
    session.delete(photo)
    session.commit()
    journal_photos.delete_file(name)
    return RedirectResponse("/measurements?tab=journal", status_code=303)


def journal_logged_dates(session: Session, uid: int, start: date, end: date) -> set[date]:
    """Days in [start, end] with a completed entry of the owner's own: one saved from the full form (a quick note alone leaves every rating empty). Used for the Calendar marker."""
    rows = session.scalars(select(JournalEntry.entry_date).where(
        JournalEntry.owner_id == uid, JournalEntry.entry_date.between(start, end),
        or_(JournalEntry.mood.is_not(None), JournalEntry.energy.is_not(None), JournalEntry.sleep_quality.is_not(None), JournalEntry.appetite.is_not(None))))
    return set(rows)
