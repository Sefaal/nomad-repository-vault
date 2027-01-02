# Offline Build Assistant

This document is a first-time-user walkthrough for the offline build
assistant modules. It explains what each module does, when the assistant is
needed versus when a release or preserved source is sufficient, and walks
through the full offline testing workflow.

On the dashboard, expand a saved repository and choose **Open offline build assistant**
under **Offline readiness**. You can also open **Offline builds** on the preferred
branch. Choose **Use**, **Preserve** or **Build** to see the next step.
The [sample page](ASSISTANT_PREVIEW.md) works without a Vault server.

## What the assistant is and is not

| Is | Is not |
|---|---|
| A set of pure, standard-library-only text helpers | A build runner or CI system |
| Server-side HTML rendering (one file) | A client-side JavaScript bundle |
| Fixed, human-written guidance for three goals | A substitute for `BUILD-OFFLINE.txt` in the package |
| A readiness-state → next-step classifier | A pass/fail test harness |

The assistant never executes anything, never downloads anything, and never
interpolates caller text into command strings. Every string is fixed,
human-written guidance.

## Source files

| File | Role |
|---|---|
| `scripts/offline_assistant.py` | Pure classifier: `decision(row, goal, busy)` → `{goal, state, heading, next_step, can_prepare}` |
| `scripts/assistant_view.py` | Server-side HTML: `assistant_html(row, names, plan, busy, has_selection)` → `<section class="rv-assistant">` |
| `scripts/assistant_steps.py` | Ordered `(title, body)` pairs: the full online-prep → offline-retry walkthrough |
| `scripts/assistant_requirements.py` | Maps manifest names + saved plan → `[{system, target, tools, check}]` records |
| `scripts/assistant_platforms.py` | `platform_steps(os_name)` → ordered offline-setup steps for Windows / macOS / Linux / generic |
| `scripts/assistant_reports.py` | `report_help()` → ordered `(heading, body)` pairs explaining `report.json` |
| `scripts/assistant_help.py` | `troubleshooting()` → ordered `(symptom, next_step)` pairs for common problems |

## When the assistant is not needed

If your goal is **use** or **preserve**, the assistant tells you one thing
and stops:

- **Use** – releases are listed and look complete. Pick a compatible
  release and download it. No build is involved.
- **Preserve** – keep the saved source and verify a separate recovery
  backup after exporting. No build is involved.

For either goal, the dashboard's readiness badge and the
[REPOSITORY_READINESS.md](REPOSITORY_READINESS.md) guide are sufficient.

The assistant's extra guidance (steps, requirements, platform guides) is
rendered **only for the `build` goal** and only when the repository state
is `review` or `releases` (the `can_prepare` states). In `blocked`, `scan`,
`source`, `busy`, or `unsaved` states, the build goal shows a short
next-step sentence and no guidance.

## The three goals

The assistant classifies every repository row against three goals:

| Goal | Question it answers |
|---|---|
| **use** | "Can I download and use a release right now?" |
| **preserve** | "Should I keep this source for later?" |
| **build** | "Can I prepare and test an offline build?" |

The readiness classifier (`offline_assistant.decision()`) picks a
heading and a next-step sentence for the current goal and state. The
full state × goal matrix is exercised inline in `offline_assistant.py`.

## Walkthrough

The following steps follow the order a first-time user would take when
preparing and testing an offline build. They mirror the output of
`assistant_steps.steps()`.

### 1. Saved choices (optional)

From the dashboard, open **Offline builds** for the repository. In the
"Choose offline builds" panel, select the targets you want to prepare.
Saving a choice is what makes `prepare_selected.py` available in the
downloaded package. This step is optional; it does not start a build.

If no selection is saved, `assistant_steps` omits the `prepare_selected.py`
guidance and points you to `BUILD-OFFLINE.txt` for the helpers that are
actually present in the package.

### 2. Verify the package

After downloading, verify the archive before extracting:

```sh
# Linux
sha256sum -c SHA256SUMS

# macOS
shasum -a 256 -c SHA256SUMS
```

Or use the dedicated verifier:

```sh
python3 -I -B scripts/verify_package.py "/path/to/package.zip"
```

See [VERIFY.md](VERIFY.md) for the full reference, including `--json`
output and exit-code meanings. A clean result proves file integrity only;
it does not prove the build works.

### 3. Review gaps before going offline

Open "Review libraries and missing items" and the build warnings while you
are still online. See [OFFLINE_BUILD_WARNINGS.md](OFFLINE_BUILD_WARNINGS.md)
for how the warnings list is built. An empty or partial list does not prove
that every dependency is present.

### 4. Online preparation (saves tools)

On a separate, disposable test machine that holds no secrets and no
production data, run the preparation helper documented in
`BUILD-OFFLINE.txt`. This step **uses the network** to save tools and
cached dependencies into the package folder. It is not the offline test.

> **Safety:** Do not run preparation on the NOMAD host. Do not disconnect
> any remote session you depend on. Work only inside the freshly extracted
> folder on a machine you control locally.

### 5. Platform-specific disconnection

`assistant_platforms.platform_steps(os_name)` returns an ordered list of
steps for each platform. The key steps are:

