#!/usr/bin/env python3
"""Behaviour and hostile-input tests for the seven offline-assistant helpers.

One dedicated test class per module, plus a structural HTML-safety suite for
the rendered view:

1.  ``scripts.offline_assistant``       -> ``decision``
2.  ``scripts.assistant_requirements``  -> ``requirements``
3.  ``scripts.assistant_steps``         -> ``steps``
4.  ``scripts.assistant_platforms``     -> ``platform_steps``
5.  ``scripts.assistant_reports``       -> ``report_help``
6.  ``scripts.assistant_help``          -> ``troubleshooting``
7.  ``scripts.assistant_view``          -> ``assistant_html`` (and ``_esc``)

Standard-library only (``unittest`` + ``html.parser``); no network, subprocess,
or filesystem effects.  Run with::

    python3 -B -m unittest discover -s tests -p 'test_offline_assistant.py' -v
"""
import os
import sys
import unittest
from html.parser import HTMLParser

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from scripts.offline_assistant import decision
from scripts.assistant_requirements import requirements
from scripts.assistant_steps import steps
from scripts.assistant_platforms import platform_steps
from scripts.assistant_reports import report_help
from scripts.assistant_help import troubleshooting
from scripts.assistant_view import assistant_html, _esc, _MAX_TARGETS

# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #


def _row(**overrides):
    """A well-formed assistant row covering every field the helpers may read."""
    row = {
        'id': 'a' * 32,
        'last': '2026-01-01T00:00:00Z',
        'coverage': 'Detected PlatformIO · GitHub · 1440 release files verified'
                    ' · 0 pending · 0 unsupported',
        'arduino': '',
        'packages': '',
        'status': 'Idle',
    }
    row.update(overrides)
    return row


# (coverage, expected decision() state) pairs -- each verified against assess().
STATE_COVERAGES = [
    ('Detected PlatformIO · GitHub · 1440 release files verified'
     ' · 0 pending · 0 unsupported', 'review'),
    ('Detected PlatformIO · GitHub · 1440 release files verified'
     ' · 5 pending · 0 unsupported', 'releases'),
    ('incomplete · 3 ZIPs outstanding · GitHub · 5 pending · 2 unsupported',
     'blocked'),
    ('Dependency scan pending', 'scan'),
    ('No recognized build manifest', 'source'),
]
GOOD_COVERAGE = STATE_COVERAGES[0][0]
PENDING_COVERAGE = STATE_COVERAGES[1][0]
GOALS = ('use', 'preserve', 'build')


# --------------------------------------------------------------------------- #
# 1. offline_assistant.decision
# --------------------------------------------------------------------------- #
class TestDecision(unittest.TestCase):
    def test_state_matrix(self):
        for coverage, expected in STATE_COVERAGES:
            for goal in GOALS:
                d = decision(_row(coverage=coverage), goal)
                self.assertEqual(d['state'], expected, (coverage, goal))
                self.assertEqual(d['goal'], goal)

    def test_unsaved_state(self):
        for goal in GOALS:
            d = decision(_row(coverage='whatever', last=''), goal)
            self.assertEqual(d['state'], 'unsaved')
            self.assertEqual(d['goal'], goal)

    def test_busy_override(self):
        for goal in GOALS:
            d = decision(_row(coverage=GOOD_COVERAGE), goal, busy=True)
            self.assertEqual(d['state'], 'busy')

    def test_exact_key_set_and_types(self):
        d = decision(_row(coverage=GOOD_COVERAGE), 'build')
        self.assertEqual(set(d),
                         {'goal', 'state', 'heading', 'next_step', 'can_prepare'})
        for key in ('goal', 'state', 'heading', 'next_step'):
            self.assertIsInstance(d[key], str)
            self.assertTrue(d[key])
        self.assertIsInstance(d['can_prepare'], bool)

    def test_can_prepare_only_build_review_and_releases(self):
        self.assertIs(decision(_row(coverage=GOOD_COVERAGE), 'build')['can_prepare'], True)
        self.assertIs(decision(_row(coverage=PENDING_COVERAGE), 'build')['can_prepare'], True)
        # blocked / scan / source never prepare under any goal
        for coverage, _state in STATE_COVERAGES[2:]:
            for goal in GOALS:
                self.assertIs(decision(_row(coverage=coverage), goal)['can_prepare'], False)
        # non-build goals never prepare, even in the two "good" states
        for goal in ('use', 'preserve'):
            self.assertIs(decision(_row(coverage=GOOD_COVERAGE), goal)['can_prepare'], False)
            self.assertIs(decision(_row(coverage=PENDING_COVERAGE), goal)['can_prepare'], False)
        # unsaved and busy never prepare
        self.assertIs(decision(_row(coverage=GOOD_COVERAGE, last=''), 'build')['can_prepare'], False)
        self.assertIs(decision(_row(coverage=GOOD_COVERAGE), 'build', busy=True)['can_prepare'], False)

    def test_next_step_distinct_per_goal(self):
        ns = {g: decision(_row(coverage=GOOD_COVERAGE), g)['next_step'] for g in GOALS}
        self.assertEqual(len(set(ns.values())), len(GOALS))

    def test_invalid_goal_raises_valueerror(self):
        for bad in ('review', 'BUILD', 'Build', '', ' ', 123, None):
            with self.assertRaises(ValueError):
                decision(_row(coverage=GOOD_COVERAGE), bad)


