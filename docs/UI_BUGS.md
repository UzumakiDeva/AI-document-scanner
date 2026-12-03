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

---

# Round 2: first-time-user walkthrough (2026-12-03)

Fixed the same day and re-checked in the browser: UX-01, 04, 06, 09, 13, 14, 17, 18, 19, 20, 21. UX-09 and UX-13 are style changes (bolder badge, divider above Delete) not visually inspected. UX-04 adds a plain "Loading…" line. The rest were fixed later: UX-02 (match count), 05 (larger rule IDs; the shorthand evidence labels come from the data, not the UI), 07 (Remove is now a quiet text link), 08 (clearer wording, dates labelled "dated"), 15 (duplicate unit hidden in the UI; the cause is in the rule text generator), 16 (three-step note on Add policy), 22 and 23 (bigger tap targets, tabs scroll sideways on phones). Not yet seen: the Add policy form while a policy is being read.

A Haiku agent used the app like a new loan officer on a 1280 px laptop and a 375 px phone, read-only (no create, delete, re-run or submit). I checked each report against the code. Items are marked **Open** (confirmed or very likely), **Not reproduced** (the code says otherwise), or **Needs info**.

| ID | Type | Severity | Status | Screen | Summary |
|----|------|----------|--------|--------|---------|
| UX-01 | Wording | Medium | Fixed | Cases | Nothing says what the tool does; only "The credit decision stays with you." |
| UX-02 | Feedback | Low | Fixed | Cases search | No "N matches" count while searching (the header still says 39 cases). Related to UI-07 |
| UX-03 | Feedback | Low | Not reproduced | Cases search | Search is said to clear on return. The code keeps it in `filter.q` |
| UX-04 | Feedback | Medium | Fixed | Case page | Blank page for 2 to 3 seconds when opening a case; no loading indicator |
| UX-05 | Wording | Low | Fixed | Findings | Evidence uses shorthand ("dob on id") and a tiny rule ID |
| UX-06 | Wording | Medium | Fixed | Report vs app | App says Met / Not met; the printable report (`precheck/agents/report.py`) says Satisfied / Not satisfied |
| UX-07 | Visual | Low | Fixed | Documents tab | Remove sits beside View in the same style |
| UX-08 | Wording | Low | Fixed | Documents tab | "belongs to someone else" and a bare date, with no label for what the date is |
| UX-09 | Visual | Medium | Fixed | Cases list | "All clear" badge is visually weaker than "Needs attention" |
| UX-10 | Visual | Low | Needs info | Case cards | Badge position varies by title length (observed on phone) |
| UX-11 | Wording | Low | Needs info | Case list | Mixed case-name patterns come from the test data, not the UI |
| UX-12 | Flow | Medium | Not reproduced | Case page | "Printable report" has `target="_blank"` in the code. The agent saw it open in the same tab; this may be the preview pane's behaviour |
| UX-13 | Visual | Low | Fixed | More menu | "Delete case" has no divider or distinct style, so it is easy to hit by mistake |
| UX-14 | Wording | Medium | Fixed | Policies list | "Reading it: 0 tokens" looks broken or unfinished |
| UX-15 | Wording | Low | Fixed | Policy rules | "Read as:" lines contain duplicated or raw wording (e.g. "(months)" twice). This text comes from the policy reading, not the layout |
| UX-16 | Flow | Medium | Fixed | Add policy | The button says "Read policy" and nothing shows the steps (read, check, save). The "turns dark grey" claim is a hover state and is not a bug |
| UX-17 | Flow | Medium | Fixed | New case | The first policy is preselected with no hint it is a default |
| UX-18 | Visual | Medium | Fixed | Unknown case/policy | The error is a bare bordered box with "Unknown case" and no explanation |
| UX-19 | Wording | Low | Fixed | Unknown policy | The link says "Back to cases" instead of "Back to policies" |
| UX-20 | Wording | Medium | Fixed | Usage | Headings are In / Out / Cached; stage names are code names (policy_check, doc_review); no sentence on what they mean. The claim that the policies table has no headers is Not reproduced (the code gives it the same headings) |
| UX-21 | Mobile | High | Fixed | Usage, phone | Columns 3 and up are hidden below 600 px wide (`th:nth-child(n+3)`), so only the Calls column shows |
| UX-22 | Mobile | Medium | Fixed | Case page, phone | Source links and "← Cases" are about 17 px tall; hard to tap |
| UX-23 | Mobile | Low | Fixed | Case page, phone | Title wraps to 3 lines; action buttons stack unevenly; the tab row wraps |

## Not tested in round 2
Failed and Reviewing badges (none exist in the data), Download JSON, View original PDF, Re-run, any delete, and the Add policy and New case submits. The draft-policy screen (save bar, flagged rules) still has not been seen.

## Kept (what the testers liked)
Needs attention first with counts; findings that read in plain language with page-linked evidence; evidence opens the PDF at the right page; inline rename that can be cancelled; clear empty-search message; reload and Back work; no sideways scroll on phone; calm, consistent look.
