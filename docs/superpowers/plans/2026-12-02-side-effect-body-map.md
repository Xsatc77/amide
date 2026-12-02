# Side Effect Body Map Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a person mark, on a front and back body outline, where each ticked journal side effect is felt, and see those marks per entry and over time.

**Architecture:** A fixed list of named body areas (one module) drawn as SVG shapes clipped to the existing traced body outline. Marks are stored as rows (entry, side effect name, area key). A popup in the journal entry form edits them; the entries list and a new over-time section read them.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic (SQLite, `batch_alter_table`), Jinja, vanilla JS, pytest (`.venv/Scripts/python.exe -m pytest`).

**Spec:** `docs/superpowers/specs/2026-12-02-side-effect-body-map-design.md`

## Global Constraints

- No personal data or vendor data in any tracked file, test or commit message; tests use made-up entries.
- Works on a phone: popup fits a narrow screen, areas large enough to tap.
- Existing entries, backups and Share files keep working unchanged; marking is optional.
- Free-text Other has no areas. Over-time picture shows only the viewer's own entries.
- Headings in docs are Title Case. Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. Commit means commit and push (plain push).
- Next migration is `0110` (head is `0109`).

## Review Focus

1. Unticking a side effect on re-save drops its areas (no orphan marks). Test in Task 3.
2. A custom side effect removed from the person's list keeps its marks on past days and still counts over time. Test in Task 3 and Task 6.
3. A tampered area key is refused with 422 and nothing is saved. Test in Task 3.
4. Another user's marks are never counted in, or shown on, the viewer's over-time picture. Test in Task 6.
5. Deleting an entry deletes its marks; a shared viewer sees the marks. Tests in Task 2 and Task 4.

---

### Task 1: The Area List

**Files:**
- Create: `app/journal/body_areas.py` (create `app/journal/__init__.py` only if the package does not exist)
- Test: `tests/test_journal_body_areas.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Area: key: str; label: str; view: str; shape: tuple` where `view` is `"front"`, `"back"` or `"whole"`, and `shape` is `("rect", x, y, w, h)`, `("ellipse", cx, cy, rx, ry)` or `("poly", "x,y x,y ...")` in the 320 x 440 outline space (`("none",)` for whole body).
  - `AREAS: tuple[Area, ...]`, `WHOLE_BODY = "whole_body"`, `def area_keys() -> set[str]`, `def area_label(key: str) -> str`, `def describe(keys: Iterable[str]) -> str` (labels joined with `, ` in `AREAS` order, unknown keys skipped).

- [ ] **Step 1: Write the failing tests** in `tests/test_journal_body_areas.py`: `test_keys_are_unique_and_lowercase_slugs` (every key matches `^[a-z_]+$`, no duplicates); `test_front_and_back_lists_match_the_spec` (the labels for `view == "front"` are exactly: Head, Face, Neck, Chest, Left/Right Shoulder, Left/Right Upper Arm, Left/Right Elbow, Left/Right Forearm, Left/Right Hand, Upper Abdomen, Lower Abdomen, Left/Right Hip, Left/Right Thigh, Left/Right Knee, Left/Right Shin, Left/Right Foot; back: Back of Head, Back of Neck, Upper Back, Lower Back, Left/Right Back of Arm, Left/Right Glute, Left/Right Back of Thigh, Left/Right Calf; plus one `whole` area labelled Whole Body); `test_every_shape_lies_inside_the_outline_box` (rect/ellipse/poly points all within 0..320 x 0..440); `test_describe_orders_by_list_and_skips_unknown` (`describe(["lower_back", "nope", "head"]) == "Head, Lower Back"`).
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_journal_body_areas.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the module. Shapes are placed from the male landmarks in `app/routers/measurements.py` (`_SILHOUETTE_LANDMARKS`, outline x about 87..233 at the arms, centre x 160); "Left" is the person's own left, so on the front view it is the viewer's right (larger x) and on the back view the viewer's left (smaller x). Use rects/ellipses for the trunk and head, polygons for arms and legs. Exact numbers are fixed in Task 5's visual check; here they only need to pass the box test.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit and push** with the design doc and this plan: `git add docs/superpowers app/journal tests/test_journal_body_areas.py`, message `journal: a fixed list of named body areas for marking side effects`.

