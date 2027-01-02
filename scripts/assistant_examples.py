#!/usr/bin/env python3
"""Fabricated offline-assistant examples (developer-only preview data).

This module is a pure, standard-library-only data source for demonstrating the
offline build assistant (:mod:`scripts.assistant_view`). It exposes a single
function::

    examples() -> list[dict]

that returns a **fresh** list of six example dicts, one per readiness state
plus one invented unsupported-build case. Every dict carries exactly these
keys:

* ``title``         -- a short, human-readable label for the example;
* ``row``           -- a deep-copied fabricated repository row, in the same
                        shape the readiness helpers consume (see
                        :data:`scripts.preview_readiness.ROWS`);
* ``names``         -- a fresh list of repository-relative filenames that the
                        assistant treats purely as data when it derives the
                        supported-target list;
* ``busy``          -- the ``busy`` flag to pass to ``assistant_html``;
* ``has_selection`` -- the ``has_selection`` flag (always ``False`` here).

Five of the rows are copied verbatim from
:data:`scripts.preview_readiness.ROWS` (saved-with-pending-releases, incomplete
dependencies, source only, busy and unsaved). The sixth is an additional,
invented "unsupported build" example whose only build files are a C/C++
``CMakeLists.txt`` / ``Makefile`` pair -- build systems Vault does not prepare
offline, so the assistant correctly reports no supported target list.

``names`` is matched to the actual sample manifest where one exists
(``Cargo.toml`` and ``Cargo.lock`` for the Rust rows, ``requirements.txt`` for the Python row) and
left empty for the rows with no recognised manifest.

Each returned row can be passed straight to
:func:`scripts.assistant_view.assistant_html`::

    html = assistant_html(example['row'], example['names'],
                          busy=example['busy'],
                          has_selection=example['has_selection'])

The module performs no I/O, renders no HTML, makes no network calls and has no
side effects. :func:`examples` returns *new* objects on every call: mutating a
returned row, its ``names`` list, or ``examples`` itself never changes the
module-level :data:`preview_readiness.ROWS` or any future call's result.
"""
import sys
from pathlib import Path

# Ensure the project root is importable regardless of how this file is invoked
# (``scripts.vault_readiness`` / ``scripts.preview_readiness`` must resolve).
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import scripts.preview_readiness as _preview  # noqa: E402

__all__ = ['examples']

# The five fabricated rows from the readiness preview, in the same order the
# preview documents them. ``_SIXTH`` is the additional invented unsupported-build
# example (C/C++ + CMake, a build system the offline assistant does not support).
_ROWS = tuple(_preview.ROWS)

_SIXTH = dict(
    id='beefdeadcafe4321beefdeadcafe4321',
    url='https://github.com/sample-org/signal-mux',
    last='20261020T110000Z',
    status='Synced',
    coverage='No recognized build manifest',
    arduino='', packages='',
    size=3 * 1048576,
    busy=False,
    indexed=None,
    expanded=False,
)

_ALL_ROWS = _ROWS + (_SIXTH,)

# One short title per example, index-aligned with ``_ALL_ROWS``.
_TITLES = (
    'Rust workspace, saved with pending releases',
    'Python service, incomplete dependencies',
    'Source only, no recognised build manifest',
    'Rust workspace, update in progress',
    'Queued, never saved',
    'Unsupported build, C/C++ with CMake',
)

# Repository file lists, index-aligned with ``_ALL_ROWS``. Matched to the
# actual sample manifest where one exists and left empty where none does; the
# unsupported-build example names a real-but-unsupported C/C++ build.
_NAMES = (
    ['Cargo.toml', 'Cargo.lock'],
    ['requirements.txt'],
    [],
    ['Cargo.toml', 'Cargo.lock'],
    [],
    ['CMakeLists.txt', 'Makefile', 'README.md'],
)


def examples():
    """Return a fresh list of the six fabricated offline-assistant examples.

    Every element is a brand-new dict (a shallow copy of the stored row plus
    fresh ``names`` / ``busy`` / ``has_selection`` / ``title`` values), so a
    caller can mutate any returned row without affecting
    :data:`scripts.preview_readiness.ROWS` or any later call to this function.
    ``has_selection`` is always ``False``.

    Each element can be handed directly to
    :func:`scripts.assistant_view.assistant_html` as::

        assistant_html(example['row'], example['names'],
                       busy=example['busy'],
                       has_selection=example['has_selection'])
    """
    out = []
    for title, row, names in zip(_TITLES, _ALL_ROWS, _NAMES):
        out.append({
            'title': title,
            'row': dict(row),
            'names': list(names),
            'busy': bool(row.get('busy')),
            'has_selection': False,
        })
    return out