# --------------------------------------------------------------------------- #
# 2. assistant_requirements.requirements
# --------------------------------------------------------------------------- #
class TestRequirements(unittest.TestCase):
    KNOWN = {
        'requirements.txt': 'Python',
        'package-lock.json': 'npm',
        'Cargo.lock': 'Rust',
        'go.mod': 'Go',
    }

    def test_known_systems(self):
        for name, system in self.KNOWN.items():
            records = requirements([name])
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]['system'], system)
            self.assertEqual(records[0]['target'], name)

    def test_platformio_requires_plan_targets(self):
        # platformio.ini alone does not yield a target (no plan supplied).
        self.assertEqual(requirements(['platformio.ini']), [])
        records = requirements(['platformio.ini'], plan={'targets': ['env-a', 'env-b']})
        self.assertEqual([(r['system'], r['target']) for r in records],
                         [('PlatformIO', 'env-a'), ('PlatformIO', 'env-b')])

    def test_unsupported_names_dropped(self):
        names = ['Cargo.toml', 'package.json', 'pyproject.toml', 'go.sum',
                 'requirements-dev.txt', 'README.md']
        self.assertEqual(requirements(names), [])

    def test_empty_and_none(self):
        self.assertEqual(requirements(None), [])
        self.assertEqual(requirements([]), [])

    def test_dedup(self):
        records = requirements(['requirements.txt'] * 5)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['system'], 'Python')

    def test_sorted_and_deterministic(self):
        mixed = ['go.mod', 'requirements.txt', 'package-lock.json', 'Cargo.lock']
        keys = [(r['system'], r['target']) for r in requirements(mixed)]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(requirements(mixed), requirements(list(reversed(mixed))))

    def test_record_shape(self):
        for record in requirements(['requirements.txt', 'package-lock.json', 'go.mod']):
            self.assertEqual(set(record), {'system', 'target', 'tools', 'check'})
            for value in record.values():
                self.assertIsInstance(value, str)
                self.assertTrue(value)

    def test_noniterable_raises_typeerror(self):
        with self.assertRaises(TypeError):
            requirements(42)

    def test_nonstring_items_raise(self):
        with self.assertRaises((TypeError, AttributeError)):
            requirements([1, 2, None])



# --------------------------------------------------------------------------- #
# 3. assistant_steps.steps
# --------------------------------------------------------------------------- #
class TestSteps(unittest.TestCase):
    def test_shape_default_and_no_selection(self):
        for value in (steps(), steps(False), steps(has_selection=False)):
            self.assertEqual(len(value), 8)
            for item in value:
                self.assertIsInstance(item, tuple)
                self.assertEqual(len(item), 2)
                self.assertIsInstance(item[0], str)
                self.assertTrue(item[0])
                self.assertIsInstance(item[1], str)
                self.assertTrue(item[1])

    def test_titles_unique(self):
        titles = [item[0] for item in steps()]
        self.assertEqual(len(titles), len(set(titles)))

    def test_variants_differ_and_are_stable(self):
        selected = steps(has_selection=True)
        unselected = steps(has_selection=False)
        self.assertEqual(len(selected), 8)
        self.assertEqual(len(unselected), 8)
        self.assertNotEqual(selected, unselected)
        # deterministic, and the positional form matches the keyword form
        self.assertEqual(steps(True), steps(has_selection=True))
        self.assertEqual(steps(), steps(False))