### Task 2: Storage and Backup

**Files:**
- Modify: `app/models.py` (new model after `JournalEntrySideEffect`; relationship on `JournalEntry`), `app/backup/sections.py:106-113`
- Create: `migrations/versions/0110_journal_effect_areas.py`
- Test: `tests/test_journal_effect_areas_model.py`; extend `tests/test_migrations.py` only if a head-revision constant lives there (check; otherwise leave)

**Interfaces:**
- Produces: `class JournalEffectArea(Base)`, table `journal_effect_areas`: `id`, `entry_id` (FK `journal_entries.id`, `ondelete="CASCADE"`, indexed), `effect: str(40)`, `area: str(40)`, `UniqueConstraint("entry_id", "effect", "area", name="uq_journal_effect_area")`. `JournalEntry.effect_areas: list[JournalEffectArea]` (`cascade="all, delete-orphan"`, `back_populates`).

- [ ] **Step 1: Write failing tests**: `test_marks_are_stored_and_removed_with_the_entry` (create entry with two marks for one effect, delete the entry through the session, assert zero `JournalEffectArea` rows); `test_a_repeat_mark_is_refused` (duplicate triple raises `IntegrityError`); `test_the_journal_backup_section_includes_the_table` (find the section with key `"journal"` in `app.backup.sections` and assert `"journal_effect_areas"` is among its tables' names); `test_migration_0110_upgrades_and_downgrades` in the style of the existing migration tests in `tests/test_migrations.py` (table exists at head, gone after downgrade to `0109`).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** the model, the migration (docstring in the 0109 style: upgrade, downgrade; `op.create_table` / `op.drop_table`, index on `entry_id`), and `Tbl("journal_effect_areas", f"entry_id IN ({_ENTRIES})")` in the Journal section after the custom-effects tables. Update the Journal section help text to mention where each side effect is felt.
- [ ] **Step 4: Run** the new tests plus `tests/test_backup*.py tests/test_migrations.py -q`. Expected: PASS.
- [ ] **Step 5: Commit and push**: `journal: store where each side effect is felt`.

### Task 3: Saving the Marks

**Files:**
- Modify: `app/routers/journal.py` (`save_journal_entry`, `_journal_query`, `_shared_journal_query` loaders at lines 68 and 75)
- Test: `tests/test_journal_effect_areas.py`

**Interfaces:**
- Consumes: `JournalEffectArea`, `area_keys()` from Tasks 1-2.
- Produces: form field `areas`, repeated, each value `"<area key>@<effect name>"` (split on the first `@`; area keys never contain `@`). `def _parse_areas(raw: list[str]) -> list[tuple[str, str]]` returning `(effect, area)` pairs, raising `ValueError` on a malformed value or unknown key.

- [ ] **Step 1: Write failing tests** (use the `client`, `db`, `me` fixtures and cleanup style of `tests/test_journal_custom_effects.py`): `test_marks_are_saved_for_a_ticked_built_in_effect` (post `side_effects=Headache`, `areas=head@Headache` and `areas=neck@Headache`; stored pairs are those two); `test_marks_for_a_ticked_custom_effect_are_saved` (custom name containing `@` and `|` is kept intact); `test_unticking_an_effect_drops_its_marks` (save with marks, re-save without the tick, zero marks); `test_a_tampered_key_is_refused` (`areas=bogus@Headache` returns 422 and nothing is saved, including no new custom effect); `test_marks_for_an_effect_that_is_not_ticked_are_ignored` (no 422, none saved); `test_resaving_replaces_the_marks`; `test_a_removed_custom_effect_keeps_its_marks_on_past_days` (delete it from the list via `/journal/custom-effects/{id}/delete`; marks remain).
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_journal_effect_areas.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `_parse_areas`; in `save_journal_entry` collect pairs before the `if errors:` check (error key `"areas"`, message "Invalid body area."), then after the custom effects are settled keep only pairs whose effect is in `posted_side_effects` or `ticked`, clear and rebuild `entry.effect_areas` the same delete-then-recreate way as the other child rows. Add `selectinload(JournalEntry.effect_areas)` to both loaders.
- [ ] **Step 4: Run** the new file plus `tests/test_journal*.py -q`. Expected: PASS.
- [ ] **Step 5: Commit and push**: `journal: save the body areas marked for each side effect`.

### Task 4: Showing the Marks in Entries

**Files:**
- Modify: `app/routers/journal.py` (`_entry_view`, and the two empty-view dicts at lines 172 and 276), `app/templates/measurements/index.html:700-706`
- Test: `tests/test_journal_effect_areas_view.py`

**Interfaces:**
- Consumes: `describe()` (Task 1), stored marks (Task 3).
- Produces: each entry view has `"effect_areas": dict[str, list[str]]` (effect name to area keys, `AREAS` order), `{}` for empty views. A Jinja global/filter or context function `area_text(keys) -> str` wrapping `describe`.

- [ ] **Step 1: Write failing tests**: `test_the_side_effects_cell_names_the_marked_areas` (after saving Headache with head and neck, the `data-label="Side effects"` cell contains `Headache (Head, Neck)`); `test_an_effect_without_marks_is_unchanged` (cell reads exactly as before); `test_custom_effects_show_their_areas_too`; `test_a_shared_viewer_sees_the_areas` (use the sharing helpers already used in `tests/test_journal.py` or `tests/test_security_cross_user.py`; assert the area text appears for the second user); `test_each_marked_effect_has_a_view_on_body_button` (button with `data-action="view-effect-body"` and `data-areas="head neck"` present).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** the view key and the cell: each effect renders its name, then ` (labels)` when marked, then a `View on Body` small button with `data-action="view-effect-body"`, `data-effect`, and `data-areas` (space-separated keys). Keep the existing comma-joined output for unmarked effects and Other.
- [ ] **Step 4: Run** the new file plus `tests/test_journal*.py tests/test_security_cross_user.py -q`. Expected: PASS.
- [ ] **Step 5: Commit and push**: `journal: entries name where each side effect is felt`.

### Task 5: The Body Map and the Popups

**Files:**
- Create: `app/templates/journal/_body_map.html`, `app/static/js/body-map.js`
- Modify: `app/templates/measurements/index.html` (Side Effects fieldset at 570-598; add two dialogs near `journal-dialog`; script tag at 1025), `app/static/js/journal.js`, `app/static/css/app.css`, `app/routers/journal.py` (context: `body_areas`, `body_shape`), `app/routers/measurements.py` only if the context must be added in `_render`
- Test: `tests/test_journal_body_map_page.py`

**Interfaces:**
- Consumes: `AREAS`, `_silhouette_shape(sex)` from `app/routers/measurements.py`.
- Produces: Jinja macro `body_map(areas, shape, id_prefix, interactive=true)` in `_body_map.html` rendering two SVGs (`viewBox="0 0 320 440"`), front and back, each with a `<clipPath>` using `shape.body_path`, the outline stroke, and one shape per area with `data-area="<key>"`, `class="body-area"`, `role="button"`, `tabindex="0"`, `aria-pressed="false"`, `aria-label="<label>"` when interactive; a Whole Body toggle button `data-area="whole_body"`. Dialogs: `#effect-body-dialog` (editor: title with the effect name, the map, Clear, Cancel, Done) and `#effect-view-dialog` (read-only map, Close). JS in `body-map.js`: toggling `aria-pressed` and a `selected` class; opening the editor from a `Mark on Body` button (`data-action="mark-effect-body"`, `data-effect`) with the current marks read from the form's hidden inputs; Done writes one `<input type="hidden" name="areas" value="key@Effect">` per mark into the entry form (replacing that effect's earlier inputs); the Mark on Body button is hidden while its checkbox is unticked and its label shows the count when marked (`Mark on Body (2)`); unticking removes that effect's hidden inputs. `view-effect-body` opens the read-only dialog shaded from `data-areas`.

