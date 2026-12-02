"""Where on the body a journal side effect is felt: stored per entry, per side effect name, per area key."""

import sqlite3
from datetime import date
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.backup.sections import SECTIONS
from app.db import SessionLocal
from app.models import JournalEffectArea, JournalEntry

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def entry_id(client, me):
    with SessionLocal() as s:
        s.query(JournalEntry).filter(JournalEntry.owner_id == me).delete()
        e = JournalEntry(owner_id=me, entry_date=date(2026, 3, 9), mood=3)
        s.add(e)
        s.commit()
        yield e.id
        s.query(JournalEntry).filter(JournalEntry.owner_id == me).delete()
        s.commit()


def test_marks_are_stored_and_removed_with_the_entry(entry_id):
    with SessionLocal() as s:
        e = s.get(JournalEntry, entry_id)
        e.effect_areas = [JournalEffectArea(effect="Headache", area="head"), JournalEffectArea(effect="Headache", area="neck")]
        s.commit()
        assert len(s.scalars(select(JournalEffectArea).where(JournalEffectArea.entry_id == entry_id)).all()) == 2
        s.delete(s.get(JournalEntry, entry_id))
        s.commit()
        assert s.scalars(select(JournalEffectArea).where(JournalEffectArea.entry_id == entry_id)).all() == []


def test_a_repeat_mark_is_refused(entry_id):
    with SessionLocal() as s:
        s.add_all([JournalEffectArea(entry_id=entry_id, effect="Headache", area="head"), JournalEffectArea(entry_id=entry_id, effect="Headache", area="head")])
        with pytest.raises(IntegrityError):
            s.commit()


def test_the_journal_backup_section_includes_the_table():
    assert "journal_effect_areas" in {t.name for t in SECTIONS["journal"].tables}


def test_migration_0110_upgrades_and_downgrades(tmp_path):
    db = tmp_path / "areas.db"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db.as_posix()}")
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "0110")
    with sqlite3.connect(db) as c:
        cols = {r[1] for r in c.execute("pragma table_info(journal_effect_areas)")}
    assert cols == {"id", "entry_id", "effect", "area"}
    command.downgrade(cfg, "0109")
    with sqlite3.connect(db) as c:
        assert c.execute("select count(*) from sqlite_master where name='journal_effect_areas'").fetchone()[0] == 0