1. Work only inside the extracted folder, on a machine you control.
2. Open a terminal inside that folder.
3. Before cutting the network, confirm Python >= 3.11 and a Docker that
   runs Linux containers are available.
4. Note the CPU architecture.
5. Turn the network off using the OS's own graphical controls (no
   privileged commands, no scripted changes).
6. Check that every network adapter is disconnected in system settings.
   A ping timeout alone is inconclusive.
7. **Do not disconnect a remote session you depend on.** Do not run
   anything on the NOMAD host.

The `generic` fallback is used for any `os_name` that is not `windows`,
`macos`/`osx`/`darwin`, or `linux`.

### 6. Offline retry (proves tools work)

With the network confirmed off, run the same documented helper from
`BUILD-OFFLINE.txt` with its `--offline` flag (only if that helper is
actually present in the package). The offline check runs with
`--network=none` and `--pull=never`. A command that attempts a download
means the saved tools are incomplete; go back to the online preparation
step.

### 7. Reading the report

`assistant_reports.report_help()` explains the `report.json` lifecycle:

- **Where it comes from:** written by the offline helper into a new
  `firmware-*/` or `verification-*/` folder inside the extracted package. The Go helper reports its result in the terminal.
- **Open it locally:** the Offline builds page reads it in your browser;
  it is never uploaded to the server.
- **Commit matching:** the report is stamped with the commit it was
  produced from. If the two commits differ, the page says so.
- **Check statuses:** checks start as `Pending`. Project checks finish as
  `Passed` or `Failed`. Firmware checks can finish as `Offline build passed`,
  `Built without firmware files` or `Failed`.
  A pass is a smoke or consistency check, **not** a guarantee that the
  application works.
- **Invalid files:** the page rejects broken JSON, files over 8 MiB,
  more than 25,000 checks, or unrecognized statuses.
- **No report yet:** do not fabricate a passing file. Check
  `BUILD-OFFLINE.txt` for the documented command.

### 8. Troubleshooting

`assistant_help.troubleshooting()` returns ordered `(symptom, next_step)`
pairs for the most common problems. See the module source for the full
text; the key symptoms are: missing packages, SDKs not found, incompatible
architecture, Docker unavailable, insufficient disk space, checksum failure,
stale revisions, attempted downloads while offline, a missing report, and
a machine that is not truly offline.

### 9. Retaining a working kit

Keep the entire extracted folder together and private, including cached
dependencies, toolchains (for example `kits/`, `go-tools.tar`,
`toolchains.tar`), and any `report.json` output. Before discarding an old
kit, verify that a restore from the saved package works on a separate
machine so you have a verified fallback.

## First-time-user acceptance checklist

Work through this list in order. Each item should be independently
verifiable before moving to the next.

- [ ] I understand my goal is **use**, **preserve**, or **build**, and I
      have read the relevant section of
      [REPOSITORY_READINESS.md](REPOSITORY_READINESS.md).
- [ ] If my goal is **build**, the readiness state is `review` or
      `releases` (the `can_prepare` states).
- [ ] I have reviewed the build warnings list
      ([OFFLINE_BUILD_WARNINGS.md](OFFLINE_BUILD_WARNINGS.md)) while
      still online.
- [ ] I have downloaded the package and verified it
      ([VERIFY.md](VERIFY.md)).
- [ ] I have a separate, disposable test machine that holds no secrets
      and no production data.
- [ ] I have confirmed Python >= 3.11 and a working Docker on the test
      machine **before** cutting the network.
- [ ] I have noted the CPU architecture of the test machine.
- [ ] I have run the online preparation helper documented in
      `BUILD-OFFLINE.txt` and confirmed it completed successfully.
- [ ] I have turned off the network using the OS's own graphical controls
      and confirmed disconnection with a read-only check.
- [ ] I have run the offline helper with its `--offline` flag (only if
      that helper is actually present in the package).
- [ ] I reviewed the local report or, for Go, the terminal result.
- [ ] I understand that a passing report is a smoke check, **not** a
      guarantee that the application works.
- [ ] I have run the real target on the offline machine and confirmed its
      actual operation myself.
- [ ] I have kept the entire folder together and private, including
      cached dependencies and toolchains.
- [ ] I have a verified fallback (a restore from the saved package works
      on a separate machine) before discarding any old kit.

## Verify the assistant

From the checkout root, run the assistant tests and the two standalone checks.

```sh
python3 -B -m unittest discover -s tests -p '*assistant*.py'
python3 -B scripts/offline_assistant.py
python3 -B scripts/assistant_requirements.py
```

The test suite covers the remaining helpers. Running an individual helper
module without a command-line entry point does not test its behavior.

## Related documents

- [REPOSITORY_READINESS.md](REPOSITORY_READINESS.md) - the integrated
  "How to test offline" guide and the readiness classifier reference.
- [VERIFY.md](VERIFY.md) - the package integrity verifier reference.
- [OFFLINE_BUILD_WARNINGS.md](OFFLINE_BUILD_WARNINGS.md) - how the build
  warnings list is built and what an empty list does and does not prove.
