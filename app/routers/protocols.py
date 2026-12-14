import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app import clock
from app.auth.deps import current_user_id
from app.calendar.schedule import missed_items, occurrences
from app.db import get_session
from app.goals import GOALS, GOALS_BY_SLUG
from app.library.price_lists.analysis import rematch_items
from app.sharing import accepted_owner_ids
from app.models import (
    WEEKDAY_LETTERS, WEEKDAY_NAMES, UserMedicine, Category, DoseLog, DoseUnit, Frequency, GoalPeptide, InventoryItem, Medium, Peptide, PeptideSource,
    Protocol, ProtocolGoal, ProtocolItem, ProtocolItemCycleOff, Route, Share, ShareCategory, TimeOfDay, TitrationStep,
    User,
)
from app.protocols.course_totals import compute_course_totals
from app.protocols import repeat
from app.protocols.repeat import REPEAT_CHOICES
from app.protocols.forms import (
    ParsedProtocol, blank_state, parse_protocol_form, state_from_form, state_from_protocol,
)
from app.dosing import syringe
from app.library.conflicts import DISCLAIMER
from app.library.interactions import cautions_for
from app.protocols import alerts as alerts_mod
from app.protocols import premade, switching, transfer
from app.protocols.tiers import builder_tiers
from app.protocols.titration import ramp
from app.protocols import hold as titration_hold
from app.protocols.status import Status, current_week, day_number, protocol_status
from app.templating import templates
from app.routers._ints import parse_int

router = APIRouter()

# How far back the Protocol page's catch-up ("recent Missed items") list looks, regardless of how
# long ago the protocol's start_date was -- see edit_protocol.
CATCH_UP_WINDOW_DAYS = 14


def get_today() -> date:
    """Today's date; a dependency so tests can pin it."""
    return clock.today()


def _protocol_query(uid: int):
    """This user's protocols (others' are never visible)."""
    return select(Protocol).where(Protocol.owner_id == uid).options(
        selectinload(Protocol.goals),
        selectinload(Protocol.items).selectinload(ProtocolItem.peptide),
        selectinload(Protocol.items).selectinload(ProtocolItem.steps),
        selectinload(Protocol.items).selectinload(ProtocolItem.cycle_offs),
    )


def _shared_protocol_query(uid: int):
    """Protocols owned by anyone who granted this user Personal Data sharing."""
    shared_owner_ids = accepted_owner_ids(uid, ShareCategory.PERSONAL_DATA)
    return select(Protocol).where(Protocol.owner_id.in_(shared_owner_ids)).options(
        selectinload(Protocol.goals),
        selectinload(Protocol.items).selectinload(ProtocolItem.peptide),
        selectinload(Protocol.items).selectinload(ProtocolItem.steps),
        selectinload(Protocol.items).selectinload(ProtocolItem.cycle_offs),
    )


def _get_protocol(session: Session, protocol_id: int, uid: int) -> Protocol:
    p = session.scalar(_protocol_query(uid).where(Protocol.id == protocol_id))
    if p is None:
        raise HTTPException(404, "Protocol not found")
    return p


# ---------------------------------------------------------------- display helpers

def _amount(value: float, unit) -> str:
    return f"{value:g} {unit.value}"


def describe_item(item: ProtocolItem) -> str:
    """e.g. "250 mcg · Daily · AM · SubQ"."""
    parts = [_amount(item.dose, item.dose_unit) if item.dose is not None else "Dose not set"]
    if item.frequency is Frequency.EVERY_N_DAYS and item.every_n_days:
        parts.append(f"Every {item.every_n_days} days")
    elif item.frequency is Frequency.WEEKDAYS and item.weekdays:
        parts.append(", ".join(WEEKDAY_NAMES[d] for d in item.weekdays))
    else:
        parts.append(item.frequency.label)
    if item.time_of_day is not TimeOfDay.ANY:
        parts.append(item.time_of_day.label)
    parts.append(item.route.label)
    return " · ".join(parts)


def _step_text(protocol: Protocol, item: ProtocolItem, today: date) -> str | None:
    week = current_week(protocol.start_date, today)
    dose, number = titration_hold.dose_on(protocol, item, today)
    if week is None or number is None:
        return None
    held = titration_hold.open_hold(item)
    return f"Week {week} · step {number}: {_amount(dose, item.dose_unit)}" + (" · Held" if held else "")


