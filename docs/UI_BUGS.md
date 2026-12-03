# UI bug tracker

File under test: `precheck/ui/index.html` (tab layout, Paper theme).
Source of findings: browser QA pass run by a Haiku agent on 2026-12-03 at 1280, 768 and 375 px, then each item checked against the code.
Nothing in the app's data was changed during the pass.

Fixed on 2026-12-03 and re-checked in the browser (desktop for UI-01, 04, 05, 06; a 375 px phone for UI-02, 03).

Status values: **Open**, **Fixed**, **By design**, **Needs info**.

| ID | Severity | Status | Where | Summary |
|----|----------|--------|-------|---------|
| UI-01 | Medium | Fixed | Cases list, all widths | The literal text "null" is rendered between status sections |
| UI-02 | High | Fixed | Case page, phone | The More menu is pushed off the left edge of the screen |
| UI-03 | Medium | Fixed | Case page, phone | The page scrolls sideways because a finding's calculation line does not wrap |
| UI-04 | Low | Fixed | Case page, desktop | Escape does not close the More menu |
| UI-05 | Low | Fixed | Add policy form, More menu | The file chooser still uses the browser's default look |
| UI-06 | Low | Fixed | Tabs (case and policy pages) | Tabs and their panel are not linked for screen readers |
| UI-07 | Info | By design | Cases list | The header count still shows all cases while a search is active |

## Details

### UI-01 "null" text between sections (Medium)
- **Steps:** open `#/` and scroll below the "Needs attention" group.
- **Actual:** the text `nullnull` appears between groups.
- **Cause (confirmed in code):** `casesView` returns `null` for an empty group, and `replaceChildren(null)` turns each `null` into a text node reading "null". Happens once per empty group (Reviewing and Failed here).
- **Fix:** filter out the `null` entries before calling `replaceChildren`.

### UI-02 More menu off screen on phones (High)
- **Fix applied:** on screens up to 640 px the menu is a bottom sheet with a dimmed backdrop.
- **Steps:** 375 px wide, open any case, tap "More ▾".
- **Actual:** the menu (`.pop`, `right:0`, 250 px wide) has its left edge at -144 px, so Add files, Rename and Delete are unreachable.
- **Cause:** the menu is anchored to the right edge of a button that sits at the left once the header wraps.
- **Fix:** on narrow screens anchor it to the left edge (`left:0; right:auto`) or make it a full-width sheet.

### UI-03 Sideways scroll on phones (Medium)
- **Steps:** 375 px wide, open a case with a calculation line such as "2026-10-05 + 60 months = ...".
- **Actual:** page width 459 px against 375 px.
- **Cause (confirmed in code):** `.code` uses `white-space:nowrap`, and findings use that class for the calculation text.
- **Fix:** allow wrapping for `.finding .code` (`white-space:normal; overflow-wrap:anywhere`).

### UI-04 Escape does not close More menu (Low)
- **Cause (confirmed in code):** the menu is a `<details>` that only closes on an outside click. The Escape handler closes the document viewer only.
- **Fix:** extend the keydown handler to close any open `details.menu` and return focus to its summary.

### UI-05 Default file chooser and select (Low)
- **Actual:** "Choose File / No file chosen" keeps the browser's own button. The policy select inside the More menu has no custom arrow.
- **Fix:** style `input[type=file]::file-selector-button` as a pill button, and give selects a custom arrow.

### UI-06 Tab accessibility (Low)
- **Fix applied:** tabs and panel are linked (`id`, `aria-controls`, `aria-labelledby`), only the active tab is in the tab order, and Left/Right/Home/End move between tabs.
- **Actual:** tabs have `role=tab` and a correct `aria-selected`, but no `id` / `aria-controls` linking them to the panel, and all four are in the tab order.
- **Fix:** add ids and `aria-controls`, use a roving `tabindex` and Left/Right arrow keys.

### UI-07 Header count during search (Info, by design)
- The summary line ("39 cases · 29 need attention") intentionally describes all cases, not the search result. Left as is. Reopen if you would rather it show the filtered count.

## Not confirmed by the pass
- **Delete on an unused policy:** all six policies are in use, so the enabled state and confirm dialog were never exercised.
- **Draft policy screen:** no draft existed, so the sticky save bar (Discard / "Looks right, save policy") has not been looked at.
- **Document viewer dialog:** it has `role=dialog` but no `aria-modal` and no focus trap; not rated.
- **Changes tab:** shown only when a policy has an earlier version. None of the six saved policies had one, so it was not seen.

## Passed
No console errors and no failed requests on any page at any width; no sideways scroll on any page at 1280 and 768, or at 375 outside the case page; search, group expand/collapse, tab switching (kept across auto-refresh), document viewer open and close (button and Escape), navigation highlighting, back and forward, delete disabled for in-use policies, no stray colours, single font family.

## How to re-run
Start the app (`precheck` in `.claude/launch.json`), then repeat the same checks at 1280, 768 and 375 px.
