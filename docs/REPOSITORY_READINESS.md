# Repository Readiness

Developer and operator guide for the offline-readiness evidence system, the
offline preview CLI, and the integration checklist for `dashboard.py`,
`Dockerfile`, and `progress.js`.

## What "readiness" means

Readiness is a **read-only classification** of the evidence already stored on
a repository row. It never runs a checkout, build, scan, or network call. The
classifier reads the `coverage`, `arduino`, `packages`, and `last` fields and
produces a single state, a short label, and a list of "still missing" notes.

The seven states, in precedence order (highest first):

| State | Badge label | Meaning | Practical next step |
|---|---|---|---|
| `busy` | In progress | An update or sync is running. All other evidence is suppressed. | Wait for the job to finish, then re-check. |
| `unsaved` | Awaiting sync | No successful sync has been recorded yet. | Run a sync first; readiness is not available until then. |
| `blocked` | Blocked | The dependency scan reports an incomplete or broken dependency (e.g. outstanding crates, files, ZIPs, npm packages). | Review the outstanding items listed in the panel; fix or install the missing dependencies, then re-scan. |
| `scan` | Scan needed | No usable dependency scan is available yet. | Open **Offline builds** on the repository page and run a dependency scan. |
| `releases` | Releases need attention | GitHub release downloads are pending, unsupported, or failed. | Resume release downloads (internet required) via the **Releases** tab, or check the download log for failures. |
| `source` | Source only | No recognized build manifest and no packages to prepare. | Read the project's build instructions; add a manifest or dependencies if an offline build is needed. |
| `review` | Needs review | The recorded evidence leaves the build unverified. **This is not a pass.** | Follow the offline build guide and test the build on a separate machine with networking disabled. |

Key invariants enforced by the test suite:

- **No state reads as a pass.** A saved sync, cached dependency, or good release
  list never proves that an offline build succeeds.
- **Blocked/scan always outranks releases.** A good release list never masks a
  real dependency failure.
- **Release evidence never upgrades past review.** Release counters are
  reported independently but cannot override the build state.

## Source files

| File | Role |
|---|---|
| `scripts/vault_readiness.py` | Pure classifier: `assess()`, `gap_notes()`, `badge_html()`, `panel_html()`, `STYLES` |
| `scripts/preview_readiness.py` | Offline preview CLI; renders a self-contained HTML document to stdout |
| `progress.py` | `readiness()` (label/hint/color) and `readiness_html()` used by the live dashboard |
| `dashboard.py` | Server-rendered dashboard; calls `readiness_html()` per row |
| `progress.js` | Client-side polling, filtering, and UI state updates |

### `assess()` return value

```python
{
    'state': 'busy' | 'unsaved' | 'blocked' | 'scan' | 'releases' | 'source' | 'review',
    'label': str,          # short human-readable badge text
    'dependency': str,     # dependency status (reused from progress.readiness)
    'hint': str,           # one-line hint (reused from progress.readiness)
    'release': str,        # GitHub release summary
    'pending': int,        # non-negative count of pending release files
}
```

### `gap_notes()`

Returns a list of up to five short "still missing" strings drawn from the
row's `coverage`, `arduino`, and `packages` fields. Used by `panel_html()`
to populate the `<ul>` of actionable items inside the readiness panel.

## Preview CLI

The preview renders a complete, self-contained HTML document using the real
`dashboard.page()` shell plus the `badge_html` / `panel_html` / `STYLES`
pieces from `vault_readiness`. Every repository row is a fabricated sample.
No production data, no live endpoints, no JavaScript, no network access.

### Usage

```bash
python3 -IB scripts/preview_readiness.py > preview.html
```

Open `preview.html` in a browser to inspect the badge and panel styling.
The `-I` flag isolates Python from user site packages and Python environment variables. The `-B` flag prevents bytecode cache writes.

### Safety measures applied to the preview document

- A restrictive **Content-Security-Policy** (`form-action 'none'`,
  `navigate-to 'none'`, `script-src 'none'`, `connect-src 'none'`,
  `base-uri 'none'`, `frame-src 'none'`, `object-src 'none'`) restricts form submissions and external resources. The preview removes links independently of browser support for navigation restrictions.
- All `href` attributes are removed so sample controls cannot navigate.
- Every `<button>`, `<input>`, `<select>`, and `<textarea>` is disabled via
  `_disable_controls`.
- External asset references (icons, favicons, images) are stripped.
- No `<script>` elements are emitted.

### What the preview is and is not

| Is | Is not |
|---|---|
| A UI demonstration of the readiness badge and panel | A live dashboard |
| Self-contained, offline, no network required | A production artifact |
| Fabricated sample rows covering five of the seven states | A representation of real repository data |
| Useful for CSS and markup review in a browser | A substitute for the test suite |

## Test suite

The following command includes the four new test files and existing readiness tests.

```bash
python3 -B -m unittest discover -s tests -p 'test*readiness*.py' -v
```

