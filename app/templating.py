from datetime import date
from pathlib import Path

from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from app.titles import title_case
from app.goals import GOALS_BY_SLUG
from app.library.tag_goals import goal_colors_for_tag

def _units_context(request):
    """`u` in every template: the signed-in person's display units (US unless they chose metric in Settings)."""
    from app import units
    return {"u": units.for_user(getattr(request.state, "user", None))}


templates = Jinja2Templates(directory=Path(__file__).parent / "templates", context_processors=[_units_context])
STATIC_DIR = Path(__file__).parent / "static"


def static_url(path: str) -> str:
    """URL of a static file with its modification time attached, so browsers fetch a changed file
    right away instead of reusing an old cached copy."""
    try:
        version = int((STATIC_DIR / path).stat().st_mtime)
    except OSError:
        return f"/static/{path}"
    return f"/static/{path}?v={version}"


templates.env.globals["static_url"] = static_url
templates.env.globals["demo_url"] = __import__("app.workouts.video", fromlist=["demo_url"]).demo_url
templates.env.globals["quick_activities"] = __import__("app.workouts.quick", fromlist=["ACTIVITIES"]).ACTIVITIES
templates.env.globals["clock_today"] = __import__("app.clock", fromlist=["today"]).today
templates.env.globals["app_version"] = __import__("app.version", fromlist=["label"]).label



@pass_context
def peptide_cautions(ctx, name, aliases=None):
    """Cautions between this peptide and the signed-in person's medicine list (Settings), for the red-and-black tape.
    The list is read once per request."""
    request = ctx.get("request")
    user = getattr(getattr(request, "state", None), "user", None)
    if user is None:
        return []
    meds = getattr(request.state, "medicine_names", None)
    if meds is None:
        from sqlalchemy import select

        from app.db import SessionLocal
        from app.models import UserMedicine
        with SessionLocal() as s:
            meds = list(s.scalars(select(UserMedicine.name).where(UserMedicine.owner_id == user.id)))
        request.state.medicine_names = meds
    if not meds:
        return []
    from app.library.interactions import cautions_for
    return cautions_for(name or "", aliases, meds)


templates.env.globals["peptide_cautions"] = peptide_cautions


@pass_context
def nav_view(ctx):
    """Where this page sits in the five-group menu: the current group, tab and the group's tabs (see app/nav.py).
    Pages that offer a conditional tab (Apple Health) say so with request.state.nav_flags."""
    from app.nav import build
    request = ctx["request"]
    flags = frozenset(getattr(request.state, "nav_flags", None) or ())
    tab = getattr(request.state, "nav_tab", None) or request.query_params.get("tab")      # a page that re-renders after a POST names its own tab
    return build(request.url.path, tab, flags)


templates.env.globals["nav_view"] = nav_view


@pass_context
def health_choices(ctx):
    """The Apple Health choices popup's data for the signed-in person (None when no Apple data has arrived), read once per request."""
    request = ctx.get("request")
    user = getattr(getattr(request, "state", None), "user", None)
    if user is None:
        return None
    if not hasattr(request.state, "health_choices"):
        from app.db import SessionLocal
        from app.health import choices
        with SessionLocal() as s:
            # Cheap first: one small existence query on the pending choices for everyone (the parser notes each new metric there); the full
            # list is built only on Settings (the manual list) or when something needs deciding.
            context = None
            full = request.url.path == "/settings"
            if (full and choices.has_data(s, user.id)) or (not full and choices.needs_popup(s, user.id)):
                context = choices.dialog_context(s, user.id, full=full)
            request.state.health_choices = context
    return request.state.health_choices


templates.env.globals["health_choices"] = health_choices


def money(value: float | None) -> str:
    return "" if value is None else f"${value:,.2f}"


def gain(value: float | None) -> str:
    """A gain or loss with its sign: +$22.00, -$14.00; a dash when it cannot be worked out."""
    if value is None:
        return "—"
    value = round(value, 2)
    return f"+${value:,.2f}" if value > 0 else f"-${-value:,.2f}" if value < 0 else "$0.00"


def mg(value: float | None) -> str:
    return "" if value is None else f"{value:g} mg"


def shortdate(value: date | None) -> str:
    return "" if value is None else f"{value:%m/%d/%Y}"   # standard US format, everywhere


def num(value) -> str:
    """A chart number to at most two decimal places, with no trailing zeros (3.10 -> 3.1, 4.0 -> 4)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "" if value is None else str(value)
    return f"{round(value, 2):.2f}".rstrip("0").rstrip(".")


templates.env.filters["num"] = num
templates.env.filters["money"] = money
templates.env.filters["gain"] = gain
templates.env.filters["titled"] = title_case
templates.env.filters["mg"] = mg
templates.env.filters["shortdate"] = shortdate
templates.env.filters["dose_num"] = lambda v: f"{v:g}"
templates.env.filters["areas_text"] = __import__("app.journal.body_areas", fromlist=["describe"]).describe
templates.env.filters["goal_label"] = lambda slug: GOALS_BY_SLUG[slug].label if slug in GOALS_BY_SLUG else slug


def tag_style(tag: str) -> str:
    """Inline CSS for a tag chip: solid goal color for a single-goal tag, a
    135-degree hard-stop gradient across equal bands for a multi-goal tag,
    or "" for a tag with no goal mapping (the template falls back to the
    existing .tag-plain neutral styling for that case)."""
    slugs = goal_colors_for_tag(tag)
    if not slugs:
        return ""
    if len(slugs) == 1:
        return f"background: var(--goal-{slugs[0]}); color: var(--goal-text);"
    band = 100 / len(slugs)
    stops = []
    for i, slug in enumerate(slugs):
        start = i * band
        end = (i + 1) * band
        stops.append(f"var(--goal-{slug}) {start:.4g}% {end:.4g}%")
    return f"background: linear-gradient(135deg, {', '.join(stops)}); color: var(--goal-text);"


templates.env.filters["tag_style"] = tag_style


def safe_href(value) -> str:
    """A stored web address as a link target: only http(s), mailto and tel survive. Anything else (javascript:, data:, a pasted
    scheme-less string) becomes an empty link, so a bad value that arrived by a restored backup or a hand-edited database cannot
    run script when clicked."""
    text = str(value or "").strip()
    return text if text.lower().startswith(("http://", "https://", "mailto:", "tel:")) and not any(ord(c) < 32 for c in text) else ""


templates.env.filters["safe_href"] = safe_href
