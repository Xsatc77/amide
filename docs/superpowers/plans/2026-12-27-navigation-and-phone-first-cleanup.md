# Navigation And Phone-First Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the 12-link top bar with five groups (bottom tab bar on a phone), give every page one fixed home in a group tab strip, make Today the home screen, split the Body page and Settings into smaller pages.

**Architecture:** One module, `app/nav.py`, owns the whole map (groups, items, which URL belongs to which item). `base.html` renders the group bar and the group's tab strip from it, so pages do not set their own navigation. Everything after Task 2 only moves existing content under that map.

**Tech Stack:** FastAPI, Jinja2 templates, vanilla CSS in `app/static/css/app.css`, pytest (`.venv/Scripts/python.exe -m pytest tests -q -p no:warnings`; full suite takes 6-8 minutes).

**Spec:** `docs/superpowers/specs/2026-12-27-navigation-and-phone-first-cleanup-design.md`

## Global Constraints

- No feature removed, no database or model change, no new JavaScript framework, no new colour theme (spec: Non-Goals).
- Every old URL keeps working, by serving the page or redirecting (spec: Anti-Goals).
- Phone breakpoint is the existing `max-width: 720px`.
- Keep the skip link, `aria-current`, keyboard use, focus rings and the existing accessibility tests passing. Old nav tests are updated to the new structure, never deleted.
- Group names in this order: Today, Plan, Track, Supplies, More.
- Nothing personal or vendor-specific in code, tests or commit messages. Run the vendor scan (`.venv/Scripts/python.exe "$TEMP/scan_staged.py" --cached`) before every commit.
- Commit trailer `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. "Commit" means commit and push. Tag and deploy only when the owner says so. Next tag would be v1.4.5.

## Review Focus

1. Pages that are in no group (`/protocols/5/edit`, `/inventory/12`, `/settings/ingest`, `/backup`, `/sources`, a 404) must still render with a sensible group highlighted and never crash. Pinned in Task 1.
2. Signed-out pages (login, legal) must show no bar. Pinned in Task 2.
3. The bottom bar must not hide the footer or the last row of a page, and must not print. Pinned in Task 2 (CSS assertions) and Task 6 (live check at 375 px wide).
4. Old links with extra query parts (`/measurements?tab=journal&edit=2026-12-01`, `?tab=labs&peptide=3`, redirects with `imported=`) must still land on the right page. Pinned in Task 4.
5. The Admin section of Settings must stay hidden from non-admin users when sections become separate pages. Pinned in Task 5.

---

### Task 1: The Navigation Map

**Files:**
- Create: `app/nav.py`, `tests/test_nav_map.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) NavItem(key: str, label: str, href: str, prefixes: tuple[str, ...], flag: str | None = None)`
  - `@dataclass(frozen=True) NavGroup(key: str, label: str, icon: str, items: tuple[NavItem, ...])` (`icon` is inline SVG path markup)
  - `GROUPS: tuple[NavGroup, ...]`
  - `@dataclass(frozen=True) NavView(groups: tuple[NavGroup, ...], group: NavGroup | None, item: NavItem | None, items: tuple[NavItem, ...])`
  - `build(path: str, tab: str | None = None, flags: frozenset[str] = frozenset()) -> NavView`. `items` is the current group's items minus any whose `flag` is not in `flags`.

Map (key: label → href; prefixes the item owns):
- Today: `today` Today → /today; `dashboard` Dashboard → /dashboard (also `/progress`).
- Plan: `protocols` Protocols → /protocols; `calendar` Calendar → /calendar; `library` Library → /library; `stacks` Goal Stacks → /library/stacks; `notes` My Notes → /library/learning; `calculator` Calculator → /calculator.
- Track: `body` Body → /body (also `/measurements` with any tab not below); `food` Food → /food (also `/measurements` with `tab=food` or `tab=macros`); `journal` Journal → /journal (also `/measurements` with `tab=journal`); `labs` Labs → /labs (also `tab=labs`); `apple` Apple Health → /measurements?tab=apple, flag `apple`; `workouts` Workouts → /workouts (also `/fitness-test`).
- Supplies: `stock` Stock → /inventory; `orders` Orders → /inventory/orders; `spending` Spending → /inventory/spending; `vendors` Vendors → /vendors.
- More: `settings` Settings → /settings (also `/backup`, `/account`); `learn` Learn → /learn; `links` Links → /links; `about` About → /about.

Rule: the longest prefix match on whole path segments wins (`/inventory/orders/3` is Orders, `/inventory/12` is Stock). A path matching nothing gives `group=None, item=None`.

- [ ] **Step 1: Write failing tests** in `tests/test_nav_map.py`:
  - `test_five_groups_in_order`: `[g.label for g in GROUPS] == ["Today", "Plan", "Track", "Supplies", "More"]`.
  - `test_every_item_href_resolves_to_itself`: for each item with a plain href, `build(item.href).item.key == item.key` (for the Apple item pass `tab="apple"` and `flags={"apple"}`).
  - `test_longest_prefix_wins`: `/inventory/orders/3` → `orders`; `/inventory/12` → `stock`; `/library/stacks` → `stacks`; `/library/7` → `library`.
  - `test_measurements_tabs`: `build("/measurements", "food").item.key == "food"`, `"journal"`, `"labs"`, `"macros"`→`food`, `None` and `"measurements"` → `body`.
  - `test_unlisted_pages_keep_their_group`: `/protocols/5/edit` → group Plan, item protocols; `/settings/ingest` → group More; `/nope` → `group is None`, `items == ()`.
  - `test_apple_item_only_with_its_flag`: `"apple" not in [i.key for i in build("/body").items]`; with `flags={"apple"}` it is present.

- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_nav_map.py -q -p no:warnings`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `app/nav.py` to the interface above. Path segments are compared as `path == p or path.startswith(p + "/")`. Icons: one small stroke-style SVG path per group, matching the existing print icon style (24x24 viewBox, stroke currentColor).
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `git add app/nav.py tests/test_nav_map.py` ("nav: one map of groups, tabs and which URL belongs where").

