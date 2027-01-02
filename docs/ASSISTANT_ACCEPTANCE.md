# Offline Assistant Acceptance Checklist (sample preview)

Purpose: manual QA checklist for the sample preview page produced by
`scripts/preview_assistant.py`. This checklist verifies the **rendered
layout sample** — a visual preview using fabricated data — and is **not** a
pass/fail result for any real offline build or release validation.

> **Not performed.** No browser tests have been run. Every box below starts
> unchecked. A human reviewer ticks each box only after personally opening
> the generated `.html` file and observing the stated behaviour.

---

## Environment

| Field | Value |
|---|---|
| OS / version | |
| Browser / version | |
| Viewport width (px) | |
| Zoom level (%) | |
| Colour mode (OS / browser / explicit) | |
| Date & time (local) | |
| Generated file path (outside the checkout) | |

---

## How to use

1. Generate the page using the command in `ASSISTANT_PREVIEW.md`.
2. Open the `.html` file in a browser while offline.
3. For each section, tick every box that is confirmed and record any defect
   in the **Defects** table below.
4. **Expectation** states what the page *should* show. **Observed** is the
   reviewer's own note of what *was* seen. Keep the two separate.

---

## Scenario 1 — Rust workspace, saved with pending releases

State: saved, not busy — full assistant guidance is rendered.

- [ ] Heading reads "1. Rust workspace, saved with pending releases"
- [ ] Three `<details>` panels are present and expandable: **Use**, **Preserve**, **Build**

**Use panel**
- [ ] Expectation: pending releases need attention and compatibility must be checked

**Preserve panel**
- [ ] Expectation: guidance to keep the source for later; clearly distinct from Build guidance

**Build panel (expand it)**
- [ ] Expectation: "Preparation and offline testing" numbered step list is present
- [ ] Expectation: "Supported targets" shows a non-empty list (Cargo.lock detected)
- [ ] Expectation: "Prepare a separate offline test machine" has Windows, macOS and Linux `<details>` panels

Observed:

---

## Scenario 2 — Python service, incomplete dependencies

The build is blocked until missing inputs are addressed.

- [ ] Heading reads "2. Python service, incomplete dependencies"
- [ ] Three `<details>` panels: **Use**, **Preserve**, **Build**

**Use panel**
- [ ] Expectation: reflects the incomplete-dependency state; no release is offered as ready

**Preserve panel**
- [ ] Expectation: guidance to keep the source for later; clearly distinct from Build guidance

**Build panel (expand it)**
- [ ] A next step explains what is missing.
- [ ] No preparation commands, target list or platform steps appear.

Observed:

---

## Scenario 3 — Source only, no recognised build manifest

The build is blocked until missing inputs are addressed.

- [ ] Heading reads "3. Source only, no recognised build manifest"
- [ ] Three `<details>` panels: **Use**, **Preserve**, **Build**

**Use panel**
- [ ] Expectation: reflects the source-only state

**Preserve panel**
- [ ] Expectation: guidance to keep the source for later; clearly distinct from Build guidance

**Build panel (expand it)**
- [ ] A next step explains what is missing.
- [ ] No preparation commands, target list or platform steps appear.

Observed:

---

## Scenario 4 — Rust workspace, update in progress

State: busy — build guidance is **suppressed**; only per-goal next-step text is shown.

- [ ] Heading reads "4. Rust workspace, update in progress"
- [ ] Three `<details>` panels: **Use**, **Preserve**, **Build**

**Use panel**
- [ ] Expectation: a single next-step line only; no release is offered

**Preserve panel**
- [ ] Expectation: a single next-step line only; clearly distinct from Build

**Build panel**
- [ ] Expectation: **only** a single next-step line is shown
- [ ] Expectation: no preparation steps, no target list, no platform panels (blocked while busy)
- [ ] Expectation: the blocked state is clearly communicated in the next-step text

Observed:

---

## Scenario 5 — Queued, never saved

State: unsaved — build guidance is **suppressed**; only per-goal next-step text is shown.

- [ ] Heading reads "5. Queued, never saved"
- [ ] Three `<details>` panels: **Use**, **Preserve**, **Build**

**Use panel**
- [ ] Expectation: a single next-step line only; no release is offered

**Preserve panel**
- [ ] Expectation: a single next-step line only; clearly distinct from Build

