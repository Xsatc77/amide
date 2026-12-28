import os
import shutil
import tempfile

import pytest

# Point the app at a throwaway data dir *before* app modules are imported.
_TMP = tempfile.mkdtemp(prefix="amide-test-")
os.environ["AMIDE_DATA_DIR"] = _TMP
os.environ["AMIDE_INGEST_WORKER"] = "0"
os.environ["AMIDE_REMINDERS"] = "0"
os.environ["AMIDE_LINK_DESCRIPTIONS"] = "0"      # tests never read real sites; they call the reader with a fake page
os.environ["AMIDE_BASE_LIBRARY"] = "0"        # the test database keeps its bare seed; tests call the loader directly
os.environ["AMIDE_REGISTRATION"] = "open"      # the suite registers many accounts; tests of the closed default override this (tests/test_security_auth_registration.py)
os.environ["AMIDE_PASSWORD_MIN_LENGTH"] = "4"      # the suite signs in with short throwaway passwords; the shipped default is tested in test_auth_rules

from fastapi.testclient import TestClient  # noqa: E402

from app import config  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    BodyMeasurement, BodyPhoto, HealthEvent, HealthMetricChoice, HealthRaw, HealthReading, DashboardDismissal, FitnessTestResult, IngestItem, IngestSource, IngestToken, IngestTopic, Food, FoodLog, LoginSession, InventoryItem, Peptide, PeptideSource, PriceAlertIgnore, PriceCorrection, PriceList, Protocol, User, Vendor, WorkoutLog, WorkoutPlan,
)
from sqlalchemy import select, update  # noqa: E402


# A run takes minutes and many test files fix "today" when they are collected. If the run crosses midnight the app would say a
# different day than those tests do, so the app's clock holds the date it had when the run began.
from datetime import date as _date  # noqa: E402
from app import clock as _clock  # noqa: E402

_RUN_DAY = _date.today()
_real_today = _clock.today


def _frozen_today():
    return _RUN_DAY if _clock._zone.get() is None else _real_today()


_clock.today = _frozen_today


TEST_USER = "Tester"
TEST_PASSWORD = "Test1!"


@pytest.fixture(scope="session")
def client():
    """A browser that accepted the legal notice and registered the first account (the admin)."""
    with TestClient(app) as c:  # runs startup: creates dirs + migrates
        assert c.post("/notice", data={"understand": "1"}).status_code == 200
        r = c.post("/register", data={"username": TEST_USER, "password": TEST_PASSWORD, "confirm": TEST_PASSWORD})
        assert r.status_code == 200 and r.url.path == "/today", r.text
        yield c
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture
def me(client):
    """The signed-in test user's id."""
    with SessionLocal() as s:
        return s.scalar(select(User.id).where(User.username_key == TEST_USER.lower()))


@pytest.fixture(autouse=True)
def clean(client):
    from app.ingest import tokens
    from app.auth import sessions as _sessions, throttle as _throttle
    _throttle.reset_all()                 # the per-address sign-in throttles must not leak from one test into the next
    _sessions._last_purge = None
    tokens.limiter._hits.clear()          # the per-token request counter must not leak from one test into the next
    yield
    with SessionLocal() as s:
        s.query(User).update({User.timezone: None})      # a test that picks a time zone must not move every later test's "today"
        s.query(PriceAlertIgnore).delete()
        s.query(PriceCorrection).delete()
        s.query(PriceList).delete()
        s.query(Vendor).delete()
        s.query(Protocol).delete()
        s.query(Peptide).filter(Peptide.source.in_((PeptideSource.CUSTOM, PeptideSource.SHEET))).delete()
        s.query(InventoryItem).delete()
        s.query(WorkoutLog).delete()
        s.query(BodyMeasurement).delete()
        s.query(BodyPhoto).delete()
        s.query(IngestItem).delete()
        s.query(IngestTopic).delete()
        s.query(IngestSource).delete()
        s.query(IngestToken).delete()
        s.query(HealthRaw).delete()
        s.query(HealthReading).delete()
        s.query(HealthEvent).delete()
        s.query(HealthMetricChoice).delete()
        s.query(DashboardDismissal).delete()
        s.query(FoodLog).delete()
        s.query(Food).delete()
        s.query(WorkoutPlan).delete()
        s.query(FitnessTestResult).delete()
        s.execute(update(User).where(User.username_key == TEST_USER.lower()).values(
            totp_enabled=False, totp_secret=None, totp_last_step=None, photo_2fa_required=False,
            failed_attempts=0, locked_until=None))
        s.execute(update(LoginSession).values(photo_unlocked_until=None))
        s.commit()
    for f in config.COA_DIR.glob("*"):
        f.unlink()
    for f in config.WALLET_QR_DIR.glob("*"):
        f.unlink()
    for f in config.BODY_PHOTO_DIR.glob("*"):
        f.unlink()
    for f in config.JOURNAL_PHOTO_DIR.glob("*"):
        f.unlink()
    for f in config.INGEST_DIR.glob("*"):
        f.unlink()
    for f in config.HEALTH_RAW_DIR.glob("*"):      # raw Apple Health copies (and stray test files) must not pile up between tests
        if f.is_file():
            f.unlink()


@pytest.fixture
def db():
    with SessionLocal() as s:
        yield s


class _AllSettings:
    """What every section of Settings says, joined: for tests that look for one card without caring which section holds it."""

    def __init__(self, texts, status_code):
        self.text, self.status_code = "\n".join(texts), status_code


def all_settings(browser):
    from app.routers.settings import SECTIONS
    pages = [browser.get(f"/settings?section={key}") for key, _, _ in SECTIONS]
    return _AllSettings([p.text for p in pages if p.status_code == 200], pages[0].status_code)
