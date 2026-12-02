# Side Effect Body Map Design

## Intent

A person who ticks a side effect in a journal entry can say where on the body they feel it, by tapping areas on a front and back body outline. Several areas can be marked for one side effect. The marks are shown in the entry as a list of area names and as a picture, and an over-time picture shows which areas a side effect shows up in most.

Why: "Joint pain" alone says little; "Joint pain: left knee, lower back" can be compared across days and across peptides.

## Goals

- From the journal entry form, each ticked side effect offers a Mark on Body button that opens a popup with a front and a back body outline.
- Any area can be tapped to mark it, tapped again to clear it. Several areas per side effect. A Whole Body choice is available for effects that are not local (fatigue).
- Works for the built-in side effects and for a person's own saved ones.
- Each saved entry shows the marked areas by name beside the side effect, with a View on Body button that shows the picture.
- The Journal tab gets an over-time picture: choose All Side Effects or one, choose a range (30 days, 90 days, All); an area is shaded darker the more days it was marked.
- Marking is optional. A side effect with no areas behaves exactly as today.

## Non-Goals

- No free-form dots or coordinates; areas are fixed, named regions.
- Free-text Other has no areas.
- No link to injection sites, the AI summary or the Progress Review in this change.
- No new body outlines drawn from scratch beyond what the areas need (see Approaches).

## Approaches

- **A. Named areas shaded on front and back outlines (chosen).** Reliable names, easy to count, one picture serves entry, popup and over-time views. Costs drawing the areas and a back view.
- B. Tap anywhere to drop a dot. Exact spots, but names guessed from positions are unreliable and dots are hard to compare over time.
- C. Fixed circles like the injection site picker. Quickest, but only set points, so not any body part.

## Design

**Areas.** A fixed list of about 30 named areas with stable keys, kept in one module (`app/journal/body_areas.py`) with the label, view (front/back) and an SVG shape for each. Front: Head, Face, Neck, Chest, Left/Right Shoulder, Left/Right Upper Arm, Left/Right Elbow, Left/Right Forearm, Left/Right Hand, Upper Abdomen, Lower Abdomen, Left/Right Hip, Left/Right Thigh, Left/Right Knee, Left/Right Shin, Left/Right Foot. Back: Back of Head, Back of Neck, Upper Back, Lower Back, Left/Right Back of Arm, Left/Right Glute, Left/Right Back of Thigh, Left/Right Calf. Plus Whole Body. "Left" and "Right" are the person's own sides.

**Drawing.** The existing traced male/female outline (`_silhouette_shape`, 320 x 440) is reused; the back view uses the same outline. Each area is a simple shape (rectangle, ellipse or polygon) placed from the outline's landmarks and clipped to the outline with an SVG clip path, so shading never leaves the body. Areas are tappable and keyboard-focusable with an accessible name.

**Storage.** One new table `journal_effect_areas` (migration 0110): `entry_id` (cascade delete), `effect` (the side effect's name as written: the built-in value or the custom name, so removing a custom effect never changes past days), `area` (the area key). Unique on the three columns. Added to the Journal section of the backup and restore list. Shared journals show areas to the people the entry is shared with, the same as the side effects themselves.

**Saving.** The popup writes hidden inputs into the entry form on Done; Cancel discards. The server keeps only valid area keys for side effects that are ticked on that entry; unticking a side effect drops its areas. Unknown keys are refused with the usual form error.

**Entry list and form.** The Side Effects column shows `Joint pain (Left Knee, Lower Back)`. Reopening an entry for edit pre-fills the marks.

**Over-time picture.** A section on the Journal tab, server-rendered from query parameters (side effect, range), using the same area shapes with a fill strength from the day count, and the count in each area's tooltip and screen-reader label. Shows only the viewer's own entries.

## Constraints

- No personal data or vendor data in the repo or tests; tests use made-up entries.
- Works on a phone: the popup fits a narrow screen and areas are large enough to tap.
- Existing entries, backups and Share files keep working unchanged.

## Left to the Builder

Exact area shapes and positions (checked visually by rendering the outline), button wording details, shading colours (use existing theme colours, with the count also given as text), and test layout.