| File | Focus |
|---|---|
| `tests/test_vault_readiness.py` | Classification: all seven precedence branches, release parser edge cases, `gap_notes()` content |
| `tests/test_readiness_evidence.py` | State-matrix invariants: no state reads as a pass, blocked/scan outranks releases, release evidence never upgrades past review |
| `tests/test_readiness_controls.py` | Control-level markup: correct `/repo/<id>` routes, POST-only forms with CSRF, no mutation controls for invalid id or busy/unsaved rows, deterministic rendering, input immutability |
| `tests/test_readiness_preview.py` | Structural and safety: invokes the preview CLI as a subprocess, parses the HTML, asserts CSP is present, no `<script>` tags, all controls disabled, no `href` attributes, five distinct sample states and separate sync and readiness indicators |

All tests use the standard library only. No mocks, no browser, no network, no
filesystem writes (in-memory `sqlite3` where a `Row` object is needed).
## Preview boundaries and integration checklist

The checks below describe the current preview. For live rollout, package the classifier with the dashboard, retain the standalone preview outside the image, and verify the existing controls on a running instance.

When modifying `dashboard.py`, `Dockerfile`, or `progress.js`, verify the
following:

### `dashboard.py`

- [ ] `readiness_html(row)` is called only when `row['last']` is truthy and
      the row is not busy. See line 105: `{readiness_html(row) if row['last']
      and not busy else ''}`.
- [ ] The `progress.readiness()` function remains the source of the label,
      hint, and colour for the inline `<p>` readiness line.
- [ ] `scripts/vault_readiness.py` is **not** imported by `dashboard.py`;
      the live dashboard uses `progress.readiness_html()`. The
      `vault_readiness` module is used only by the preview CLI and the test
      suite.
- [ ] Add new readiness states to the
      `KNOWN_STATES` set in `tests/test_readiness_preview.py` and to the
      `STYLES` block in `scripts/vault_readiness.py`.

### `Dockerfile`

- [ ] `scripts/vault_readiness.py` and `scripts/preview_readiness.py` are
      **not** copied into the container image (they are developer-only tools).
      If they are added, confirm they do not import any non-stdlib package.
- [ ] The `progress.py` module (which contains `readiness()` and
      `readiness_html()`) **is** copied into the image and must remain
      importable from `dashboard.py`.
- [ ] The `PYTHONDONTWRITEBYTECODE=1` env var is set; the preview CLI
      uses `python3 -IB` (isolated mode) to avoid `__pycache__` writes.

### `progress.js`

- [ ] The readiness badge and panel are server-rendered HTML; `progress.js`
      does not create or modify them. Ensure any DOM-refresh logic (e.g. the
      polling loop that replaces card inner HTML) preserves the
      `.rv-readiness` and `.rv-readiness-badge` elements.
- [ ] The `data-state` attribute on `.repo-row` uses the dashboard states
      (`busy`, `attention`, `update`, `saved`), **not** the readiness states.
      Do not conflate the two.
- [ ] If new readiness-related UI is added to the dashboard, it must be
      server-rendered and must not depend on JavaScript to appear.

## Preserved features

The readiness system is additive. The following existing features are
unaffected and must continue to work:

- Repository add/remove forms with CSRF tokens
- Update status and progress bars
- Name, status, and sort filters
- Automatic update schedules
- NOMAD AI indexing and review
- Reader sharing (read-only API)
- Coverage and Arduino library panels
- Release download and resume controls

## Limitations

- **No live-rollout claims.** A `review` state means the build needs an
  offline test; it does not mean the build will succeed.
- **No authentication or publisher proof.** A clean `verify_package` result
  does not authenticate the publisher or prove offline buildability.
  See [VERIFY.md](VERIFY.md).
- **No Docker or arbitrary-project coverage.** The offline validation checks
  validate only small local fixtures, not Docker image restoration or
  arbitrary third-party projects.
  See [OFFLINE_VALIDATION.md](OFFLINE_VALIDATION.md).
- **Empty warning list is not proof of build success.** The offline build
  warnings are advisory; an empty list does not guarantee the build works.
  See [OFFLINE_BUILD_WARNINGS.md](OFFLINE_BUILD_WARNINGS.md).
- **No private paths or credentials.** The preview and the readiness panel
  never expose private storage paths, mount points, or credentials.

## Related documentation

| Document | Topic |
|---|---|
| [VERIFY.md](VERIFY.md) | Package verification CLI, `--json` output, exit codes, what clean does and does not prove |
| [OFFLINE_VALIDATION.md](OFFLINE_VALIDATION.md) | Per-language offline build validation, env vars, runner CLI, fixture self-test |
| [OFFLINE_BUILD_WARNINGS.md](OFFLINE_BUILD_WARNINGS.md) | Four warning codes, caveats (first-20 cap, unselected projects, empty list is not proof of build success) |
| [QUICKSTART.md](../QUICKSTART.md) | First installation and update instructions |
| [INSTALL.md](../INSTALL.md) | Advanced installation, Compose, troubleshooting |
| [README.md](../README.md) | Overview, save your first repository, offline builds, AI and search |

