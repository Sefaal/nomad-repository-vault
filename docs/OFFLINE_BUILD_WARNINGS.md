# Offline build warnings

Before downloading a package, check whether the build helpers can use
your project layout. Vault checks committed paths without running project
code. A warning asks you to review the layout. It does not block selection
or export by itself.

## Where they appear

- **Build tab:** expand **Build warnings · N** under *Offline build*. It lists
  each path with a one-line reason.
- **Package ZIP:** the same checks are saved in `inventory.json` under the
  `build_warnings` key. The inventory includes every warning.

Each entry has `path` (repo-relative), `code` (one of the four below), and
`message`. From an extracted folder:

```sh
python3 -I -B -c 'import json;print(json.dumps(json.load(open("inventory.json"))["build_warnings"],indent=2))'
```

## The four codes

| Code | When it fires | Concrete path | Practical next step |
|------|---------------|---------------|---------------------|
| `missing-package-json` | `package-lock.json` with no sibling `package.json` | `web/package-lock.json` | Restore `web/package.json`, then re-check the npm root before `npm ci` |
| `missing-cargo-manifest` | `Cargo.lock` with no sibling `Cargo.toml` | `worker/Cargo.lock` | Restore `worker/Cargo.toml` or check which workspace the lockfile belongs to |
| `unsupported-project-path` | a recipe file under a folder whose name is not `[a-zA-Z0-9_.+-]+` | `my app/package-lock.json` | Rename the folder in the source repository, commit and sync, or prepare the project manually |
| `nested-go-module` | a `go.mod` in any subfolder — the Go helper targets the root module | `tools/cli/go.mod` | Build that module from its own folder; the root Go helper won't cover it |

For the Python, npm and Cargo helpers, each folder in a path may contain
ASCII letters, digits, underscores, periods, plus signs and hyphens.
Slashes separate folders. For example, `apps/web-ui/package.json` is a
valid path. A lockfile can have two independent warnings if its folder
name is unsupported and its companion manifest is missing.

## What to know before relying on the list

- **First 20 on the page.** The web panel caps at 20 and points to
  `inventory.json` for the rest.
- **Unselected projects are included.** Checks cover **all** detected project
  folders, independent of your saved selection — a folder you never pick can still warn.
- **An empty list does not prove a build works offline.** Test the selected
  projects with networking disabled.

## Example layout

Paths in the inventory are relative to the repository root. Inside the
downloaded ZIP, the same files appear under `source/`.

```text
source/
  go.mod
  web/
    package.json
    package-lock.json
  worker/
    Cargo.toml
    Cargo.lock
  py/requirements.txt
```

[Verify the package](VERIFY.md) before extracting it. Review the source
and prepare trusted projects on a separate development computer.