- [ ] **Step 1: Write failing tests**: `test_the_journal_form_offers_mark_on_body_for_every_effect` (a `data-action="mark-effect-body"` button per built-in effect and per custom effect, with `data-effect` equal to its name); `test_the_map_has_every_area_once_per_dialog` (each key from `area_keys()` appears as `data-area="<key>"` exactly once inside `#effect-body-dialog`, and the front and back SVGs are both present); `test_the_read_only_map_has_no_buttons` (no `role="button"` inside `#effect-view-dialog`); `test_editing_an_entry_prefills_the_marks` (GET `?tab=journal&edit=<day>` after saving marks contains `<input type="hidden" name="areas" value="head@Headache">`); `test_the_map_uses_the_viewers_outline` (a user with sex Female gets the female `body_path` in the page).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** the macro, dialogs, JS and CSS (areas: transparent fill with a visible stroke on hover/focus, selected fill from an existing accent CSS variable; popup max width fits a 375 px screen, areas keep at least a 24 px tap size by scaling the SVG to the dialog width). Prefilled hidden inputs are rendered by the template from `today_entry.effect_areas`. Wire `body-map.js` with `defer` next to `journal.js`.
- [ ] **Step 4: Run** the new file plus `tests/test_journal*.py tests/test_button_styling.py -q`. Expected: PASS.
- [ ] **Step 5: Check it in the browser** with `preview_start`: sign in is not needed if the preview user is already signed in (never enter a password). Open Measurements, Journal tab, New Entry; tick a side effect, open the map, tap several areas on both views, press Done, save, reopen the entry and confirm the marks and the list text; take a screenshot of the map at desktop and at `resize_window` mobile width. Adjust the Task 1 shape numbers until every area sits on the right part of the male and female outlines and Left/Right are the person's own sides. Read the console for errors.
- [ ] **Step 6: Commit and push**: `journal: mark where a side effect is felt on a body map`.

