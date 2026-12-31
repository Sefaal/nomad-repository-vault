import sqlite3
import unittest

from scripts import vault_readiness as vr


GOOD = 'Detected PlatformIO · GitHub · 1440 release files verified · 0 pending · 0 unsupported'
PENDING = 'Detected PlatformIO · GitHub · 1440 release files verified · 5 pending · 0 unsupported'
UNSUPPORTED = 'Detected PlatformIO · GitHub · 3 release files verified · 0 pending · 2 unsupported'
FAILED = ('Detected PlatformIO · GitHub · 3 release files verified · 0 pending · '
          '2 unsupported · 1 download or checksum failures')
INCOMPLETE = 'incomplete · 3 ZIPs outstanding · GitHub · 5 pending · 2 unsupported'
SCAN = 'Dependency scan pending'
SOURCE = 'No recognized build manifest'
SOURCE_PENDING = ('No recognized build manifest · GitHub · 2 release files verified · '
                  '1 pending · 0 unsupported')
NO_SEP = 'Detected PlatformIO'


def row(coverage='', last='2026-01-01T00:00:00Z', **kw):
    base = {'id': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'last': last, 'coverage': coverage,
            'arduino': '', 'packages': '', 'status': 'Idle'}
    base.update(kw)
    return base


class VaultReadinessTest(unittest.TestCase):
    # --- the seven precedence branches -------------------------------------
    def test_busy_wins_and_suppresses_evidence(self):
        info = vr.assess(row(GOOD), busy=True)
        self.assertEqual(info['state'], 'busy')
        self.assertEqual(info['label'], 'In progress')
        self.assertEqual(info['dependency'], '')
        self.assertEqual(info['hint'], '')
        self.assertEqual(info['release'], '')
        self.assertEqual(info['pending'], 0)

    def test_unsaved(self):
        info = vr.assess(row('anything', last=''))
        self.assertEqual(info['state'], 'unsaved')
        self.assertEqual(info['label'], 'Awaiting sync')
        self.assertEqual(info['pending'], 0)

    def test_blocked_by_dependency(self):
        info = vr.assess(row(INCOMPLETE))
        self.assertEqual(info['state'], 'blocked')
        self.assertEqual(info['dependency'], 'Incomplete')

    def test_scan_needed(self):
        info = vr.assess(row(SCAN))
        self.assertEqual(info['state'], 'scan')
        self.assertEqual(info['dependency'], 'Scan needed')

    def test_releases_pending(self):
        info = vr.assess(row(PENDING))
        self.assertEqual(info['state'], 'releases')
        self.assertEqual(info['pending'], 5)
        self.assertIn('5 pending', info['release'])

    def test_releases_unsupported(self):
        info = vr.assess(row(UNSUPPORTED))
        self.assertEqual(info['state'], 'releases')
        self.assertIn('2 unsupported', info['release'])

    def test_releases_failures(self):
        info = vr.assess(row(FAILED))
        self.assertEqual(info['state'], 'releases')
        self.assertIn('download failures', info['release'])

    def test_source_only(self):
        info = vr.assess(row(SOURCE))
        self.assertEqual(info['state'], 'source')
        self.assertEqual(info['dependency'], 'Source only')

    def test_review_default(self):
        info = vr.assess(row(GOOD))
        self.assertEqual(info['state'], 'review')
        self.assertEqual(info['label'], 'Needs review')
        self.assertEqual(info['pending'], 0)
    # --- precedence and edge cases ------------------------------------------
    def test_releases_outrank_source(self):
        self.assertEqual(vr.assess(row(SOURCE_PENDING))['state'], 'releases')

    def test_scan_outranks_releases(self):
        cov = ('Dependency scan pending · GitHub · 2 release files verified · '
               '3 pending · 0 unsupported')
        self.assertEqual(vr.assess(row(cov))['state'], 'scan')

    def test_blocked_outranks_releases(self):
        self.assertEqual(vr.assess(row(INCOMPLETE))['state'], 'blocked')

    def test_busy_outranks_unsaved(self):
        self.assertEqual(vr.assess(row('x', last=''), busy=True)['state'], 'busy')

    def test_pending_is_non_negative_int(self):
        for cov in (GOOD, PENDING, FAILED, NO_SEP, '', SCAN):
            info = vr.assess(row(cov))
            self.assertIsInstance(info['pending'], int)
            self.assertGreaterEqual(info['pending'], 0)

    def test_zero_release_files_is_not_an_issue(self):
        cov = 'Detected PlatformIO · GitHub · 0 release files verified · 0 pending · 0 unsupported'
        info = vr.assess(row(cov))
        self.assertEqual(info['state'], 'review')
        self.assertEqual(info['release'], 'None listed')
        self.assertEqual(info['pending'], 0)

    def test_no_separator_is_review_when_build_prepared(self):
        self.assertEqual(vr.assess(row(NO_SEP))['state'], 'review')

    def test_empty_coverage_is_scan(self):
        self.assertEqual(vr.assess(row(''))['state'], 'scan')

    def test_sqlite_row_support(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        rec = conn.execute(
            'SELECT 1 AS id, ? AS last, ? AS coverage, ? AS arduino, ? AS packages, '
            '? AS status', ('2026-01-01', GOOD, '', '', 'Idle')).fetchone()
        self.assertEqual(vr.assess(rec)['state'], 'review')
        self.assertEqual(vr.badge_html(rec),
                         '<span class="rv-readiness-badge vr vr-review" aria-label="Offline readiness · Needs review">Offline · Needs review</span>')
        self.assertNotIn('<form', vr.panel_html(rec, 'TOK'))

    # --- notes, badge and panel --------------------------------------------
    def test_gap_notes_review(self):
        notes = vr.gap_notes(row(GOOD))
        self.assertEqual(notes, ['Follow the ZIP guide and test your build offline '
                                 'on a separate computer.'])

    def test_gap_notes_blocked_excludes_release(self):
        notes = vr.gap_notes(row(INCOMPLETE))
        self.assertTrue(any('Recheck dependencies' in n for n in notes))
        self.assertTrue(any('ZIPs outstanding' in n for n in notes))

    def test_gap_notes_busy_and_unsaved(self):
        self.assertEqual(vr.gap_notes(row(GOOD), busy=True), ['Update in progress'])
        self.assertEqual(vr.gap_notes(row('x', last='')), ['No successful sync recorded'])

    def test_badge_escapes_and_marks_state(self):
        html = vr.badge_html(row(GOOD))
        self.assertIn('vr-review', html)
        self.assertIn('Needs review', html)

    def test_panel_contains_escaped_form(self):
        html = vr.panel_html(row(INCOMPLETE), 'tok""><script>')
        self.assertIn('action="/export"', html)
        self.assertIn('value="tok&quot;&quot;&gt;&lt;script&gt;"', html)
        self.assertIn('value="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"', html)
        self.assertNotIn(row(INCOMPLETE)['coverage'], html)

    def test_panel_never_leaks_raw_coverage(self):
        for cov in (INCOMPLETE, FAILED, SOURCE_PENDING):
            self.assertNotIn(cov, vr.panel_html(row(cov), 'tok'))

    def test_styles_is_css_string(self):
        self.assertIsInstance(vr.STYLES, str)
        for state in ('busy', 'unsaved', 'blocked', 'scan',
                      'releases', 'source', 'review'):
            self.assertIn('.vr-%s' % state, vr.STYLES)


if __name__ == '__main__':
    unittest.main()
