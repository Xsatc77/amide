"""The journal entry form's body map: a button per side effect, the popups, and the saved marks pre-filled."""

import html
import re
from datetime import date

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.journal.body_areas import AREAS, area_keys
from app.models import JournalCustomEffect, JournalEntry, JournalSideEffect, BiologicalSex, User

TODAY = date.today()


@pytest.fixture(autouse=True)
def _clean(client, me):
    def wipe():
        with SessionLocal() as s:
            s.query(JournalEntry).filter(JournalEntry.owner_id == me).delete()
            s.query(JournalCustomEffect).filter(JournalCustomEffect.owner_id == me).delete()
            s.commit()
    wipe()
    yield
    wipe()


def page(client, **params):
    return html.unescape(client.get("/measurements", params={"tab": "journal", **params}).text)


def dialog(text, dialog_id):
    return text.split(f'id="{dialog_id}"')[1].split("</dialog>")[0]


def test_the_journal_form_offers_mark_on_body_for_every_effect(client, db, me):
    client.post("/journal/entries", data={"new_custom_effect": "Metallic taste"})
    text = page(client)
    for name in [se.value for se in JournalSideEffect] + ["Metallic taste"]:
        assert re.search(rf'data-action="mark-effect-body"[^>]*data-effect="{re.escape(name)}"', text), name


def test_the_map_has_every_area_once_in_the_editor(client, db, me):
    editor = dialog(page(client), "effect-body-dialog")
    for key in area_keys():
        assert editor.count(f'data-area="{key}"') == 1, key
    assert 'data-view="front"' in editor and 'data-view="back"' in editor and len(AREAS) > 30


def test_the_read_only_map_has_the_areas_but_no_buttons(client, db, me):
    view = dialog(page(client), "effect-view-dialog")
    assert 'role="button"' not in view
    for key in area_keys():
        assert view.count(f'data-area="{key}"') == 1, key


def test_editing_an_entry_prefills_the_marks(client, db, me):
    client.post("/journal/entries", data={"side_effects": "Headache", "areas": ["head@Headache", "neck@Headache"]})
    text = page(client, edit=TODAY.isoformat())
    assert '<input type="hidden" name="areas" value="head@Headache">' in text
    assert '<input type="hidden" name="areas" value="neck@Headache">' in text


def test_the_map_uses_the_viewers_outline(client, db, me):
    from app.routers.measurements import _FEMALE_PATH, _MALE_PATH
    with SessionLocal() as s:
        s.get(User, me).sex = BiologicalSex.FEMALE
        s.commit()
    try:
        text = page(client)
        assert _FEMALE_PATH in dialog(text, "effect-body-dialog") and _MALE_PATH not in dialog(text, "effect-body-dialog")
    finally:
        with SessionLocal() as s:
            s.get(User, me).sex = None
            s.commit()


def test_the_map_draws_both_side_profiles_the_right_one_mirrored(client, db, me):
    editor = dialog(page(client), "effect-body-dialog")
    assert 'data-view="left_side"' in editor and 'data-view="right_side"' in editor
    left, right = editor.split('data-view="left_side"')[1].split('data-view="right_side"')
    assert "scale(-1 1)" not in left and "scale(-1 1)" in right.split("</svg>")[0]


def test_a_rib_mark_is_saved_and_named(client, db, me):
    client.post("/journal/entries", data={"side_effects": "Headache", "areas": ["side_lower_ribs_r@Headache"]})
    assert "Right Lower Ribs" in page(client)


def test_the_display_maps_are_small_four_across_and_two_by_two_on_phones_and_the_editor_is_not(client):
    css = client.get("/static/css/app.css").text
    display = ".body-map:not(.body-map-edit)"
    assert f"{display} {{ grid-template-columns: repeat(4, minmax(0, 160px)); justify-content: center; gap: 12px; }}" in css
    phone = css.split(f"@media (max-width: 600px) {{\n  {display} {{")[1].split("\n}")[0]
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in phone


def test_the_popup_that_shows_marks_is_wide_enough_for_four_across(client):
    text = page(client)
    assert re.search(r'<dialog id="effect-view-dialog" class="dialog dialog-wide"', text)
    assert re.search(r'<dialog id="effect-body-dialog" class="dialog"', text)             # the editor is as it was


def test_the_journal_tables_score_columns_are_tight_so_the_table_fits_without_scrolling(client):
    css = client.get("/static/css/app.css").text
    assert "@media (min-width: 721px) {\n  .journal-table th, .journal-table td { padding-left: 8px; padding-right: 8px; }" in css
    assert ".journal-table th.col-rate, .journal-table td.col-rate { padding-left: 3px; padding-right: 3px; }" in css
    assert ".journal-table th.col-rate { font-size: 0.68rem; letter-spacing: 0; }" in css
