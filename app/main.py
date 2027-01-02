from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import os

from app import config
from starlette.formparsers import MultiPartException
try:
    from python_multipart.exceptions import FormParserError
except ImportError:                      # older releases ship the module as `multipart`
    from multipart.exceptions import FormParserError
from app.security_headers import SecurityMiddleware
from app.auth import gate
from app.db import SessionLocal
from app.food.foods import load_starter
from app.library.base_library import load_base_library
from app.library.price_lists.analysis import rematch_items
from app import reminders
from app.backup import scheduled as scheduled_backup
from app.health import history as health_history
from app.ingest import worker
from app.migrate import upgrade_db
from app.routers import (
    apple_health, auth, backup, body_photos, calculator, calendar, dashboard, dosing, fitness_test, food, ingest_admin, ingest_api, health_api, inventory, journal, labels, labs, learn, legal, price_correction, library, library_extras, links,
    measurements, order_tracking, price_alerts, progress, protocol_portfolio, protocol_shop, protocols, settings, sold, spending, vendors, workout_insights, workouts, year_plan,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    config.ensure_dirs()
    upgrade_db()
    with SessionLocal() as session:
        load_starter(session)      # the built-in starter foods: add what is missing, refresh what changed
        if config.BASE_LIBRARY:
            load_base_library(session)      # the shipped peptide cards: fill what is missing or empty, never what has data
        if rematch_items(session):          # price lines that matched no card are tried again with the current matching rules
            session.commit()
    task, reminder_task, backup_task, purge_task = worker.start(), reminders.start(), scheduled_backup.start(), health_history.start()
    yield
    await worker.stop(task)
    await reminders.stop(reminder_task)
    await scheduled_backup.stop(backup_task)
    await health_history.stop(purge_task)


_DOCS_ON = os.environ.get("AMIDE_API_DOCS", "").strip() == "1"          # the interactive API pages are off unless asked for
app = FastAPI(title="Amide", lifespan=lifespan,
              docs_url="/docs" if _DOCS_ON else None, redoc_url="/redoc" if _DOCS_ON else None, openapi_url="/openapi.json" if _DOCS_ON else None)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
gate.install(app)
app.add_middleware(SecurityMiddleware)       # added last = the outermost of our own middleware (the front door's answers get the headers and size caps); Starlette's error middleware is outside it, so SecurityMiddleware answers unhandled errors itself


@app.exception_handler(FormParserError)
@app.exception_handler(MultiPartException)
def _unreadable_form(request: Request, exc: Exception):
    """A garbage multipart or form body is the sender's mistake: 400, never a 500."""
    return PlainTextResponse("The form could not be read.", status_code=400)


app.include_router(progress.router)
app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(labels.router)              # before inventory too: "/inventory/orders/<id>/labels"
app.include_router(links.router)
app.include_router(sold.router)                # before inventory: "/inventory/sold" must not be read as an item id
app.include_router(spending.router)            # before inventory: "/inventory/spending" must not be read as an item id
app.include_router(order_tracking.router)      # before inventory: "/inventory/orders" must not be read as an item id
app.include_router(inventory.router)
app.include_router(library_extras.router)     # before library: "/library/stacks" must not be read as a peptide id
app.include_router(vendors.router)
app.include_router(protocol_shop.router)
app.include_router(protocol_portfolio.router)
app.include_router(year_plan.router)                # before protocols: "/protocols/year-plan" must not be read as a protocol id
app.include_router(protocols.router)
app.include_router(measurements.router)
app.include_router(body_photos.router)
app.include_router(food.router)
app.include_router(ingest_api.router)
app.include_router(health_api.router)
app.include_router(ingest_admin.router)
app.include_router(apple_health.router)
app.include_router(price_correction.router)
app.include_router(journal.router)
app.include_router(labs.router)
app.include_router(calendar.router)
app.include_router(dosing.router)
app.include_router(calculator.router)
app.include_router(backup.router)
app.include_router(legal.router)
app.include_router(learn.router)
app.include_router(price_alerts.router)
app.include_router(library.router)
app.include_router(workouts.router)
app.include_router(workout_insights.router)
app.include_router(settings.router)
app.include_router(fitness_test.router)


@app.get("/", include_in_schema=False)
def index():
    return RedirectResponse(auth.HOME)


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    """The service worker must be served from the root to control every page."""
    return FileResponse(Path(__file__).parent / "static" / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}