# --------------------------------------------------------------------------- #
# 4. assistant_platforms.platform_steps
# --------------------------------------------------------------------------- #
class TestPlatformSteps(unittest.TestCase):
    def test_known_platforms_have_eleven_steps(self):
        for name in ('linux', 'windows', 'Linux', 'WINDOWS'):
            out = platform_steps(name)
            self.assertEqual(len(out), 11, name)
            self.assertTrue(all(isinstance(s, str) and s for s in out), name)

    def test_unknown_and_blank_fall_back_to_nine(self):
        for name in ('freebsd', 'unknown-os', '', None):
            out = platform_steps(name)
            self.assertEqual(len(out), 9, repr(name))
            self.assertTrue(all(isinstance(s, str) and s for s in out), repr(name))

    def test_case_insensitive(self):
        self.assertEqual(platform_steps('Linux'), platform_steps('linux'))
        self.assertEqual(platform_steps('WINDOWS'), platform_steps('windows'))

    def test_linux_differs_from_windows(self):
        self.assertNotEqual(platform_steps('linux'), platform_steps('windows'))

    def test_steps_unique_within_platform(self):
        for name in ('linux', 'windows', 'freebsd'):
            out = platform_steps(name)
            self.assertEqual(len(out), len(set(out)), name)


# --------------------------------------------------------------------------- #
# 5. assistant_reports.report_help
# --------------------------------------------------------------------------- #
class TestReportHelp(unittest.TestCase):
    def test_shape(self):
        out = report_help()
        self.assertIsInstance(out, list)
        self.assertGreaterEqual(len(out), 5)
        for item in out:
            self.assertIsInstance(item, tuple)
            self.assertEqual(len(item), 2)
            self.assertIsInstance(item[0], str)
            self.assertTrue(item[0])
            self.assertIsInstance(item[1], str)
            self.assertTrue(item[1])

    def test_titles_unique_and_deterministic(self):
        titles = [item[0] for item in report_help()]
        self.assertEqual(len(titles), len(set(titles)))
        self.assertEqual(report_help(), report_help())


# --------------------------------------------------------------------------- #
# 6. assistant_help.troubleshooting
# --------------------------------------------------------------------------- #
class TestTroubleshooting(unittest.TestCase):
    def test_shape(self):
        out = troubleshooting()
        self.assertIsInstance(out, list)
        self.assertGreaterEqual(len(out), 5)
        for item in out:
            self.assertIsInstance(item, tuple)
            self.assertEqual(len(item), 2)
            self.assertIsInstance(item[0], str)
            self.assertTrue(item[0])
            self.assertIsInstance(item[1], str)
            self.assertTrue(item[1])

    def test_headings_unique_and_deterministic(self):
        headings = [item[0] for item in troubleshooting()]
        self.assertEqual(len(headings), len(set(headings)))
        self.assertEqual(troubleshooting(), troubleshooting())



# --------------------------------------------------------------------------- #
# 7. assistant_view.assistant_html -- structural HTML safety (stdlib parser)
# --------------------------------------------------------------------------- #
ALLOWED_TAGS = {
    'section', 'details', 'summary', 'span', 'p', 'div', 'h4',
    'ol', 'ul', 'li', 'b', 'code',
}
ALLOWED_ATTRS = {'aria-label', 'class'}
# tags/attributes that must never appear in the rendered guidance widget.
BANNED = {
    'script', 'style', 'iframe', 'form', 'svg', 'object', 'embed',
    'link', 'meta', 'base', 'button', 'input', 'textarea', 'select', 'a',
}


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = set()
        self.attrs = set()
        self.banned_tags = set()
        self.banned_attrs = set()

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        if tag in BANNED:
            self.banned_tags.add(tag)
        for name, _value in (attrs or []):
            self.attrs.add(name)
            if name in BANNED or name.startswith('on'):
                self.banned_attrs.add(name)


