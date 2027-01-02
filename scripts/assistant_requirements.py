#!/usr/bin/env python3
"""Describe the offline requirements for the build systems present in a repo.

This module exposes a single pure, standard-library-only helper::

    requirements(names, plan=None) -> list[dict]

``names`` is a finite iterable of repository-relative *filenames* and is
treated **purely as data**: it is only used for membership tests and
sorting.  Nothing is executed, nothing is interpolated into a shell, and no
network or subprocess activity occurs.

The supported targets are reused verbatim from
:func:`build_selection.choices` so this helper stays in lock-step with what
Vault already recognizes.  Every ``[system, target]`` pair is mapped to one
record shaped exactly as ``{system, target, tools, check}`` where:

* ``system`` -- the exact system string from :mod:`build_selection`
  (``Python``, ``npm``, ``Rust``, ``Go`` or ``PlatformIO``);
* ``target`` -- the exact original target string (the manifest path, or a
  PlatformIO environment name);
* ``tools``  -- a short, fixed string naming the Docker/Linux toolchain and
  the local cache the offline build needs;
* ``check``  -- a short, fixed string for the offline verification command.

The list is **deduplicated** (at most one record per ``system``/``target``
pair) and **deterministically sorted** by ``(system, target)``, so the same
input always yields the same output.  ``requirements`` returns ``[]`` when
nothing supported is present.

What is intentionally *not* reported (matching :mod:`build_selection`):
nested ``go.mod`` files (only the root module), a bare ``package.json``
(only ``package-lock.json``), manifest-only inputs such as ``Cargo.toml`` or
``pyproject.toml``, and any other unknown filename.  No support is inferred
for those.

Python / Docker-Linux requirements
----------------------------------
Every offline check runs inside a **Docker Linux container** (offline:
``--network=none``, ``--pull=never``, ``--cap-drop=ALL``); PlatformIO adds a
``linux/amd64`` pin.  Python projects are installed **wheel-only** from a
local wheelhouse (``pip install --no-index --find-links=/tmp/wheels
--only-binary=:all: -r requirements.txt``) and then verified with
``pip check``.  ``pip check`` only proves the *declared* dependencies install
offline and are mutually consistent -- it does **not** run the project's
code, and it does not establish that the application works.

Check limits (all systems)
--------------------------
The ``check`` strings are offline *smoke/consistency* checks (install plus a
basic build/verify), not proof that a full build or application succeeds.  An
empty result list therefore only means "no supported build file was named";
it is not a readiness or pass verdict.
"""
import json
import sys
from pathlib import Path

# scripts/assistant_requirements.py -> parents[1] is the repository root,
# which holds build_selection and its (root-level) dependencies.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import build_selection  # noqa: E402
from prepare_projects import RECIPES  # noqa: E402

__all__ = ['requirements']

# Fixed, short toolchain + offline-check strings per system.  These mirror the
# Docker recipes and offline checks in prepare_projects.py, prepare_go.py,
# prepare.py and scripts/offline_checks/.  They are deliberately fixed (not
# derived from the target) so the output is stable and easy to diff.
_REQUIREMENTS = {
    'Python': {
        'tools': 'Docker Linux container · python:3.12-slim · pip wheelhouse (binary-only)',
        'check': RECIPES['requirements.txt'][2],
    },
    'npm': {
        'tools': 'Docker Linux container · node:22-bookworm · npm + vault-packages',
        'check': RECIPES['package-lock.json'][2],
    },
    'Rust': {
        'tools': 'Docker Linux container · rust:1-bookworm · Cargo registry cache',
        'check': RECIPES['Cargo.lock'][2],
    },
    'Go': {
        'tools': 'Docker Linux container · golang:1.25-bookworm · Go module cache · root go.mod only',
        'check': 'go mod verify && go build -mod=readonly ./...',
    },
    'PlatformIO': {
        'tools': 'Docker Linux/amd64 · python:3.12-slim · platformio==6.1.18 · selected target',
        'check': 'pio run -j 2 -e <target>',
    },
}


def requirements(names, plan=None):
    """Return a deterministic list of offline-requirement records.

    Parameters
    ----------
    names:
        A finite iterable of repository-relative filenames.  Treated only as
        data; unknown/unsupported names are simply ignored.
    plan:
        Optional review plan (a mapping that may carry a ``targets`` list)
        used exactly as :func:`build_selection.choices` expects it.

    Returns
    -------
    list[dict]
        One ``{system, target, tools, check}`` record per supported
        ``(system, target)`` pair, deduplicated and sorted by
        ``(system, target)``.  ``[]`` when nothing supported is present.
    """
    if names is None:
        names = ()
    options = build_selection.choices(list(names), plan)
    seen = set()
    records = []
    for system, target in options:
        key = (system, target)
        if key in seen:
            continue
        seen.add(key)
        spec = _REQUIREMENTS[system]
        records.append({
            'system': system,
            'target': target,
            'tools': spec['tools'],
            'check': spec['check'],
        })
    records.sort(key=lambda rec: (rec['system'], rec['target']))
    return records


def selftest():
    """Exercise mixed and duplicate inputs; assert determinism and shape."""
    plan = {'targets': ['env-a', 'env b', 'env-b']}
    names = [
        'requirements.txt',             # Python (root)
        'services/x/requirements.txt',  # Python (nested, supported)
        'requirements.txt',             # duplicate of the root requirements.txt
        'web/package-lock.json',        # npm (nested, supported)
        'Cargo.lock',                   # Rust (root)
        'go.mod',                       # Go (root only)
        'services/api/go.mod',          # nested Go -> ignored
        'platformio.ini',               # enables PlatformIO for the plan
        'package.json',                 # bare package.json -> ignored
        'pyproject.toml',               # manual manifest -> ignored
        'README.md',                    # unknown -> ignored
        'env-a',                        # a stray name, not a manifest -> ignored
    ]

    first = requirements(names, plan)
    second = requirements(list(reversed(names)), plan)
    assert first == second, 'output is not deterministic'

    keys = [(r['system'], r['target']) for r in first]
    assert len(keys) == len(set(keys)), 'output is not deduplicated'
    assert keys == sorted(keys), 'output is not sorted'

    expected = [
        ('Go', 'go.mod'),
        ('PlatformIO', 'env-a'),
        ('PlatformIO', 'env-b'),
        ('Python', 'requirements.txt'),
        ('Python', 'services/x/requirements.txt'),
        ('Rust', 'Cargo.lock'),
        ('npm', 'web/package-lock.json'),
    ]
    assert keys == expected, (keys, expected)

    for record in first:
        assert set(record) == {'system', 'target', 'tools', 'check'}
        for value in record.values():
            assert isinstance(value, str) and value

    # Unsupported / empty inputs yield an empty list.
    assert requirements([], None) == []
    assert requirements(['package.json', 'pyproject.toml', 'README.md'], None) == []
    assert requirements(['services/api/go.mod'], None) == []
    assert requirements(None) == []

    print(json.dumps(first, indent=2, ensure_ascii=False))
    return first


if __name__ == '__main__':
    selftest()