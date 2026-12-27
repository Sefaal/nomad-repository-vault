# Validate offline builds

Run these optional checks from the repository root on a disposable Linux
machine with networking disabled. Each check builds a tiny local project
from a fresh Vault ZIP. The scripts configure offline package managers.
The host supplies network isolation.

## Prepare the tools before disconnecting

All checks need Git and Python 3.12. Put the required tools on PATH. Run
only the checks for which you have the prerequisites.

| Check | Additional tools used in validation | Local dependency |
| --- | --- | --- |
| Go | Go 1.25.14 | A subpackage in the same module |
| npm | Node.js 22.24.0 and npm 10.9.9 | A local file dependency named `local-math` |
| Rust | Rust and Cargo 1.101.0, target libraries and linker | A path dependency named `answer-core` |
| Python | A local pip wheel, tested with pip 26.3.1 | A generated `localmath==0.1` wheel |

For Rust, export `CARGO_BUILD_TARGET=x86_64-unknown-linux-musl` and set
`CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER` to the absolute path of
the matching linker. We used rust-lld. The seed creates Cargo.lock offline.
The exported project builds with `cargo build --frozen -j 2`.

For Python, export `PIP_WHEEL` as the absolute path to a trusted pip wheel.
The check uses this file directly without a system pip installation.

## Run the checks

Use Bash and an executable scratch filesystem with space for the build
caches. Define this function once. It gives each invocation a private home
and scratch directory and removes them when the subshell exits.

```bash
vault_offline_check() (
    set -eu
    work=$(mktemp -d "${TMPDIR:-/tmp}/vault-check.XXXXXXXX")
    trap 'rm -rf -- "$work"' EXIT
    export HOME="$work" TMPDIR="$work" CARGO_HOME="$work/cargo"
    export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
    export GIT_ALLOW_PROTOCOL=file CARGO_NET_OFFLINE=true
    python3 -IB "scripts/offline_checks/$1.py"
)
```

Run each command separately. Check for `PASS` and exit status zero before
continuing. A failure in one command can otherwise be hidden by a later success.

```bash
vault_offline_check fixture
vault_offline_check go_check
vault_offline_check npm_check
vault_offline_check rust_check
vault_offline_check python_check
```

## Interpret the results

The fixture self-test creates a disposable Git commit and verifies its
export. It checks the revision, selected builds, warnings, untested status,
source paths and exact bytes. Each language check repeats those checks
on its own fixture and uses only the verified source files.

- Go verifies modules, builds in read-only module mode and runs the binary.
- npm generates a lockfile offline, runs a clean install with a fresh cache
  and executes the fixture's build script.
- Rust builds with a fresh Cargo home and runs the compiled binary.
- Python installs the generated wheel from a separate local wheelhouse
  into a temporary target and runs the exported application. A second
  install into a fresh target must fail because the wheelhouse is empty.

Each language check expects the result 42. Success demonstrates a real
offline build or installation for that fixture on the tested host. It leaves
the original inventory marked `untested`. These checks do not cover Docker
image restoration, arbitrary third-party projects or other architectures.

See [package verification](VERIFY.md) and
[offline build warnings](OFFLINE_BUILD_WARNINGS.md).
