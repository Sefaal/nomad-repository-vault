"""Offline assistant: choose a goal before building.

This module provides a single pure function, :func:`decision`, that maps a
repository's readiness state (from :mod:`scripts.vault_readiness`) to a
goal-specific, beginner-friendly heading and next step.

It is standard-library only, performs no I/O, never mutates the row, and
never reuses untrusted text from the row or the assess result — only the
controlled ``state`` key is used to look up fixed, human-written strings.
"""

import sys
from pathlib import Path

# Ensure the project root is on the path so ``scripts.vault_readiness``
# resolves regardless of how this file is invoked.
_root = str(Path(__file__).resolve().parent.parent)
if _root not in sys.path:
    sys.path.insert(0, _root)

from scripts.vault_readiness import assess

_VALID_GOALS = frozenset({'use', 'preserve', 'build'})

# ---------------------------------------------------------------------------
# Fixed, beginner-friendly text for every (state, goal) combination.
# busy and unsaved are goal-independent (they take precedence for every goal).
# ---------------------------------------------------------------------------
_TABLE = {
    'busy': {
        'heading': 'In progress',
        'next_step': 'Wait for the current update to finish, then try again.',
    },
    'unsaved': {
        'heading': 'Awaiting sync',
        'next_step': 'Complete the first download to save this repository.',
    },
    'blocked': {
        'use': {
            'heading': 'Dependencies incomplete',
            'next_step': 'Fix the missing or broken dependencies before checking which releases are available.',
        },
        'preserve': {
            'heading': 'Dependencies incomplete',
            'next_step': 'Fix the missing or broken dependencies. Keep the saved source and verify a restore separately.',
        },
        'build': {
            'heading': 'Dependencies incomplete',
            'next_step': 'Fix the missing or broken dependencies before preparing a build.',
        },
    },
    'scan': {
        'use': {
            'heading': 'Scan needed',
            'next_step': 'Complete the dependency scan before checking which releases are available.',
        },
        'preserve': {
            'heading': 'Scan needed',
            'next_step': 'Complete the dependency scan. Keep the saved source and verify a restore separately.',
        },
        'build': {
            'heading': 'Scan needed',
            'next_step': 'Complete the dependency scan before preparing a build.',
        },
    },
    'releases': {
        'use': {
            'heading': 'Releases need attention',
            'next_step': 'Some releases are pending, unsupported, or failed. Check which ones are ready to download and use.',
        },
        'preserve': {
            'heading': 'Releases need attention',
            'next_step': 'Keep the saved source. Verify a separate recovery backup.',
        },
        'build': {
            'heading': 'Releases need attention',
            'next_step': 'Some releases are pending or failed. You can start reviewing the build, but finish the releases first.',
        },
    },
    'source': {
        'use': {
            'heading': 'Source only',
            'next_step': 'No compatible releases are listed. You can read the saved source, but there is no download to use.',
        },
        'preserve': {
            'heading': 'Source only',
            'next_step': 'Keep the saved source. Verify a separate recovery backup.',
        },
        'build': {
            'heading': 'Source only',
            'next_step': 'No recognized build manifest was found. Add a build file before preparing a build.',
        },
    },
    'review': {
        'use': {
            'heading': 'Ready to check',
            'next_step': 'Releases are listed and look complete. Check which ones are compatible with your needs.',
        },
        'preserve': {
            'heading': 'Ready to check',
            'next_step': 'Keep the saved source. Verify a separate recovery backup after exporting.',
        },
        'build': {
            'heading': 'Ready to review',
            'next_step': 'Everything looks structurally complete. Try a build offline before relying on it. This is not proof it works.',
        },
    },
}

# can_prepare is True ONLY for a build goal in state review or releases.
# It means "review can proceed" — never proof of a working build.
_CAN_PREPARE = frozenset({('build', 'review'), ('build', 'releases')})