def _collect(html):
    parser = _Collector()
    parser.feed(html)
    parser.close()
    return parser


class TestAssistantHtml(unittest.TestCase):
    def _render(self, **kwargs):
        return assistant_html(_row(), ['requirements.txt', 'go.mod'], **kwargs)

    def test_structural_whitelist(self):
        parser = _collect(self._render())
        self.assertTrue(parser.tags)
        self.assertTrue(parser.tags <= ALLOWED_TAGS, parser.tags - ALLOWED_TAGS)
        self.assertTrue(parser.attrs <= ALLOWED_ATTRS, parser.attrs - ALLOWED_ATTRS)
        self.assertFalse(parser.banned_tags, parser.banned_tags)
        self.assertFalse(parser.banned_attrs, parser.banned_attrs)

    def test_hostile_input_does_not_emit_dangerous_markup(self):
        html = self._render().lower()
        for needle in ('<script', '<iframe', '<form', '<svg', '<object',
                       'javascript:', 'vbscript:', ' onerror=', ' onclick=',
                       ' onsubmit=', ' onmouseover='):
            self.assertNotIn(needle, html)

    def test_busy_state_is_minimal_and_clean(self):
        names = ['requirements.txt']
        full = assistant_html(_row(), names, busy=False)
        busy = assistant_html(_row(), names, busy=True)
        parser = _collect(busy)
        self.assertTrue(parser.tags <= ALLOWED_TAGS, parser.tags - ALLOWED_TAGS)
        self.assertTrue(parser.attrs <= ALLOWED_ATTRS, parser.attrs - ALLOWED_ATTRS)
        self.assertFalse(parser.banned_tags, parser.banned_tags)
        self.assertFalse(parser.banned_attrs, parser.banned_attrs)
        # busy renders the minimal guidance, not the full body
        self.assertLess(len(busy), len(full))

    def test_target_truncation_at_max(self):
        names = ['%s/requirements.txt' % chr(ord('a') + i) for i in range(_MAX_TARGETS + 5)]
        html = assistant_html(_row(), names)
        self.assertIn('a/requirements.txt', html)      # index 0  -> shown
        self.assertIn('t/requirements.txt', html)      # index 19 -> shown
        self.assertNotIn('u/requirements.txt', html)   # index 20 -> truncated
        self.assertNotIn(names[-1], html)              # index 24 -> truncated

    def test_plan_passthrough_does_not_break_safety(self):
        html = assistant_html(_row(), ['platformio.ini'], plan={'targets': ['env-a']})
        parser = _collect(html)
        self.assertTrue(parser.tags <= ALLOWED_TAGS, parser.tags - ALLOWED_TAGS)
        self.assertTrue(parser.attrs <= ALLOWED_ATTRS, parser.attrs - ALLOWED_ATTRS)
        self.assertFalse(parser.banned_tags, parser.banned_tags)
        self.assertFalse(parser.banned_attrs, parser.banned_attrs)



# --------------------------------------------------------------------------- #
# Escaping helpers -- the last line of defence for hostile field values
# --------------------------------------------------------------------------- #
class TestEscaping(unittest.TestCase):
    def test_esc_quotes_and_angle_brackets(self):
        self.assertEqual(_esc('<a>&"b"'), '&lt;a&gt;&amp;&quot;b&quot;')
        self.assertEqual(_esc('<x>'), '&lt;x&gt;')
        self.assertEqual(_esc('a"b'), 'a&quot;b')

    def test_esc_none_and_numbers(self):
        self.assertEqual(_esc(None), '')
        self.assertEqual(_esc(5), '5')
        self.assertEqual(_esc(0), '0')
        self.assertEqual(_esc(''), '')

    def test_esc_never_leaves_raw_angle_brackets(self):
        for value in ('<script>', '<svg/onload=alert(1)>', 'a><b', '</div><p>x'):
            self.assertNotIn('<', _esc(value))
            self.assertNotIn('>', _esc(value))

    def test_esc_identity_on_safe_text(self):
        self.assertEqual(_esc('plain text 123'), 'plain text 123')
        self.assertEqual(_esc('a-b_c / 1.2'), 'a-b_c / 1.2')


if __name__ == '__main__':
    unittest.main(verbosity=2)
