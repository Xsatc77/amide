"""The year chart of a Protocol Portfolio: for each peptide of a protocol, the months of the next twelve it is taken in.

The window is twelve whole months from the month the protocol's current run starts. A short course that comes round again shows every run that
begins inside it, each peptide only in the runs it joins; any other protocol shows its peptides from their own first dose to their last (or to the
protocol's end, or off the right edge when nothing ends them)."""

from datetime import date, timedelta
from operator import itemgetter

from app.calendar.schedule import is_due, item_edges
from app.models import WEEKDAY_NAMES, Frequency
from app.protocols import hold
from app.protocols.repeat import add_months, is_repeating, item_offset, item_shift, run_dates

PALETTE = ("#2563eb", "#ea580c", "#16a34a", "#ca8a04", "#db2777", "#0f766e", "#7c3aed", "#dc2626", "#0891b2", "#65a30d")
NO_CATEGORY = "Other"


def month_start(day: date) -> date:
    return day.replace(day=1)


def x_fraction(months: list[date], day: date) -> float:
    """How far along the twelve-month grid `day` falls, 0 to 1 (each month is a twelfth, however long it is)."""
    first = months[0]
    index = max(0, min(12, (day.year - first.year) * 12 + day.month - first.month))
    if index >= 12:
        return 1.0
    length = (add_months(months[index], 1) - months[index]).days
    return (index + (day.day - 1) / length) / 12


def format_amount(unit: str, value: float) -> str:
    """"3 mg", "500 mcg" (a mass under 1 mg is shown in mcg), "40 IU"."""
    if unit == "mg" and value < 1:
        return f"{round(value * 1000):g} mcg"
    return f"{round(value, 2):g} {unit}"


def _span_amount(p, item, start: date, shift: int, begin: date, end: date | None, first: date, stop: date) -> dict[str, float]:
    """What is taken across one block, inside the window: {unit: amount} (micrograms counted as milligrams). Empty when the dose is not set."""
    last = stop - timedelta(days=1)
    day, end = max(begin, first), min(end, last) if end else last
    total = 0.0
    unit = item.dose_unit.value
    while day <= end:
        if is_due(item, start, day, shift):
            dose = hold.dose_on(p, item, day)[0]
            if dose is None:
                return {}
            total += dose
        day += timedelta(days=1)
    if unit == "mcg":
        unit, total = "mg", total / 1000
    return {unit: total}


def _spans_repeating(p, item, first: date, stop: date) -> list[tuple[date, date | None, date, int]]:
    """(first day, last day, start of its run, days its own days are moved on in that run) for each block of an item in the window."""
    spans = []
    for run in range(max(1, p.run_number - 1), p.run_number + 60):  # the run before the current one can still be running at the window's start
        run_start, run_end = run_dates(p.anchor_start, p.repeat_months, p.short_days, run)
        if run_start >= stop:
            break
        offset = item_offset(p.repeat_months, item.repeat_months, run, getattr(item, "first_run", 1) or 1)
        if offset is None:
            continue
        begin = run_start + timedelta(days=(item.start_day or 1) - 1 + offset)
        end = begin + timedelta(days=item.run_days - 1) if item.run_days else run_end
        if end >= first and begin < stop:
            spans.append((begin, end, run_start, offset))
    return spans


def _weekdays(item) -> str | None:
    """"Mon-Fri" for a weekday schedule that is one run of days, else the names joined; None when the item is not on weekdays."""
    if item.frequency is not Frequency.WEEKDAYS or not item.weekdays:
        return None
    letters = item.weekdays
    if letters == "MTWRF":
        return "Mon-Fri"
    return "/".join(WEEKDAY_NAMES[d] for d in letters)


def _tag(p, item, spans) -> str:
    """The days of the run an item is taken on: D1-10 (the day numbers count from the start of the run or protocol)."""
    if p.short_days or item.run_days:
        first = item.start_day or 1
        last = first + item.run_days - 1 if item.run_days else (p.short_days or first)
    elif spans:
        begin, end = spans[0]
        first = (begin - p.start_date).days + 1
        last = (end - p.start_date).days + 1 if end else None
    else:
        return ""
    tag = f"D{first}-{last}" if last else f"D{first}-"
    days = _weekdays(item)
    return f"{tag} ({days})" if days else tag


