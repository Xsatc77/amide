# Navigation And Phone-First Cleanup Design

Date: 2026-12-27. Status: awaiting approval.

## Intent

Amide has grown feature by feature. Today the top bar holds 12 equal links, and many features hide behind buttons or tabs on unrelated pages. The owner uses the app mostly on a phone, where this is worst. The goal is a layout where the daily jobs are one tap away and every feature has one obvious home.

## Goals

- Five top-level groups instead of 12 links, with one fixed home for every existing page.
- On a phone, a bottom tab bar that stays put. On desktop, the same five groups across the top.
- The same sub-tab strip on every page inside a group, so nothing hides behind a button.
- A Today screen that works as home: log a dose, weigh in, log a meal, start a workout.
- Settings split into short sections instead of one 696-line page.
- The 1,000-line Body page split so each tab is its own page.

## Non-Goals And Anti-Goals

- No feature is removed, renamed in a way that loses meaning, or moved out of reach.
- No database or model changes.
- No new JavaScript framework, no rewrite of templates, no new colour theme.
- Anti-goal: breaking bookmarks, the installed phone app, reminder links or the calendar feed. Every old URL keeps working, by serving the page or redirecting.

## The Structure

| Group | Contents |
|---|---|
| Today | Today (home), Dashboard |
| Plan | Protocols, Calendar, Library (with Goal Stacks and My Notes as tabs), Calculator |
| Track | Body, Food, Journal, Labs, Workouts (keeps its own Plans, Energy, Progress, Fitness Test tabs) |
| Supplies | Stock (Inventory), Orders, Spending, Vendors |
| More | Learn, Links, About, Settings, Log Out |

Phone: bottom bar with the five groups, an icon above each label. Tapping a group opens its first tab, and the tab strip sits at the top of the page. Desktop: the same five across the top, with the tab strip under them.

## Staging

Each stage is finished, tested and committed on its own. Tagging and deploy happen only when the owner says so.

1. **Navigation Shell.** One partial for the bottom bar and top bar, one partial for the group tab strip, and a map from each page to its group and tab. Replaces the 12-link bar. Old Orders, Spending, Stacks and Notes buttons become tabs.
2. **Today As Home.** Quick-action row at the top of Today. Dashboard becomes the second tab in the Today group. The login landing page is Today.
3. **Split The Body Page.** `/measurements?tab=…` becomes separate pages for Body, Food, Journal and Labs. The old query-string URLs redirect.
4. **Settings In Sections.** A list of sections (Account And Security, Reminders, Food And Body, Inventory And Labels, Sharing, Display, Data, Admin). On a phone, tapping a section opens it. Section contents are the existing cards, moved, not rewritten.
5. **Phone Polish.** Tap targets at least 44 px, wide tables turned into stacked cards, and the main action pinned where a thumb reaches it. Applied to the worst pages first: Inventory, Body, Protocols.

## Approaches Considered

- **A. Regroup navigation only.** Cheapest. Leaves the long pages and Settings as they are.
- **B. Regroup navigation and restructure pages, in stages.** Chosen by the owner.
- **C. Full redesign from scratch.** Rewrites about 120 templates and 1,900 lines of CSS. Rejected as high risk for no extra daily benefit.

## Constraints

- Keep the current CSS variables and look, including the user's colour theme and dark mode.
- Keep skip link, `aria-current`, keyboard use and the existing accessibility tests passing.
- Full test suite green before each push. The existing nav tests will change and must be updated to the new structure, not deleted.
- Nothing personal or vendor-specific in the repo, in tests or in commit messages.

## My Calls (For You To Check)

- Calculator goes under Plan, not Track. It plans a dose.
- The Nutrition link becomes "Food" and lives under Track.
- Dashboard moves under Today instead of being its own top-level link.
- Vendors sits under Supplies with Orders and Spending.
- Learn, Links and About go under More instead of the account menu.

## Left To The Builder

- Icons for the bottom bar (simple inline SVG, same style as the existing print icon).
- The exact breakpoint, which should match the existing 720 px phone breakpoint.
- Section order inside Settings.
- Which tables become cards in stage 5, chosen by actual width problems.