---

### Task 2: The Bar And The Tab Strip

**Files:**
- Modify: `app/templating.py` (expose the builder), `app/templates/base.html`, `app/static/css/app.css`, `app/templates/inventory/list.html:12-13`, `app/templates/library/list.html:10`, `tests/test_main_menu.py`, `tests/test_accessibility.py`
- Create: `app/templates/_nav.html`, `app/templates/_subnav.html`, `tests/test_group_nav.py`

**Interfaces:**
- Consumes: `app.nav.build`.
- Produces: Jinja global `nav_view(request)` returning `NavView` for `request.url.path` and `request.query_params.get("tab")`, with flags taken from `request.state.nav_flags` (a `set` or absent).

- [ ] **Step 1: Write failing tests** in `tests/test_group_nav.py` (and update the two old test files in the same step so they describe the new structure):
  - Signed in: `/dashboard` main nav labels are exactly `["Today", "Plan", "Track", "Supplies", "More"]`; the Today link is `aria-current="true"` and the sub-strip (`aria-label="Section"`) lists `Today`, `Dashboard` with Dashboard `aria-current="page"`.
  - `/inventory/orders` sub-strip lists Stock, Orders, Spending, Vendors with Orders current; `/library/stacks` highlights Goal Stacks.
  - `/inventory` and `/library` pages no longer contain the old Orders / Spending / Goal stacks / My notes buttons (the in-transit "Track Orders" link stays).
  - Exactly one `aria-current="page"` per page (existing accessibility rule).
  - Signed out: `/login` and a legal page contain neither `aria-label="Main"` nor `aria-label="Section"` (see `tests/test_legal_pages.py` for the existing pattern).
  - Page with no group (`/nope` 404 and `/protocols/<id>/edit`) renders without error.
  - CSS string assertions (same style as `tests/test_accessibility.py`): the stylesheet has a `@media (max-width: 720px)` rule that positions `.nav` fixed to the bottom, a `body` bottom padding, `env(safe-area-inset-bottom)`, and `.nav`/`.subnav` inside the existing `@media print` hide rule.
  - Update `test_main_menu.py`: menu order test uses the five labels; fitness-test test now expects it under Workouts in the Track strip; Nutrition test becomes "Food is current on `?tab=food`, Body elsewhere"; the profile-menu test expects Settings then Log out only.
  - Update `test_accessibility.py`: skip link comes before `class="nav"`; the Main landmark and current-page test uses the new `aria-label="Main"` nav with one `aria-current="page"` (the sub-strip item) on `/inventory`.