def _sub(item, spans) -> str:
    """The small line under a peptide's name: dose and rhythm, how many times it comes round, and for how long."""
    dose = f"{item.dose:g} {item.dose_unit.value}" if item.dose is not None else "Dose not set"
    days = _weekdays(item)
    rhythm = f"{dose}/day" if item.frequency is Frequency.DAILY else (f"{dose} {days}" if days else f"{dose} {item.frequency.label.lower()}")
    parts = [rhythm, f"{len(spans)}x"] if spans else [rhythm]
    length = item.run_days or (spans and spans[0][1] and (spans[0][1] - spans[0][0]).days + 1)
    if length:
        parts.append(f"{length} days")
    return ", ".join(parts)


def _rows(p, first: date, stop: date) -> list[dict]:
    edges = item_edges(p)
    rows, seen = [], {}
    for it in p.items:
        if is_repeating(p):
            detail = _spans_repeating(p, it, first, stop)
        else:
            begin, end = edges.get(it.id, (p.start_date, p.end_date))
            begin = begin or p.start_date
            end = end if end is not None else p.end_date
            shift = item_shift(p, it)
            detail = [(begin, end, p.start_date, shift)] if begin and shift is not None and (end is None or end >= first) and begin < stop else []
        blocks = []
        sums: dict[str, float] = {}
        for begin, end, start, shift in detail:
            amount = _span_amount(p, it, start, shift, begin, end, first, stop)
            for unit, value in amount.items():
                sums[unit] = sums.get(unit, 0.0) + value
            blocks.append({"begin": begin, "end": end, "tag": _tag(p, it, [(begin, end)]),
                           "amount": " + ".join(format_amount(u, v) for u, v in amount.items())})
        spans = [(b["begin"], b["end"]) for b in blocks]
        name = it.peptide.name
        if name in seen:                                              # one peptide on two lines of the protocol: one row, all its blocks
            row = seen[name]
            row["spans"] += spans
            row["blocks"] += blocks
            for unit, value in sums.items():
                row["sums"][unit] = row["sums"].get(unit, 0.0) + value
            continue
        category = getattr(it.peptide, "category", None) or NO_CATEGORY
        seen[name] = {"name": name, "spans": spans, "blocks": blocks, "sums": sums, "category": category,
                      "tag": _tag(p, it, spans), "sub": _sub(it, spans)}
        rows.append(seen[name])
    return rows


def _finish(first: date, rows: list[dict]) -> dict:
    """Adds each row's yearly total and colour (one per category) and the legend."""
    categories: list[str] = []
    for row in rows:
        if row["category"] not in categories:
            categories.append(row["category"])
        row["color"] = categories.index(row["category"]) % len(PALETTE)
        row["total"] = " + ".join(format_amount(u, v) for u, v in row["sums"].items())
    return {"months": [add_months(first, i) for i in range(12)], "rows": rows,
            "legend": [{"label": c, "color": i % len(PALETTE)} for i, c in enumerate(categories)]}


def year_chart(p, today: date) -> dict | None:
    """{"months": [first day of each of 12 months], "rows": [...], "legend": [...]}, or None when the protocol has no items. A row has "name",
    "spans", "blocks" (each with its days and amount), "tag", "sub", "total" (a year's worth), "category" and "color" (an index into PALETTE)."""
    if not p.items:
        return None
    first = month_start(p.start_date or today)
    rows = _rows(p, first, add_months(first, 12))
    return _finish(first, rows)


def protocol_charts(protocols, today: date) -> list[tuple[object, dict]]:
    """[(protocol, chart)] for each protocol given that has something to show, every chart over the same twelve months from this month. Each
    protocol keeps its own peptides: nothing is carried from one protocol into another, and a peptide's cycles all sit on its one row."""
    first = month_start(today)
    stop = add_months(first, 12)
    out = []
    for p in protocols:
        rows = [r for r in (_rows(p, first, stop) if p.items else []) if r["blocks"]]
        for r in rows:
            r["blocks"].sort(key=itemgetter("begin"))
        if rows:
            out.append((p, _finish(first, rows)))
    return out