**Build panel**
- [ ] Expectation: **only** a single next-step line is shown
- [ ] Expectation: no preparation steps, no target list, no platform panels (blocked while unsaved)
- [ ] Expectation: the blocked state is clearly communicated in the next-step text

Observed:

---

## Scenario 6 — Unsupported build, C/C++ with CMake

The build is blocked until missing inputs are addressed.

- [ ] Heading reads "6. Unsupported build, C/C++ with CMake"
- [ ] Three `<details>` panels: **Use**, **Preserve**, **Build**

**Use panel**
- [ ] Expectation: reflects the unsupported-build state

**Preserve panel**
- [ ] Expectation: guidance to keep the source for later; clearly distinct from Build guidance

**Build panel (expand it)**
- [ ] A next step explains what is missing.
- [ ] No preparation commands, target list or platform steps appear.

Observed:

---

## Global checks — accessibility and appearance

### Keyboard-only operation
- [ ] Tab key moves focus through all `<summary>` elements in DOM order (Use → Preserve → Build per example, example 1 → 6)
- [ ] Enter or Space toggles the focused `<details>` panel open/closed
- [ ] No mouse interaction is required to expand or collapse any panel

### Visible focus
- [ ] When a `<summary>` receives keyboard focus, a visible focus outline appears (teal outline, 2 px solid, 2 px offset)
- [ ] The focus outline is visually distinct from the hover state

### Text zoom
- [ ] At 200% zoom (Ctrl/Cmd + `+`): all text remains readable; no horizontal overflow
- [ ] Long code tokens in `rv-a-cmd` and `rv-a-target` blocks do not break the layout (`overflow-wrap: anywhere`)

### Narrow screens (≤ 700 px)
- [ ] At a 700 px viewport width: card padding reduces; layout does not break
- [ ] No horizontal scrollbar appears
- [ ] All six examples and all goal panels remain reachable

### Dark and light appearance
- [ ] **Dark mode (page default):** page background is dark blue (#0c1520); card background is dark blue (#182832); body text is light (#eff6f8)
- [ ] **Light mode (OS/browser preference):** if the OS forces light mode, text and backgrounds remain legible; no white-on-white or dark-on-dark collisions
- [ ] Code blocks (`rv-a-cmd`, `rv-a-target`) are selectable and readable in both colour modes

### Blocked / restricted actions — clarity
- [ ] Scenarios 4 and 5 (busy / unsaved): the Build panel shows only a next-step line; the absence of build steps is clearly intentional, not a rendering error
- [ ] Scenarios 3 and 6 (no / unsupported manifest): the "Supported targets" fallback message is visually distinct (orange/amber) and explicitly states that an empty list is **not** a pass verdict

### Preservation vs. verified build — explicit separation
- [ ] The **Preserve** panel and the **Build** panel are separate `<details>` elements and are never merged
- [ ] Preserve guidance (keep source for later) is clearly distinct from Build guidance (offline build steps)
- [ ] No text in any scenario implies that preserving source is equivalent to a validated build
- [ ] The sample-only notice at the top of the page is visible before any example and states that all data is fabricated

---

## Evidence

> Record screenshot filenames, exact quoted text from the page, or a short
> narrative note per checked item.

| Area | Evidence (file / quote / note) |
|---|---|
| Scenario 1 — Rust, pending releases | |
| Scenario 2 — Python, incomplete deps | |
| Scenario 3 — Source only | |
| Scenario 4 — Rust, busy | |
| Scenario 5 — Queued, unsaved | |
| Scenario 6 — C/C++ unsupported | |
| Keyboard / focus | |
| Zoom / narrow screen | |
| Dark / light mode | |
| Blocked actions clarity | |
| Preservation vs. build separation | |

---

## Defects

| # | Severity | Scenario / area | Description | Steps to reproduce |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |

---

## Sign-off

| Role | Name | Date | Verdict (pass / fail / N/A) |
|---|---|---|---|
| QA reviewer | | | |
| Technical reviewer | | | |

> This checklist verifies the **visual sample preview** only. It is not a
> pass/fail result for any real offline build. Release validation is separate
> and documented in `OFFLINE_BUILD_ASSISTANT.md`, `VERIFY.md`, and
> `OFFLINE_BUILD_WARNINGS.md`.