def _hold_note(protocol: Protocol, item: ProtocolItem) -> str | None:
    dose = titration_hold.missed_last_step(protocol, item)
    return f"Because of a hold, {dose} now falls past the end date." if dose else None


def _view(p: Protocol, today: date, owner_name: str | None = None, inventory=None) -> dict:
    return {
        "p": p,
        "status": protocol_status(p, today),
        "day": day_number(p.start_date, today),
        "owner_name": owner_name,
        "items": [
            {
                "name": it.peptide.name,
                "dose_set": it.dose is not None,
                "desc": describe_item(it),
                "step": _step_text(p, it, today) if p.titration_enabled else None,
                "hold_note": _hold_note(p, it),
                "line": it,
                "switch": switching.options(it, inventory) if inventory else [],
            }
            for it in p.items
        ],
    }


# ---------------------------------------------------------------- pages

@router.get("/protocols")
def list_protocols(request: Request, session: Session = Depends(get_session), today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    repeat.roll_forward(session, uid, today)                      # a finished repeating short course moves on to its next run before it is listed
    protocols = session.scalars(_protocol_query(uid).order_by(Protocol.created_at.desc(), Protocol.id.desc())).all()
    inventory = list(session.scalars(select(InventoryItem).where(InventoryItem.owner_id == uid)))
    views = [_view(p, today, inventory=inventory) for p in protocols]
    # Active, Paused, and Scheduled protocols all get a card in the Active Protocols section (each
    # its own banner color) -- only Ended protocols drop to Saved. Within the section, cards group
    # by status in this fixed order, each group sorted by start date.
    active = []
    for status in (Status.ACTIVE, Status.PAUSED, Status.SCHEDULED):
        active += sorted((v for v in views if v["status"] is status), key=lambda v: v["p"].start_date)
    saved = [v for v in views if v["status"] is Status.ENDED]

    shared_protocols = session.scalars(
        _shared_protocol_query(uid).order_by(Protocol.created_at.desc(), Protocol.id.desc())).all()
    owner_ids = {p.owner_id for p in shared_protocols}
    owner_names = {}
    if owner_ids:
        owner_names = dict(session.execute(select(User.id, User.username).where(User.id.in_(owner_ids))).all())
    shared_views = [_view(p, today, owner_name=owner_names.get(p.owner_id)) for p in shared_protocols]

    inventory_by_id = {i.id: i for i in session.scalars(
        select(InventoryItem).where(InventoryItem.owner_id == uid))}
    peptide_ids = {it.peptide_id for v in views for it in v["p"].items}
    normally_supplied_by_id = {p.id: p for p in session.scalars(
        select(Peptide).where(Peptide.id.in_(peptide_ids)))} if peptide_ids else {}
    course_totals = {
        v["p"].id: [
            {"peptide": t.peptide, "unit": t.unit, "as_needed": t.as_needed, "total_amount": t.total_amount,
             "vials_estimate": t.vials_estimate, "bac_water_ml": t.bac_water_ml, "note": t.note,
             "library_specifications": t.library_specifications}
            for t in totals
        ] if (totals := compute_course_totals(v["p"], inventory_by_id, normally_supplied_by_id)) is not None else None
        for v in views
    }

    return templates.TemplateResponse(request, "protocols/list.html",
                                      {"active_views": active, "saved_views": saved, "shared_views": shared_views,
                                       "goals": GOALS, "statuses": list(Status), "course_totals": course_totals,
                                       "routes": list(Route), "dose_units": list(DoseUnit),
                                       "premade_groups": premade.groups(), "import_error": request.query_params.get("import_error", "")[:300],
                                       "today": today.isoformat(),
                                       "alert_counts": {p.id: len(alerts_mod.for_protocol(session, p, uid)) for p in protocols}})


@router.get("/protocols/split-dose")
def split_dose_plan(request: Request, uid: int = Depends(current_user_id)):
    """The plan for a split dose: ?total=&period=&period_unit=days|weeks&injections= (the builder's split-dose helper)."""
    from app.protocols.split import SplitError, split_dose
    q = request.query_params
    try:
        return split_dose(q.get("total"), q.get("period"), q.get("period_unit"), q.get("injections"))
    except SplitError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/protocols/titration-steps")
def titration_steps(request: Request, uid: int = Depends(current_user_id)):
    """The step rows for a ramp: ?start=&increase=&weeks=&target= (the builder's ramp helper)."""
    q = request.query_params
    try:
        return {"steps": ramp(q.get("start"), q.get("increase"), q.get("weeks"), q.get("target"))}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def print_items(p: Protocol) -> list[dict]:
    """One protocol's lines as the print page and the Protocol Portfolio show them: name, dose and schedule, titration steps, off weeks, notes."""
    items = []
    for it in p.items:
        steps = []
        if p.titration_enabled:
            for st in it.steps:
                span = f"Weeks {st.start_week}-{st.end_week}" if st.end_week and st.end_week != st.start_week else (f"Week {st.start_week}" if st.end_week else f"Week {st.start_week} onward")
                steps.append(f"{span}: {_amount(st.dose, it.dose_unit)}")
        items.append({"name": it.peptide.name, "desc": describe_item(it), "notes": it.notes, "steps": steps,
                      "off": [f"Off in weeks {c.start_week}-{c.end_week}" if c.end_week != c.start_week else f"Off in week {c.start_week}" for c in it.cycle_offs]})
    return items


@router.get("/protocols/{protocol_id}/print")
def print_protocol(protocol_id: int, request: Request, session: Session = Depends(get_session), today: date = Depends(get_today),
                   uid: int = Depends(current_user_id)):
    """A one-page printable view: the owner's protocol, or one shared with them."""
    p = session.scalar(_protocol_query(uid).where(Protocol.id == protocol_id)) or session.scalar(_shared_protocol_query(uid).where(Protocol.id == protocol_id))
    if p is None:
        raise HTTPException(404, "Protocol not found")
    return templates.TemplateResponse(request, "protocols/print.html", {"p": p, "items": print_items(p), "status": protocol_status(p, today), "goals": [g for g in GOALS if g.slug in p.goal_slugs]})


def _alert_protocol(session: Session, protocol_id: int, uid: int) -> Protocol:
    p = session.scalar(_protocol_query(uid).where(Protocol.id == protocol_id)) or session.scalar(_shared_protocol_query(uid).where(Protocol.id == protocol_id))
    if p is None:
        raise HTTPException(404, "Protocol not found")
    return p


@router.get("/protocols/{protocol_id}/alerts.json")
def protocol_alerts_json(protocol_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    found = alerts_mod.for_protocol(session, _alert_protocol(session, protocol_id, uid), uid)
    return JSONResponse({"findings": [f.as_dict() for f in found], "disclaimer": DISCLAIMER}, headers={"Cache-Control": "no-store"})


@router.get("/protocols/{protocol_id}/alerts")
def protocol_alerts_page(protocol_id: int, request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    p = _alert_protocol(session, protocol_id, uid)
    found = alerts_mod.for_protocol(session, p, uid)
    return templates.TemplateResponse(request, "protocols/alerts.html", {"p": p, "findings": [f.as_dict() for f in found], "disclaimer": DISCLAIMER})


@router.post("/protocols/alerts-preview")
async def protocol_alerts_preview(request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """Alerts for the builder form as it stands. An unfinished form (it would not save) gets an empty report."""
    parsed, errors = _parse(session, await _read_form(request), uid)
    found = [] if errors else [f.as_dict() for f in alerts_mod.for_parsed(session, parsed, uid)]
    return JSONResponse({"findings": found, "disclaimer": DISCLAIMER, "incomplete": bool(errors)}, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- builder

def _builder_data(session: Session, state: dict, errors: dict, *, is_new: bool, uid: int) -> dict:
    stacks: dict[str, list[int]] = {g.slug: [] for g in GOALS}
    for gp in session.scalars(select(GoalPeptide).order_by(GoalPeptide.goal, GoalPeptide.position)):
        stacks.setdefault(gp.goal, []).append(gp.peptide_id)

    # Get inventory items (linked to this user) - only Medicines (not BAC Water or Supplies)
    inventory = session.scalars(select(InventoryItem).where(InventoryItem.owner_id == uid, InventoryItem.category == Category.MEDICINE)
                                .order_by(InventoryItem.name)).all()

    # Get all peptides, sorted alphabetically
    # Library specifications will be shown in the UI when available
    peptides = session.scalars(select(Peptide).order_by(Peptide.name)).all()

    meds = list(session.scalars(select(UserMedicine.name).where(UserMedicine.owner_id == uid)))
    cautions = {}
    for pp in peptides if meds else []:
        found = cautions_for(pp.name, pp.aliases, meds)
        if found:
            cautions[str(pp.id)] = found

    def choices(enum_cls):
        return [[m.value, m.label] for m in enum_cls]

    return {
        "state": state,
        "errors": errors,
        "cautions": cautions,
        "tiers": builder_tiers(session),
        "is_new": is_new,
        "goals": [{"slug": g.slug, "label": g.label, "description": g.description} for g in GOALS],
        "stacks": stacks,
        "peptides": [{"id": pp.id, "name": pp.name, "aliases": pp.aliases, "card_class": pp.card_class,
                      "card_number": pp.card_number, "library_specifications": pp.library_specifications} for pp in peptides],
        "inventory": [
            {"id": i.id, "name": i.name, "vial_size_mg": i.vial_size_mg, "medium": i.medium.value if i.medium else None, "lot": i.lot_label}
            for i in inventory
        ],
        "options": {
            "dose_unit": choices(DoseUnit),
            "frequency": choices(Frequency),
            "time_of_day": choices(TimeOfDay),
            "route": choices(Route),
            "weekdays": [[d, WEEKDAY_NAMES[d]] for d in WEEKDAY_LETTERS],
            "repeat": [[str(months), label] for months, label in REPEAT_CHOICES],
        },
    }


_FIELD_LABELS = {"name": "Name", "goal": "Goals", "start_date": "Start date", "end_date": "End date", "weeks": "Length in weeks", "items": "Peptides",
                 "peptide_id": "Peptide", "new_name": "Peptide name", "dose": "Dose", "dose_unit": "Unit", "frequency": "Frequency", "every_n_days": "Days between doses",
                 "weekdays": "Days of the week", "time_of_day": "Time of day", "route": "Route", "inventory_item_id": "Inventory item", "notes": "Notes",
                 "start_week": "Start week", "end_week": "End week", "weeks_off": "Weeks off"}


def _error_summary(session: Session, state: dict, errors: dict) -> list[str]:
    """One plain line per problem, saying which peptide or step it belongs to, for the banner above the form ("Please fix the highlighted fields" alone
    sends people hunting for what is wrong)."""
    lines = []
    for key, message in errors.items():
        parts = key.split("-")
        if parts[0] != "items" or len(parts) < 3 or not (parse_int(parts[1]) is not None):
            lines.append(f"{_FIELD_LABELS.get(key, key.replace('_', ' ').capitalize())}: {message}")
            continue
        n = int(parts[1])
        raw = (state.get("items") or [])[n] if n < len(state.get("items") or []) else {}
        name = raw.get("new_name") or ""
        if (parse_int(raw.get("peptide_id", "")) is not None):
            pep = session.get(Peptide, int(raw["peptide_id"]))
            name = pep.name if pep else name
        who = f"Peptide {n + 1}" + (f" ({name})" if name else "")
        where = f", step {int(parts[3]) + 1}" if len(parts) > 4 and parts[2] == "steps" and (parse_int(parts[3]) is not None) else (
            f", cycle-off {int(parts[3]) + 1}" if len(parts) > 4 and parts[2] == "cycle_offs" and (parse_int(parts[3]) is not None) else "")
        field = parts[-1]
        lines.append(f"{who}{where}, {_FIELD_LABELS.get(field, field.replace('_', ' '))}: {message}")
    return lines


def _render_builder(request: Request, session: Session, state: dict, *, errors: dict | None = None,
                    protocol: Protocol | None = None, repeat_of: Protocol | None = None,
                    today: date, status_code: int = 200,
                    dose_history: list | None = None, missed: list | None = None, syringe_units: dict | None = None):
    is_new = protocol is None
    return templates.TemplateResponse(
        request,
        "protocols/builder.html",
        {
            "state": state,
            "errors": errors or {},
            "error_summary": _error_summary(session, state, errors or {}) if errors else [],
            "protocol": protocol,
            "repeat_of": repeat_of,
            "status": protocol_status(protocol, today) if protocol else None,
            "action": "/protocols" if is_new else f"/protocols/{protocol.id}",
            "builder_data": _builder_data(session, state, errors or {}, is_new=is_new, uid=request.state.user.id),
            "dose_history": dose_history or [],
            "missed": missed or [],
            "syringe_units": syringe_units or {},
        },
        status_code=status_code,
    )


async def _read_form(request: Request) -> dict[str, list[str]]:
    form = await request.form()
    return {key: [str(v) for v in form.getlist(key)] for key in form.keys()}


def _find_or_create_peptide(session: Session, name: str) -> Peptide:
    # The name column uses NOCASE collation, so this match ignores case.
    existing = session.scalar(select(Peptide).where(Peptide.name == name))
    if existing:
        return existing
    peptide = Peptide(name=name, source=PeptideSource.CUSTOM)
    session.add(peptide)
    session.flush()
    rematch_items(session)
    return peptide


def save_protocol(session: Session, p: Protocol, parsed: ParsedProtocol) -> Protocol:
    """Write validated builder values onto `p`, replacing its goals, peptides and titration steps.

    Every edit clears and rebuilds all ProtocolItem rows below (simplest way to reconcile arbitrary
    add/remove/reorder from the builder form) -- but DoseLog.protocol_item_id has
    ondelete="SET NULL", so without special handling every previously-logged dose would go orphaned
    on ANY edit, even a no-op rename: Calendar's adherence, the Protocol page's catch-up list, and
    Today's already-logged-today filter all match exclusively on protocol_item_id, so a NULLed row
    would silently look unlogged again. Before the old items are deleted, each one's DoseLog rows
    are re-pointed to whichever NEW item is its best match -- identified by (peptide_id,
    time_of_day), the stable "what this represents" identity across an edit even when dose,
    frequency or route changed. NULL is still correct when nothing in the edited protocol matches
    that identity any more (e.g. the peptide was removed)."""
    p.name = parsed.name
    p.start_date = parsed.start_date
    p.end_date = parsed.end_date
    p.notes = parsed.notes
    p.titration_enabled = parsed.titration_enabled
    cadence_changed = p.repeat_months != parsed.repeat_months
    p.short_days, p.repeat_months = parsed.short_days, parsed.repeat_months
    if parsed.short_days and (p.anchor_start is None or p.id is None):
        p.anchor_start, p.run_number = parsed.start_date, 1          # a new short course: its first run starts here
    elif parsed.short_days and cadence_changed:
        p.anchor_start, p.run_number = parsed.start_date, 1          # the items now come round at another pace: count again from this run
    elif parsed.short_days and p.anchor_start != parsed.start_date and p.run_number == 1:
        p.anchor_start = parsed.start_date                            # still on the first run: moving the start moves the whole series
    elif not parsed.short_days:
        p.anchor_start, p.run_number = None, 1

    logs_by_old_key: dict[tuple[int, TimeOfDay], list[int]] = {}
    held = titration_hold.snapshot(p.items) if p.id is not None else []        # the lines are rebuilt below; a hold stays with its medicine
    if p.id is not None:
        old_key_by_item_id = {it.id: (it.peptide_id, it.time_of_day) for it in p.items}
        if old_key_by_item_id:
            old_logs = session.scalars(
                select(DoseLog).where(DoseLog.protocol_id == p.id,
                                      DoseLog.protocol_item_id.in_(list(old_key_by_item_id)))).all()
            for log in old_logs:
                key = old_key_by_item_id[log.protocol_item_id]
                logs_by_old_key.setdefault(key, []).append(log.id)

    if p.id is None:
        session.add(p)
    else:
        # Remove the old rows first so re-adding the same goal doesn't collide on its primary key.
        p.goals.clear()
        p.items.clear()
        session.flush()

    p.goals = [ProtocolGoal(goal=g) for g in parsed.goals]
    new_items = []
    for position, it in enumerate(parsed.items):
        peptide_id = it.peptide_id if it.peptide_id is not None else _find_or_create_peptide(session, it.new_name).id
        new_item = ProtocolItem(
            peptide_id=peptide_id, position=position, dose=it.dose, dose_unit=it.dose_unit,
            frequency=it.frequency, every_n_days=it.every_n_days, weekdays=it.weekdays,
            time_of_day=it.time_of_day, route=it.route, inventory_item_id=it.inventory_item_id, notes=it.notes,
            start_day=it.start_day, run_days=it.run_days, repeat_months=it.repeat_months, first_run=it.first_run,
            steps=[TitrationStep(start_week=s.start_week, end_week=s.end_week, dose=s.dose) for s in it.steps],
            cycle_offs=[ProtocolItemCycleOff(start_week=c.start_week, end_week=c.end_week)
                       for c in it.cycle_offs],
        )
        p.items.append(new_item)
        new_items.append(new_item)

    titration_hold.carry_over(held, new_items, clock.today())

    if logs_by_old_key:
        session.flush()  # new_items need real, persisted ids before DoseLog rows can point at them
        new_item_id_by_key: dict[tuple[int, TimeOfDay], int] = {}
        for new_item in new_items:
            new_item_id_by_key.setdefault((new_item.peptide_id, new_item.time_of_day), new_item.id)
        for key, log_ids in logs_by_old_key.items():
            new_item_id = new_item_id_by_key.get(key)  # None is correct: nothing left in the protocol matches
            # A bulk UPDATE, not session.get()-then-set: the DELETE above already triggered the DB's
            # own ondelete="SET NULL" for these rows at the database level, but any of them still
            # cached in this session's identity map from the old_logs query above wouldn't reflect
            # that -- if the new value happens to equal what was already in memory (e.g. an id SQLite
            # reused), the ORM would see "no change" and silently skip writing it, leaving the
            # database's NULL in place despite the object looking correct in memory.
            session.execute(update(DoseLog).where(DoseLog.id.in_(log_ids)).values(protocol_item_id=new_item_id))

    session.commit()
    return p


def _parse(session: Session, form: dict[str, list[str]], uid: int):
    return parse_protocol_form(
        form,
        peptide_ids=set(session.scalars(select(Peptide.id))),
        inventory_ids=set(session.scalars(select(InventoryItem.id).where(InventoryItem.owner_id == uid))),
    )


def _known_peptide_id(session: Session, name: str) -> int | None:
    """The library peptide a premade's name refers to, by name or alias (case-insensitive), else None."""
    wanted = name.strip().lower()
    for pp in session.scalars(select(Peptide)):
        if pp.name.lower() == wanted or wanted in [a.strip().lower() for a in (pp.aliases or "").split(",")]:
            return pp.id
    return None


@router.get("/protocols/new")
def new_protocol(request: Request, session: Session = Depends(get_session), today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    if template := premade.BY_SLUG.get(request.query_params.get("premade", "")):
        return _render_builder(request, session, premade.to_state(template, lambda n: _known_peptide_id(session, n), today), today=today)
    goals = [g for g in dict.fromkeys(request.query_params.getlist("goal")) if g in GOALS_BY_SLUG]
    return _render_builder(request, session, blank_state(goals, today), today=today)


@router.post("/protocols/import")
async def import_protocol(request: Request, session: Session = Depends(get_session), today: date = Depends(get_today),
                          uid: int = Depends(current_user_id)):
    """Build a protocol from a protocol file (see app.protocols.transfer), starting on the chosen date. The builder's own checks apply."""
    from urllib.parse import quote
    posted = await request.form()
    upload = posted.get("file")
    start = str(posted.get("start_date") or "").strip() or today.isoformat()

    def refuse(message: str):
        return RedirectResponse(f"/protocols?import_error={quote(message)}", status_code=303)

    if upload is None or not hasattr(upload, "read"):
        return refuse("Choose a protocol file to import.")
    raw = await upload.read(transfer.MAX_BYTES + 1)
    if len(raw) > transfer.MAX_BYTES:
        return refuse("That file is too large to be a protocol file.")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        form = transfer.to_form(data, start, lambda n: _known_peptide_id(session, n))
    except (ValueError, UnicodeDecodeError) as err:
        return refuse(str(err) if isinstance(err, transfer.TransferError) else "That file is not a protocol file Amide can read.")
    parsed, errors = _parse(session, form, uid)
    if errors:                                                   # show it in the builder, with what is wrong marked, so it can be fixed and saved
        return _render_builder(request, session, state_from_form(form), errors=errors, today=today, status_code=422)
    save_protocol(session, Protocol(owner_id=uid), parsed)
    return RedirectResponse("/protocols", status_code=303)


@router.get("/protocols/{protocol_id}/export")
def export_protocol(protocol_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """The protocol as a file that Import on the Protocols page can read back in."""
    p = _get_protocol(session, protocol_id, uid)
    body = json.dumps(transfer.export_protocol(p), indent=2, ensure_ascii=False)
    return Response(body, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{transfer.file_name(p)}"'})


@router.post("/protocols")
async def create_protocol(request: Request, session: Session = Depends(get_session),
                          today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    form = await _read_form(request)
    parsed, errors = _parse(session, form, uid)
    if errors:
        return _render_builder(request, session, state_from_form(form), errors=errors, today=today, status_code=422)
    save_protocol(session, Protocol(owner_id=uid), parsed)
    return RedirectResponse("/protocols", status_code=303)


@router.get("/protocols/{protocol_id}/edit")
def edit_protocol(protocol_id: int, request: Request, session: Session = Depends(get_session),
                  today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    p = _get_protocol(session, protocol_id, uid)
    dose_history = session.scalars(
        select(DoseLog).where(DoseLog.protocol_id == p.id).order_by(DoseLog.scheduled_date.desc())).all()
    # The catch-up list is meant to be "recent Missed items" (the spec's own wording), not one row
    # per missed day since the protocol started -- bound the occurrences window used to compute it
    # to the last CATCH_UP_WINDOW_DAYS, regardless of how far in the past start_date is. This only
    # affects `missed`; dose_history above is unrelated (queries DoseLog directly) and must keep
    # showing full history.
    catch_up_start = max(p.start_date, today - timedelta(days=CATCH_UP_WINDOW_DAYS))
    occs = occurrences([p], catch_up_start, today)
    logged = {(dl.protocol_item_id, dl.scheduled_date) for dl in dose_history if dl.protocol_item_id is not None}
    missed = missed_items(occs, logged, today)
    return _render_builder(request, session, state_from_protocol(p), protocol=p, today=today,
                           dose_history=dose_history, missed=missed,
                           syringe_units={log.id: syringe.units_drawn(session, log) for log in dose_history})


@router.post("/protocols/{protocol_id}")
async def update_protocol(protocol_id: int, request: Request, session: Session = Depends(get_session),
                          today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    p = _get_protocol(session, protocol_id, uid)
    form = await _read_form(request)
    parsed, errors = _parse(session, form, uid)
    if errors:
        return _render_builder(request, session, state_from_form(form), errors=errors, protocol=p, today=today,
                               status_code=422)
    save_protocol(session, p, parsed)
    return RedirectResponse("/protocols", status_code=303)


_SWITCH_BACK = {"/protocols", "/inventory#active-vials"}


@router.post("/protocols/{protocol_id}/items/{item_id}/switch")
def switch_item(protocol_id: int, item_id: int, inventory_item_id: int = Form(...), route: str = Form(...), dose: str = Form(""),
                dose_unit: str = Form(""), back: str = Form("/protocols", alias="next"), session: Session = Depends(get_session),
                today: date = Depends(get_today), uid: int = Depends(current_user_id)):
    """Point one protocol line at another form of the same medicine, keeping every dose already logged."""
    p = _get_protocol(session, protocol_id, uid)
    line = next((i for i in p.items if i.id == item_id), None)
    if line is None or protocol_status(p, today) is Status.ENDED:
        raise HTTPException(404, "Protocol line not found")
    inventory = list(session.scalars(select(InventoryItem).where(InventoryItem.owner_id == uid)))
    if inventory_item_id not in {o.item_id for o in switching.options(line, inventory)}:
        raise HTTPException(422, "That medicine has no other form to switch to.")
    try:
        new_route = Route(route)
    except ValueError:
        raise HTTPException(422, "Choose a route.")
    if not line.steps:                                                          # a titrated line keeps its steps' doses
        try:
            new_dose, new_unit = float(dose), DoseUnit(dose_unit)
        except ValueError:
            raise HTTPException(422, "Enter the dose and its unit.")
        if not new_dose > 0 or new_dose == float("inf"):
            raise HTTPException(422, "The dose must be more than zero.")
        line.dose, line.dose_unit = new_dose, new_unit
    old = session.get(InventoryItem, line.inventory_item_id) if line.inventory_item_id is not None else None
    new = next(i for i in inventory if i.id == inventory_item_id)
    line.inventory_item_id, line.route = new.id, new_route
    session.flush()
    if new.medium is not Medium.LYOPHILIZED:                                    # a pill or drops item in use shows on the Active Vials section
        new.is_active = True
    if old is not None and old.medium is not Medium.LYOPHILIZED and not session.scalar(
            select(ProtocolItem.id).join(Protocol).where(Protocol.owner_id == uid, ProtocolItem.inventory_item_id == old.id).limit(1)):
        old.is_active = False
    session.commit()
    return RedirectResponse(back if back in _SWITCH_BACK else "/protocols", status_code=303)


@router.get("/protocols/{protocol_id}/repeat")
def repeat_protocol(protocol_id: int, request: Request, session: Session = Depends(get_session),
                    today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    """Builder pre-filled from an existing protocol as a new, unsaved one."""
    p = _get_protocol(session, protocol_id, uid)
    return _render_builder(request, session, state_from_protocol(p, repeat=True, today=today),
                           repeat_of=p, today=today)


# ---------------------------------------------------------------- actions

def _back(protocol_id: int, next_page: str) -> RedirectResponse:
    target = f"/protocols/{protocol_id}/edit" if next_page == "edit" else "/protocols"
    return RedirectResponse(target, status_code=303)


@router.post("/protocols/{protocol_id}/pause")
def pause_protocol(protocol_id: int, next: str = Form(""), session: Session = Depends(get_session),
        uid: int = Depends(current_user_id)):
    _get_protocol(session, protocol_id, uid).paused = True
    session.commit()
    return _back(protocol_id, next)


@router.post("/protocols/{protocol_id}/resume")
def resume_protocol(protocol_id: int, next: str = Form(""), session: Session = Depends(get_session),
        uid: int = Depends(current_user_id)):
    _get_protocol(session, protocol_id, uid).paused = False
    session.commit()
    return _back(protocol_id, next)


@router.post("/protocols/{protocol_id}/end")
def end_protocol(protocol_id: int, next: str = Form(""), session: Session = Depends(get_session),
                 today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    _get_protocol(session, protocol_id, uid).ended_on = today
    session.commit()
    return _back(protocol_id, next)


@router.post("/protocols/{protocol_id}/delete")
def delete_protocol(protocol_id: int, session: Session = Depends(get_session),
        uid: int = Depends(current_user_id)):
    session.delete(_get_protocol(session, protocol_id, uid))
    session.commit()
    return RedirectResponse("/protocols", status_code=303)


# ---------------------------------------------------------------- JSON API

def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _step_json(s: TitrationStep) -> dict:
    return {"start_week": s.start_week, "end_week": s.end_week, "dose": s.dose}


def _protocol_json(p: Protocol, today: date) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "status": protocol_status(p, today).value,
        "goals": p.goal_slugs,
        "start_date": _iso(p.start_date),
        "end_date": _iso(p.end_date),
        "ended_on": _iso(p.ended_on),
        "paused": p.paused,
        "titration_enabled": p.titration_enabled,
        "notes": p.notes,
        "items": [
            {
                "id": it.id,
                "peptide_id": it.peptide_id,
                "peptide": it.peptide.name,
                "dose": it.dose,
                "dose_unit": it.dose_unit.value,
                "frequency": it.frequency.value,
                "every_n_days": it.every_n_days,
                "weekdays": it.weekdays,
                "time_of_day": it.time_of_day.value,
                "route": it.route.value,
                "inventory_item_id": it.inventory_item_id,
                "notes": it.notes,
                "steps": [_step_json(s) for s in it.steps] if p.titration_enabled else [],
            }
            for it in p.items
        ],
    }


@router.get("/api/protocols")
def api_list_protocols(session: Session = Depends(get_session), today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    protocols = session.scalars(_protocol_query(uid).order_by(Protocol.created_at.desc(), Protocol.id.desc())).all()
    return [_protocol_json(p, today) for p in protocols]


@router.get("/api/protocols/{protocol_id}")
def api_get_protocol(protocol_id: int, session: Session = Depends(get_session), today: date = Depends(get_today),
        uid: int = Depends(current_user_id)):
    return _protocol_json(_get_protocol(session, protocol_id, uid), today)


@router.get("/api/peptides")
def api_list_peptides(session: Session = Depends(get_session)):
    peptides = session.scalars(select(Peptide).order_by(Peptide.name)).all()
    return [
        {
            "id": pp.id, "name": pp.name, "aliases": pp.aliases, "card_number": pp.card_number,
            "dose_low": pp.dose_low, "dose_mid": pp.dose_mid, "dose_high": pp.dose_high,
            "dose_unit": pp.dose_unit.value if pp.dose_unit else None,
            "typical_frequency": pp.typical_frequency, "source": pp.source.value,
            "card_class": pp.card_class, "category": pp.category, "evidence_level": pp.evidence_level,
            "status": pp.status, "has_card": pp.card_details is not None,
        }
        for pp in peptides
    ]