def decision(row, goal, busy=False):
    """Return a goal-specific readiness decision for a repository row.

    Parameters
    ----------
    row : dict or sqlite3.Row
        A repository row with at least ``last`` and ``coverage`` keys.
        The row is never mutated.
    goal : str
        One of ``'use'``, ``'preserve'``, or ``'build'``.
    busy : bool, optional
        True when an update/sync is currently running.

    Returns
    -------
    dict
        Keys: ``goal``, ``state``, ``heading``, ``next_step``,
        ``can_prepare``.

    Raises
    ------
    ValueError
        If *goal* is not one of the accepted values.
    """
    if goal not in _VALID_GOALS:
        raise ValueError(
            "goal must be 'use', 'preserve', or 'build', got %r" % (goal,)
        )

    info = assess(row, busy=busy)
    state = info['state']

    if state in ('busy', 'unsaved'):
        # Busy and unsaved take precedence for every goal.
        text = _TABLE[state]
        heading = text['heading']
        next_step = text['next_step']
    else:
        text = _TABLE[state][goal]
        heading = text['heading']
        next_step = text['next_step']

    can_prepare = (goal, state) in _CAN_PREPARE

    return {
        'goal': goal,
        'state': state,
        'heading': heading,
        'next_step': next_step,
        'can_prepare': can_prepare,
    }


# ---------------------------------------------------------------------------
# Inline exercises: every state x every goal, plus invalid-goal check.
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    _GOOD = ('Detected PlatformIO · GitHub · 1440 release files verified · '
             '0 pending · 0 unsupported')
    _PENDING = ('Detected PlatformIO · GitHub · 1440 release files verified · '
                '5 pending · 0 unsupported')
    _INCOMPLETE = ('incomplete · 3 ZIPs outstanding · GitHub · 5 pending · '
                   '2 unsupported')
    _SCAN = 'Dependency scan pending'
    _SOURCE = 'No recognized build manifest'

    def _row(coverage='', last='2026-01-01T00:00:00Z', **kw):
        base = {'id': 'a' * 32, 'last': last, 'coverage': coverage,
                'arduino': '', 'packages': '', 'status': 'Idle'}
        base.update(kw)
        return base

    cases = [
        # (row, goal, busy, expected_state, expected_can_prepare)
        (_row(_GOOD),      'use',      False, 'review',   False),
        (_row(_GOOD),      'preserve', False, 'review',   False),
        (_row(_GOOD),      'build',    False, 'review',   True),
        (_row(_PENDING),   'use',      False, 'releases', False),
        (_row(_PENDING),   'preserve', False, 'releases', False),
        (_row(_PENDING),   'build',    False, 'releases', True),
        (_row(_INCOMPLETE),'use',      False, 'blocked',  False),
        (_row(_INCOMPLETE),'preserve', False, 'blocked',  False),
        (_row(_INCOMPLETE),'build',    False, 'blocked',  False),
        (_row(_SCAN),      'use',      False, 'scan',     False),
        (_row(_SCAN),      'preserve', False, 'scan',     False),
        (_row(_SCAN),      'build',    False, 'scan',     False),
        (_row(_SOURCE),    'use',      False, 'source',   False),
        (_row(_SOURCE),    'preserve', False, 'source',   False),
        (_row(_SOURCE),    'build',    False, 'source',   False),
        (_row('x'),         'use',      True,  'busy',     False),
        (_row('x'),         'preserve', True,  'busy',     False),
        (_row('x'),         'build',    True,  'busy',     False),
        (_row('x', last=''),'use',     False,  'unsaved',  False),
        (_row('x', last=''),'preserve',False,  'unsaved',  False),
        (_row('x', last=''),'build',   False,  'unsaved',  False),
    ]

    _KEYS = frozenset({'goal', 'state', 'heading', 'next_step', 'can_prepare'})

    for i, (rw, gl, bu, exp_state, exp_cp) in enumerate(cases):
        result = decision(rw, gl, busy=bu)
        assert result['goal'] == gl, \
            'case %d: goal mismatch' % i
        assert result['state'] == exp_state, \
            'case %d: state %r != %r' % (i, result['state'], exp_state)
        assert result['can_prepare'] is exp_cp, \
            'case %d: can_prepare mismatch' % i
        assert result['heading'], \
            'case %d: heading is empty' % i
        assert result['next_step'], \
            'case %d: next_step is empty' % i
        assert frozenset(result) == _KEYS, \
            'case %d: unexpected keys %r' % (i, sorted(result))

    # Invalid goal must raise ValueError.
    try:
        decision(_row(_GOOD), 'invalid')
        raise AssertionError('invalid goal did not raise ValueError')
    except ValueError:
        pass

    print('All %d inline exercises passed.' % len(cases))