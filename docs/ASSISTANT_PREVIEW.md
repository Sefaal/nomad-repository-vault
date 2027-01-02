# Offline Assistant Preview (sample page)

A short, beginner-friendly walkthrough for generating and reading the
standalone **assistant preview** sample. Everything you need is the checkout
and Python 3, which you already have. These steps install nothing, start no
server or network, and never run code you do not already own.

> **What this page is:** `scripts/preview_assistant.py` renders six
> **fabricated** assistant examples (one per readiness state, plus one
> unsupported-build case) into a single, self-contained HTML file printed to
> standard output. It is a *visual sample only*: it shows what the assistant
> UI looks like. It does **not** build anything and does **not** validate a
> release. See "Sample page vs. a real offline build" below.

## Before you start

- You are at the top level of the checkout.
- Python 3 is already installed (the preview uses only the standard library).
- Pick a folder for the generated page that is **outside the checkout** — for
  example your Desktop or a fresh folder in your home directory. Keeping the
  generated file out of the checkout means it never appears in `git status`.

## Generate the sample page

The script prints the whole HTML document to standard output, so redirect
stdout to a file. Wrap the output path in double quotes so a path containing
spaces works.

> **UTF-8:** the page contains a non-ASCII middle dot (`·`). Setting
> `PYTHONUTF8=1` makes Python write standard output as UTF-8 on every
> platform, including Windows consoles that default to an ANSI codepage, so
> the character is preserved.

### Windows PowerShell

```powershell
# from the top level of the checkout
cd "C:\path\to\checkout"
$env:PYTHONUTF8 = "1"
$out = "$HOME\Desktop\Assistant preview (sample).html"
python -B -c "from pathlib import Path; import sys; from scripts.preview_assistant import build_document; Path(sys.argv[1]).open('x', encoding='utf-8').write(build_document())" "$out"
```

### macOS / Linux

```sh
# from the top level of the checkout
cd "/path/to/checkout"
export PYTHONUTF8=1
out="$HOME/Desktop/Assistant preview (sample).html"
(set -C; python3 -B scripts/preview_assistant.py > "$out")
```

Notes:

- The path above has a space on purpose to prove quoting works. Use any path
  you like, but keep it **outside the checkout**.
- `-B` stops Python from writing `__pycache__` folders into the checkout.
- On Windows the interpreter is usually `python`; on macOS/Linux it is
  usually `python3`. Use whichever exposes Python 3 on your machine.
- Platform status: the macOS/Linux command was run end-to-end on Linux and
  produced the expected file. The Windows PowerShell block is the equivalent
  form and has **not** been executed here (untested).

Confirm the file was created and is non-empty:

```powershell
# PowerShell
Get-Item $out | Format-List Name, Length
```

```sh
# macOS / Linux
ls -l "$out"
```

## Open the page locally

Open the `.html` file in a web browser (double-click it, or drag it into a
browser window). It is fully self-contained and contains no scripts, links,
forms, or network requests, so opening it while offline is safe — it cannot
load remote assets or run code.

## Try the three goals

Each of the six examples has three collapsible panels, one per goal. Click the
**Use**, **Preserve**, and **Build** summaries to expand them and read the
heading and next-step text for that goal in that state:

| Goal | What to look for |
|---|---|
| **Use** | Whether a release is listed and usable right now. |
| **Preserve** | Whether to keep the source for later. |
| **Build** | For `review`/`releases` states: the preparation steps, a bounded list of supported targets, and the per-platform offline steps. For other states: a short next-step line only. |

The data is fabricated and fixed, so a given state always shows the same
guidance — this is a layout and wording preview, not a live evaluation.

## Reading the page offline on a spare device (safe)

If you want to open it on an actual offline machine, do it **safely**:

1. Use a **separate, disposable local machine** you control — not the NOMAD
   host, not a machine holding secrets or production data, and not a box that
   holds a remote session you depend on.
2. Copy the single `.html` file to that machine. It is self-contained; nothing
   else is needed.
3. Open it in a browser on that machine. It works with no network.
4. To take that machine offline, use the **operating system's own controls**
   (Airplane Mode / the network toggle). Do **not** run privileged or scripted
   network-disconnect commands, and do **not** drop any remote/SSH session you
   rely on to get back.
5. **Restore connectivity** before you end the session: turn the network back
   on with the OS controls, confirm your remote access is back, and only then
   log out.

> **Never disconnect remote access you depend on.** This read-only sample page
> has no network activity of its own; the only reason to go offline is to
> confirm the file opens and reads correctly without a connection.

## Sample page vs. a real offline build

Do not confuse this preview with the real workflow:

| This preview page | A real offline build |
|---|---|
| Shows the assistant UI with **fabricated** data | Uses a **real** repository and its package |
| Renders HTML to a file; proves nothing about a build | Runs the documented offline helper with `--offline` |
| No network, no code, opens anywhere offline | Needs saved tools, Docker (Linux containers), a matching architecture |
| Not a pass/fail result | Produces a real `report.json` you read locally |
| Not release validation | A passing report is a smoke check, still not a guarantee the app works |

Release validation is separate: verify package integrity (`VERIFY.md`), review
the build warnings (`OFFLINE_BUILD_WARNINGS.md`), and follow the full
walkthrough in `OFFLINE_BUILD_ASSISTANT.md`.

## Troubleshooting

| Symptom | What to do |
|---|---|
| `python: command not found` (macOS/Linux) | Use `python3` if that is how Python 3 is exposed on your machine; the preview needs no install. |
| A stray `__pycache__` folder appears | Re-run with `-B` (as shown) so bytecode caches are not written into the checkout, then remove the stray folder. |
| Output file looks empty | Check you redirected stdout with `> "path"` (not `2>`); the preview prints to stdout. |
| Garbled middle dot (`·`) on Windows | Set `$env:PYTHONUTF8 = "1"` before the command and re-run; open the file in a UTF-8 editor or browser. |
| A path with spaces fails | Make sure the whole path is inside double quotes. |
| A file landed inside the checkout | Point the output path outside the checkout and delete the stray file so `git status` stays clean. |
| The page looks "broken" | It is not: there are no scripts to run. Reload it and expand the goal panels manually. |

## What this page does not do

- Installs or upgrades no software in any step above.
- Downloads, fetches, or executes no untrusted or remote code.
- Starts no network, server, Docker, or real build.
- Modifies the checkout; the generated file lives outside it.

## Related documents

- [OFFLINE_BUILD_ASSISTANT.md](OFFLINE_BUILD_ASSISTANT.md) — the full first-time-user walkthrough of the offline build assistant.
- [REPOSITORY_READINESS.md](REPOSITORY_READINESS.md) — the readiness classifier and the "How to test offline" guide.
- [VERIFY.md](VERIFY.md) — the package integrity verification reference.
- [OFFLINE_BUILD_WARNINGS.md](OFFLINE_BUILD_WARNINGS.md) — how the build warnings list is built.
