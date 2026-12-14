"""Titration holds: stay at one step's dose until Continue Titration, then carry on from there. The protocol's end date never moves.

A protocol's titration runs on its own clock (days into the schedule). While a hold is open the clock stands still at the hold's `resume_day` and the
dose is the one chosen; after Continue the clock runs again from that day, so every later step comes that much later. Holding at the step you are on
resumes where it paused; holding at a different step resumes from the start of that step. Cycle-offs and dose frequency stay on the calendar.
"""

from datetime import date

from app.models import TitrationHold
from app.protocols.status import current_step


def _week(days: int) -> int | None:
    return None if days < 0 else days // 7 + 1


def _clock(protocol, item, day: date) -> tuple[int, object | None]:
    """(days into the titration schedule on `day`, the hold in force that day or None)."""
    started = [h for h in getattr(item, "holds", ()) if h.start_date <= day]
    if not started:
        return (day - protocol.start_date).days, None
    latest = max(started, key=lambda h: (h.start_date, h.end_date is None))
    if latest.end_date is None or day < latest.end_date:
        return latest.resume_day, latest
    return latest.resume_day + (day - latest.end_date).days, None


def dose_on(protocol, item, day: date) -> tuple[float | None, int | None]:
    """(dose, titration step number or None) of one protocol line on `day`: the one place titration and holds are worked out."""
    if not (protocol.titration_enabled and item.steps):
        return item.dose, None
    days, held = _clock(protocol, item, day)
    step = current_step(item.steps, _week(days))
    if held is not None:
        if step is None or step.dose != held.dose:
            step = next((s for s in item.steps if s.dose == held.dose), None)      # the steps were edited since the hold began
        return held.dose, (item.steps.index(step) + 1) if step is not None else None
    if step is None:
        return item.dose, None
    return step.dose, item.steps.index(step) + 1


def open_hold(item):
    return next((h for h in item.holds if h.end_date is None), None)


def place(protocol, item, step_number: int, today: date) -> None:
    """Hold at the dose of step `step_number` (1 is the first) from today."""
    step = item.steps[step_number - 1]
    days, _ = _clock(protocol, item, today)
    on_it = current_step(item.steps, _week(days)) is step
    item.holds.append(TitrationHold(start_date=today, end_date=None, dose=step.dose, resume_day=days if on_it else (step.start_week - 1) * 7))


def resume(item, today: date) -> None:
    """Continue Titration. A hold placed today is simply taken back."""
    held = open_hold(item)
    if held is None:
        return
    if held.start_date == today:
        item.holds.remove(held)
    else:
        held.end_date = today


def weeks_label(step) -> str:
    if step.end_week is None:
        return f"Week {step.start_week} Onward"
    return f"Week {step.start_week}" if step.end_week == step.start_week else f"Weeks {step.start_week}–{step.end_week}"


def options(protocol, item, today: date) -> list[dict]:
    """The step doses offered by the Hold button."""
    current = dose_on(protocol, item, today)[1]
    return [{"number": n, "dose": f"{s.dose:g} {item.dose_unit.value}", "weeks": weeks_label(s), "current": n == current}
            for n, s in enumerate(item.steps, start=1)]


def missed_last_step(protocol, item) -> str | None:
    """The last step's dose when a hold means it is no longer reached by the protocol's end date."""
    if not (protocol.titration_enabled and item.steps and getattr(item, "holds", None) and protocol.end_date):
        return None
    last = item.steps[-1]
    days, held = _clock(protocol, item, protocol.end_date)
    reached = (held is not None and held.dose == last.dose) or (_week(days) or 0) >= last.start_week
    planned = (_week((protocol.end_date - protocol.start_date).days) or 0) >= last.start_week
    return f"{last.dose:g} {item.dose_unit.value}" if planned and not reached else None


def snapshot(items) -> list[tuple]:
    """What must survive an edit of the protocol, which rebuilds its lines: each held line's medicine, time of day, unit and holds."""
    return [(it.peptide_id, it.time_of_day, it.dose_unit, [(h.start_date, h.end_date, h.dose, h.resume_day) for h in it.holds]) for it in items if it.holds]


def carry_over(saved: list[tuple], items, today: date) -> None:
    """Give each saved set of holds to the rebuilt line of the same medicine (the same time of day first). An open hold whose unit or dose the edit
    removed ends today, so the schedule carries on from where it paused instead of jumping ahead or showing a dose that is no longer meant."""
    free = list(items)
    for exact in (True, False):
        for entry in list(saved):
            peptide_id, time_of_day, unit, holds = entry
            line = next((i for i in free if i.peptide_id == peptide_id and (not exact or i.time_of_day == time_of_day)), None)
            if line is None:
                continue
            free.remove(line)
            saved.remove(entry)
            kept = []
            for start, end, dose, resume_day in holds:
                if end is None and (unit != line.dose_unit or dose not in [s.dose for s in line.steps]):
                    if start == today:
                        continue
                    end = today
                kept.append(TitrationHold(start_date=start, end_date=end, dose=dose, resume_day=resume_day))
            line.holds = kept