- [ ] **Step 2: Run** the three files. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `_nav.html`: `<nav class="nav" aria-label="Main">` with one `<a>` per group (icon above label, `href` = first visible item's href, `class="active"` and `aria-current="true"` when current).
  - `_subnav.html`: rendered only when `nav_view.group` exists and has more than one item: `<nav class="subnav" aria-label="Section">`, current item gets `aria-current="page"`.
  - `base.html`: replace the 12 links with the `_nav.html` include, include `_subnav.html` between `</header>` and `<main>`, and remove Learn and About from the account menu panel. Both includes render only when `request.state.user` is set.
  - `app.css`: desktop keeps the current inline bar; at `max-width: 720px` the Main nav is fixed to the bottom, five equal columns, minimum 56 px tall plus the safe-area inset, label `0.7rem`; `.subnav` scrolls sideways with 44 px tall tabs; body bottom padding clears the bar; both hidden in print. Reuse the existing colour variables.
  - Remove the Orders / Spending buttons from `inventory/list.html` and the Goal stacks / My notes buttons from `library/list.html`.
- [ ] **Step 4: Run** the three test files plus `tests/test_legal_pages.py tests/test_calculator_page.py tests/test_calendar_page.py`. Expected: PASS.
- [ ] **Step 5: Full suite**, read the result, then vendor scan and commit ("nav: five groups, a bottom bar on a phone, one tab strip per group").

---

### Task 3: Today As Home

**Files:**
- Modify: `app/routers/auth.py:22` (`HOME`), `app/templates/dosing/today.html`, `app/static/css/app.css`, tests that assert the post-login redirect
- Create: `tests/test_today_home.py`

**Interfaces:** Consumes the nav map (Today and Dashboard are already the Today group's items).

- [ ] **Step 1: Write failing tests** in `tests/test_today_home.py`:
  - After login the redirect target is `/today` (find the existing login-redirect assertions with `grep -rn '"/dashboard"' tests` and update them to `/today`, keeping a test that `/dashboard` itself still renders).
  - `/today` has a quick-action row (`class="quick-actions"`) with links labelled `Log Dose`, `Weigh In`, `Log Meal`, `Start Workout`; hrefs: `#doses` (an anchor placed on the due-dose list), `/measurements?tab=measurements&new=1`-style link that opens the existing measurement dialog (use the same `edit`/open mechanism the page already has; if none exists for "new", link to `/body#measurement-dialog` and open on load via the existing `data-open-on-load` pattern when `?new=1`), `/food`, `/workouts`.
- [ ] **Step 2: Run** expect FAIL.
- [ ] **Step 3: Implement.** `HOME = "/today"`. Add the row under the Today page head (large tap targets, four across on a phone, two by two under 360 px). Keep the existing "Quick Exercise" and "Journal" buttons.
- [ ] **Step 4: Run** the new tests and the auth tests. Expected: PASS.
- [ ] **Step 5: Full suite, vendor scan, commit** ("today: the home screen, with the four daily jobs one tap away").

---

### Task 4: Split The Body Page

**Files:**
- Modify: `app/routers/measurements.py` (add routes near line 722, `_render` near line 599), `app/templates/measurements/index.html`
- Create: `app/templates/measurements/_tab_body.html`, `_tab_food.html` (already exists as `_food.html`: reuse), `_tab_journal.html`, `_tab_labs.html`, `_tab_apple.html`, `tests/test_body_pages.py`

**Interfaces:**
- Consumes: `list_measurements(request, tab, ...)` behaviour and `_render(..., tab=...)`.
- Produces: `GET /body`, `/food`, `/journal`, `/labs` serving the same content as `/measurements?tab=measurements|food|journal|labs`; `request.state.nav_flags = {"apple"}` set when `show_apple_tab`.

Ruling for the executor (my call): the old `/measurements?tab=X` URL redirects (303) to the clean URL only when the query string is exactly `tab=X`. Any other query (`edit=`, `peptide=`, `imported=`, `range=`) keeps rendering in place, because forms and post-redirects across the app target those URLs. `tab=apple` stays at `/measurements?tab=apple`.

- [ ] **Step 1: Write failing tests** in `tests/test_body_pages.py`:
  - `/body`, `/food`, `/journal`, `/labs` each return 200 and contain a marker unique to their tab (take the markers from the current `?tab=` pages).
  - `/measurements?tab=food` returns 303 to `/food`; same for journal, labs, measurements → `/body`; `/measurements` with no tab → `/body`.
  - `/measurements?tab=journal&edit=<today>` and `/measurements?tab=labs&peptide=<id>` return 200 and render the right tab (Review Focus 4).
  - Track strip highlights Food on `/food`, Body on `/body`.
  - The page no longer contains its own inner `class="tabs"` strip.
  - Equivalence: for each tab, the main content of `/measurements?tab=X&range=90` (renders in place) contains the same section headings as before the change (record the headings list from the current page into the test as literals before editing).
- [ ] **Step 2: Run** expect FAIL.
- [ ] **Step 3: Implement.** Move each `{% if active_tab == ... %}` block of `index.html` into its partial file with no content change; `index.html` keeps the shared macros and includes the partial for the active tab; delete the inner `.tabs` nav. Add the four routes calling the existing handler with a fixed tab, and the exact-query redirect. Set `nav_flags` in `_render`.
- [ ] **Step 4: Run** `tests/test_body_pages.py` and every measurements, journal, labs, food and health test file (`ls tests | grep -E "measure|journal|lab|food|apple|health|water|macro"`). Expected: PASS.
- [ ] **Step 5: Full suite, vendor scan, commit** ("body: Body, Food, Journal and Labs are separate pages").

---

### Task 5: Settings In Sections

**Files:**
- Modify: `app/routers/settings.py:146` (`GET /settings`) and the redirect after each POST handler, `app/templates/settings/settings.html`
- Create: `tests/test_settings_sections.py`

**Interfaces:** Produces `GET /settings` (section list) and `GET /settings?section=<key>` (one section). Section keys and titles, in order: `account` Account And Security, `reminders` Reminders, `food-body` Food And Body, `inventory` Inventory And Labels, `sharing` Sharing, `display` Display, `data` Data And Backup, `admin` Admin (admins only). The existing card-to-section assignment is the builder's call (cards keep their ids and forms, and are moved, not rewritten).

- [ ] **Step 1: Write failing tests** in `tests/test_settings_sections.py`:
  - `/settings` lists the sections as links (`Admin` only for an admin; a non-admin user gets no Admin link and `/settings?section=admin` returns 403 or the section list, never the admin forms: Review Focus 5).
  - Each `?section=<key>` page contains only its own cards: assert one known form action per section (for example `/settings/username` under `account`, `/settings/reminders` under `reminders`, `/settings/units` or `/settings/body-profile` under `food-body`, `/settings/labels` under `inventory`, `/settings/display` under `display`) and that it is absent from the other sections.
  - Every `/settings/...` POST still redirects back to `/settings?section=<its section>` (parametrise over the handlers listed in `settings.py`; password and username errors still render in their own section with 422).
  - An unknown `section` value shows the section list.
- [ ] **Step 2: Run** expect FAIL.
- [ ] **Step 3: Implement.** Section list as cards (title plus one-line description); within a section show a "Back to Settings" link at the top. The old in-page anchor nav (`#user`, `#display`, ...) is removed. Old `#anchor` links elsewhere in the app (`grep -rn "settings#" app tests`) are repointed to `?section=`.
- [ ] **Step 4: Run** `tests/test_settings_sections.py` and every test file mentioning `/settings` (`grep -rl "/settings" tests`). Expected: PASS.
- [ ] **Step 5: Full suite, vendor scan, commit** ("settings: sections you open one at a time").

---

### Task 6: Phone Polish, Then A Live Check

**Files:**
- Modify: `app/static/css/app.css`, and templates only where a table does not already stack on a phone
- Create: `tests/test_phone_layout.py`

- [ ] **Step 1: Write failing tests** in `tests/test_phone_layout.py` (CSS-string style like `tests/test_accessibility.py`): inside `@media (max-width: 720px)`, `.btn`, `.tab`, `.wk-tab`, `.subnav a` and form inputs have `min-height: 44px`; `.table-wrap` tables that already use `data-label` cells stack as cards; the main action button of the Inventory, Body and Protocols pages (`.page-head .btn-primary`) is full width.
- [ ] **Step 2: Run** expect FAIL.
- [ ] **Step 3: Implement** the rules in `app.css`. For each of Inventory, Body and Protocols, open the page at 375 px wide with the Browser pane (`resize_window` preset mobile, a local run of the app with a test account that already exists; never create accounts or enter passwords), find any sideways scroll with `document.documentElement.scrollWidth > innerWidth`, and fix what overflows.
- [ ] **Step 4: Run** the new tests plus the full suite. Expected: PASS.
- [ ] **Step 5: Live check and commit.** At mobile and desktop widths confirm the bottom bar, the sub-strip, Today quick actions, `/food`, and a Settings section; report anything not verified as "Not established". Vendor scan, commit ("phone: bigger tap targets and stacked tables on the worst pages").