### Task 6: The Over-Time Picture

**Files:**
- Create: `app/journal/area_counts.py`
- Modify: `app/routers/journal.py` (`journal_tab_context`), `app/routers/measurements.py` (pass the query parameters through `_render` if the context needs them), `app/templates/measurements/index.html` (new section after Trends), `app/static/css/app.css`
- Test: `tests/test_journal_area_counts.py`

**Interfaces:**
- Consumes: `body_map` macro (Task 5), stored marks.
- Produces: `def area_counts(session: Session, uid: int, effect: str | None, since: date | None) -> dict[str, int]` counting distinct entry days per area key for that owner only (`effect=None` counts all side effects, a day counted once per area); `def side_effects_marked(session, uid) -> list[str]` the distinct effect names the owner has marked, sorted. Query parameters `fx` (effect name or empty for all) and `fx_days` (`30`, `90` or `all`, default `90`). The section renders only when the person has any marks.

- [ ] **Step 1: Write failing tests**: `test_counts_distinct_days_per_area`; `test_an_effect_filter_limits_the_counts`; `test_the_range_excludes_older_days` (a mark 100 days ago is out of 90, in `all`); `test_other_users_marks_are_never_counted` (second user's marks do not appear for the first); `test_a_removed_custom_effect_still_counts`; `test_the_page_shades_by_count_and_hides_with_no_marks` (page has `data-count="3"` on the area marked on three days; no section when nothing is marked); `test_an_unknown_range_falls_back_to_90`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** `area_counts` with one grouped query; the section is a GET form (effect select, range select, Show button) with the read-only map where each area has `data-count`, a fill opacity of `count / max_count`, and `<title>` text `Lower Back: 3 days`; below the map a plain list of the marked areas with their day counts so the numbers are not colour only.
- [ ] **Step 4: Run** the new file plus `tests/test_journal*.py -q`. Expected: PASS.
- [ ] **Step 5: Check it in the browser** (preview): the section appears after marks exist, filtering works, mobile width fits, no console errors.
- [ ] **Step 6: Commit and push**: `journal: a picture of where side effects show up over time`.

### Task 7: Finish

**Files:**
- Modify: `CHANGELOG.md` (entry at the top of the current section, in the existing style), the user guide page for the Journal if one lists side effects (search `app/templates` for "Side effects" in help text and update only where it describes ticking them)

- [ ] **Step 1:** Add the CHANGELOG entry and any help-text line.
- [ ] **Step 2:** Run the full suite `.venv/Scripts/python.exe -m pytest -q` (about 6 minutes; run it so the output is written to a file and read its last lines). Expected: all pass, no failures. Report the counts as they are.
- [ ] **Step 3:** Run the vendor-name scan `C:\tmp\amide-scrub\denylist_scan.py` after planting a known positive in a scratch file to prove it works, then confirm it is clean on the diff (names never printed or committed).
- [ ] **Step 4: Commit and push**, then watch CI to the end and report green or red. Do not tag or deploy unless told.
