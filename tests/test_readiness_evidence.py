"""Readiness-state matrix evidence for ``scripts/vault_readiness.assess``.

These tests drive the real classifier (``progress.readiness``) with plain
``dict`` rows and one in-memory ``sqlite3.Row`` -- no mocks, no filesystem,
subprocess, clock or network access.

The invariants under test:
  * a saved sync / cached dependency / release / backup / sample build never
    proves an offline build or recovery, so no state may read as a pass;
  * a good release list never masks a real dependency failure (blocked/scan),
    and release evidence never upgrades the result past a review state.
"""
import re
import sqlite3
import unittest

from scripts import vault_readiness as vr
from progress import readiness as progress_readiness

# Exact separator used by vault_readiness._release_split().
SEP = ' · GitHub · '

# Release-suffix fixtures (drive the release parser, not the classifier).
GOOD_REL = '5 release files verified · 0 pending · 0 unsupported'
ZERO_REL = '0 release files verified · 0 pending · 0 unsupported'
PEND_REL = '0 release files verified · 4 pending · 0 unsupported'
UNSUP_REL = '2 release files verified · 0 pending · 3 unsupported'
FAILED_REL = '1 release files verified · 0 pending · 1 unsupported · 1 download or checksum failures'


def row(coverage='', arduino='', packages='', last='2026-01-01T00:00:00Z'):
    return {'id': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'last': last, 'coverage': coverage,
            'arduino': arduino, 'packages': packages}


class ReadinessStatesTest(unittest.TestCase):
    # --- the seven precedence branches -------------------------------------
    def test_busy_overrides_old_data(self):
        r = row(coverage='incomplete' + SEP + '5 pending', arduino='3 ZIPs outstanding')
        info = vr.assess(r, busy=True)
        self.assertEqual(info['state'], 'busy')
        self.assertEqual(info['label'], 'In progress')
        self.assertEqual(info['dependency'], '')
        self.assertEqual(info['hint'], '')
        self.assertEqual(info['release'], '')
        self.assertEqual(info['pending'], 0)
        # the same row, not busy, is a real failure -- busy truly masks it
        self.assertEqual(vr.assess(r)['state'], 'blocked')

    def test_unsaved(self):
        r = row(coverage='incomplete' + SEP + '5 pending', last=None)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'unsaved')
        self.assertEqual(info['label'], 'Awaiting sync')
        self.assertEqual(info['release'], '')
        self.assertEqual(info['pending'], 0)

    def test_scan_needed(self):
        r = row(coverage='Dependency scan pending')
        info = vr.assess(r)
        self.assertEqual(info['state'], 'scan')
        self.assertEqual(info['dependency'], 'Scan needed')
        self.assertEqual(info['hint'], 'Open Offline build to check dependencies.')
        self.assertEqual(info['release'], 'Unknown')

    def test_storage_limit(self):
        r = row(coverage='Detected PlatformIO', packages='npm install hit the storage limit')
        info = vr.assess(r)
        self.assertEqual(info['state'], 'blocked')
        self.assertEqual(info['dependency'], 'Incomplete')
        self.assertEqual(info['hint'], 'Check available space and storage limits before retrying.')

    def test_source_only(self):
        r = row(coverage='No recognized build manifest')
        info = vr.assess(r)
        self.assertEqual(info['state'], 'source')
        self.assertEqual(info['dependency'], 'Source only')
        self.assertEqual(info['release'], 'Unknown')
        self.assertEqual(info['pending'], 0)

    def test_outstanding_rust_count(self):
        r = row(coverage='Detected Rust', arduino='2 ZIPs outstanding')
        self.assertEqual(vr.assess(r)['state'], 'blocked')
        self.assertEqual(vr.assess(r)['dependency'], 'Incomplete')

    def test_outstanding_python_count(self):
        r = row(coverage='Detected PlatformIO', packages='3 outstanding')
        info = vr.assess(r)
        self.assertEqual(info['state'], 'blocked')
        self.assertEqual(info['dependency'], 'Incomplete')

    def test_zero_outstanding_is_not_blocking(self):
        # "0 outstanding" must not read as a failure (counter regex needs >= 1)
        r = row(coverage='Detected Rust', arduino='0 ZIPs outstanding')
        self.assertEqual(vr.assess(r)['state'], 'review')


class ReleaseEvidenceTest(unittest.TestCase):
    # --- the release-suffix parser -----------------------------------------
    def test_positive_release_verification(self):
        r = row(coverage='Detected PlatformIO' + SEP + GOOD_REL)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'review')
        self.assertEqual(info['release'], 'Listed files verified')
        self.assertEqual(info['pending'], 0)

    def test_zero_release_files(self):
        r = row(coverage='Detected PlatformIO' + SEP + ZERO_REL)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'review')
        self.assertEqual(info['release'], 'None listed')
        self.assertEqual(info['pending'], 0)

    def test_missing_release_data(self):
        r = row(coverage='Detected PlatformIO')
        info = vr.assess(r)
        self.assertEqual(info['release'], 'Unknown')
        self.assertEqual(info['pending'], 0)

    def test_unsupported_files(self):
        r = row(coverage='Detected PlatformIO' + SEP + UNSUP_REL)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'releases')
        self.assertEqual(info['release'], '3 unsupported')
        self.assertEqual(info['pending'], 0)

    def test_pending_counts(self):
        r = row(coverage='Detected PlatformIO' + SEP + PEND_REL)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'releases')
        self.assertEqual(info['release'], '4 pending')
        self.assertEqual(info['pending'], 4)

    def test_download_failures(self):
        r = row(coverage='Detected PlatformIO' + SEP + FAILED_REL)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'releases')
        self.assertIn('1 unsupported', info['release'])
        self.assertIn('download failures', info['release'])

    def test_malformed_suffix(self):
        r = row(coverage='Detected PlatformIO' + SEP + '(counter format broken)')
        info = vr.assess(r)
        self.assertEqual(info['release'], 'Unknown')
        self.assertEqual(info['pending'], 0)
        self.assertEqual(info['state'], 'review')

    # --- edge cases: batch-break / malformed / duplicate / oversized / missing ---
    def test_legitimate_counters_with_batch_break_suffix(self):
        # A real check stopped at a batch time limit still reports its valid
        # counters plus the trailing "Scheduled batch break" note.
        r = row(coverage=('Detected PlatformIO' + SEP
              + '4 release files verified · 3 pending · 0 unsupported · Scheduled batch break'))
        info = vr.assess(r)
        # valid batch information is preserved (the pending counter survives
        # the trailing batch-break note) rather than being dropped ...
        self.assertEqual(info['pending'], 3)
        self.assertEqual(info['release'], '3 pending')
        self.assertEqual(info['state'], 'releases')
        # ... and no verified label is minted while files are still pending
        self.assertNotEqual(info['release'], 'Listed files verified')
        self.assertNotIn('verified', info['release'])
        # both valid counters are captured, not just one (nothing lost)
        self.assertEqual(vr._release_counts(r['coverage']),
                         {'verified': 4, 'pending': 3, 'unsupported': 0, 'failed': None})

    def test_malformed_negative_counter_is_not_parsed(self):
        # A negative counter must not be read as its absolute value, so it
        # yields neither a fabricated pending count nor a verified label.
        r = row(coverage='Detected PlatformIO' + SEP + '2 release files verified · -3 pending · 0 unsupported')
        info = vr.assess(r)
        self.assertEqual(info['release'], 'Unknown')
        self.assertEqual(info['pending'], 0)
        self.assertEqual(info['state'], 'review')
        self.assertNotEqual(info['release'], 'Listed files verified')

    def test_duplicate_counter_is_not_parsed(self):
        # The same counter appearing twice is ambiguous, so refuse the suffix.
        r = row(coverage='Detected PlatformIO' + SEP + '2 pending · 2 pending · 0 unsupported')
        info = vr.assess(r)
        self.assertEqual(info['release'], 'Unknown')
        self.assertEqual(info['pending'], 0)
        self.assertEqual(info['state'], 'review')

    def test_oversized_counter_is_not_parsed(self):
        # More than nine digits is not a real counter (bounded to [0-9]{1,9});
        # even a valid verified counter around it must not read as verified.
        r = row(coverage='Detected PlatformIO' + SEP + '9 release files verified · 12345678901 pending · 0 unsupported')
        info = vr.assess(r)
        self.assertEqual(info['release'], 'Unknown')
        self.assertEqual(info['pending'], 0)
        self.assertEqual(info['state'], 'review')
        self.assertNotEqual(info['release'], 'Listed files verified')

    def test_missing_counters_do_not_imply_verified(self):
        # A present verified counter alone is not enough to claim verification.
        for suffix in ('4 release files verified',
                       '4 release files verified · 0 pending'):
            info = vr.assess(row(coverage='Detected PlatformIO' + SEP + suffix))
            self.assertEqual(info['release'], 'Unknown', suffix)
            self.assertEqual(info['pending'], 0)
            self.assertEqual(info['state'], 'review')
            self.assertNotEqual(info['release'], 'Listed files verified')


class InvariantTest(unittest.TestCase):
    # --- releases can never mask a dependency failure -----------------------
    def test_good_releases_cannot_mask_blocked_dependency(self):
        r = row(coverage='incomplete' + SEP + GOOD_REL)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'blocked')
        self.assertEqual(info['dependency'], 'Incomplete')
        self.assertEqual(info['release'], 'Listed files verified')

    def test_good_releases_cannot_mask_scan_gap(self):
        r = row(coverage='Dependency scan pending' + SEP + GOOD_REL)
        self.assertEqual(vr.assess(r)['state'], 'scan')

    def test_releases_outrank_source_but_not_blocked_or_scan(self):
        self.assertEqual(vr.assess(row(coverage='No recognized build manifest' + SEP + '1 pending'))['state'], 'releases')
        self.assertEqual(vr.assess(row(coverage='incomplete' + SEP + '1 pending'))['state'], 'blocked')
        self.assertEqual(vr.assess(row(coverage='Dependency scan pending' + SEP + '1 pending'))['state'], 'scan')

    # --- releases can never imply an offline build success ------------------
    def test_releases_never_imply_build_success(self):
        best = row(coverage='Detected PlatformIO' + SEP + '9 release files verified · 0 pending · 0 unsupported')
        info = vr.assess(best)
        self.assertEqual(info['state'], 'review')
        for s in ('pass', 'ready', 'ok', 'success', 'verified', 'complete'):
            self.assertNotEqual(info['state'], s)

    def test_state_space_never_claims_success(self):
        allowed = {'busy', 'unsaved', 'blocked', 'scan', 'releases', 'source', 'review'}
        scenarios = [
            row(coverage='Detected PlatformIO' + SEP + GOOD_REL),
            row(coverage='incomplete' + SEP + '5 pending', arduino='2 ZIPs outstanding'),
            row(coverage='Dependency scan pending'),
            row(coverage='No recognized build manifest'),
            row(coverage='Detected PlatformIO' + SEP + UNSUP_REL),
            row(coverage='x', last=''),
        ]
        for r in scenarios:
            self.assertIn(vr.assess(r)['state'], allowed)

    def test_dependency_comes_from_progress_readiness(self):
        # the module under test is wired to the real classifier
        for cov in ('Detected PlatformIO', 'incomplete',
                    'Dependency scan pending', 'No recognized build manifest'):
            r = row(coverage=cov)
            self.assertEqual(vr.assess(r)['dependency'], progress_readiness(r)[0])


class SqliteRowTest(unittest.TestCase):
    def test_sqlite_row(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        rec = conn.execute(
            'SELECT 1 AS id, ? AS last, ? AS coverage, ? AS arduino, ? AS packages',
            ('2026-01-01T00:00:00Z',
             'Detected PlatformIO · GitHub · 5 release files verified · 0 pending · 0 unsupported',
             '', '')).fetchone()
        info = vr.assess(rec)
        self.assertEqual(info['state'], 'review')
        self.assertEqual(info['release'], 'Listed files verified')
        self.assertEqual(vr.badge_html(rec), '<span class="rv-readiness-badge vr vr-review" aria-label="Offline readiness · Needs review">Offline · Needs review</span>')
        self.assertNotIn('<form', vr.panel_html(rec, 'TOK'))


class RendererTest(unittest.TestCase):
    def test_badge_html(self):
        self.assertEqual(vr.badge_html(row(coverage='Detected PlatformIO')),
                         '<span class="rv-readiness-badge vr vr-review" aria-label="Offline readiness · Needs review">Offline · Needs review</span>')
        self.assertEqual(vr.badge_html(row(coverage='incomplete')),
                         '<span class="rv-readiness-badge vr vr-blocked" aria-label="Offline readiness · Blocked">Offline · Blocked</span>')

    def test_panel_html_escapes_csrf_and_id(self):
        html = vr.panel_html(row(coverage='Detected PlatformIO'), 'tok"><script>')
        self.assertIn('action="/export"', html)
        self.assertIn('value="tok&quot;&gt;&lt;script&gt;"', html)
        self.assertIn('value="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"', html)
        self.assertNotIn('<script>', html)

    def test_gap_notes(self):
        clean = row(coverage='Detected PlatformIO' + SEP + GOOD_REL)
        self.assertEqual(vr.gap_notes(clean),
                         ['Follow the ZIP guide and test your build offline on a separate computer.'])
        pend = vr.gap_notes(row(coverage='Detected PlatformIO' + SEP + PEND_REL))
        self.assertEqual(pend, ['Follow the ZIP guide and test your build offline on a separate computer.'])
        self.assertEqual(vr.gap_notes(row(coverage='x'), busy=True), ['Update in progress'])
        self.assertEqual(vr.gap_notes(row(coverage='x', last='')), ['No successful sync recorded'])

    def test_styles_is_css_string(self):
        self.assertIsInstance(vr.STYLES, str)
        for state in ('busy', 'unsaved', 'blocked', 'scan', 'releases', 'source', 'review'):
            self.assertIn('.vr-%s' % state, vr.STYLES)


class GapNotesEvidenceTest(unittest.TestCase):
    """Focused ``gap_notes`` evidence for mixed / incomplete dependency scans.

    ``gap_notes`` must attribute Rust vs Python counts to the right units,
    surface Arduino ZIP/external/unresolved and npm gaps, stay bounded to
    five notes, never duplicate a note, never echo raw markup, and never
    claim a pass/ready state for a row that still has gaps.
    """

    # The only states ``assess`` may return; none of these is a "pass".
    _ALLOWED = {'busy', 'unsaved', 'blocked', 'scan', 'releases', 'source', 'review'}
    # A green/pass claim that must never appear in a gap note.
    _GREEN = re.compile(r'\b(pass|ready|success|all clear|fully complete)\b', re.I)

    def _notes(self, r):
        """Return the notes for ``r`` after checking the shared invariants."""
        notes = vr.gap_notes(r)
        self.assertIsInstance(notes, list)
        for n in notes:
            self.assertIsInstance(n, str)
        self.assertLessEqual(len(notes), 5)                       # bounded output
        self.assertEqual(len(notes), len(set(notes)))             # no duplicate notes
        self.assertIn(vr.assess(r)['state'], self._ALLOWED)       # no false green status
        for n in notes:
            self.assertNotRegex(n, self._GREEN)                   # no success claim
        return notes

    def test_rust_and_python_counts_in_same_coverage(self):
        r = row(coverage='Rust · 10 crates saved · 3 outstanding · Python · 5 files saved · 2 outstanding')
        notes = self._notes(r)
        self.assertEqual(vr.assess(r)['state'], 'blocked')
        # correct language attribution: Rust -> crates, Python -> files
        self.assertIn('Review Rust inventory · 3 crates outstanding', notes)
        self.assertIn('Review Python inventory · 2 files outstanding', notes)
        self.assertNotIn('Review Rust inventory · 3 files outstanding', notes)
        self.assertNotIn('Review Python inventory · 2 crates outstanding', notes)

    def test_language_attribution_is_not_cross_assigned(self):
        rust = row(coverage='Rust · 10 crates saved · 3 outstanding')
        rust_notes = self._notes(rust)
        self.assertIn('Review Rust inventory · 3 crates outstanding', rust_notes)
        self.assertNotIn('Review Python inventory', ' '.join(rust_notes))
        python = row(coverage='Python · 5 files saved · 2 outstanding')
        python_notes = self._notes(python)
        self.assertIn('Review Python inventory · 2 files outstanding', python_notes)
        self.assertNotIn('Review Rust inventory', ' '.join(python_notes))

    def test_zero_outstanding_is_not_reported(self):
        r = row(coverage='Rust · 10 crates saved · 0 outstanding')
        notes = self._notes(r)
        self.assertEqual(vr.assess(r)['state'], 'review')
        self.assertNotIn('Review Rust inventory', ' '.join(notes))
        self.assertEqual(notes, ['Follow the ZIP guide and test your build offline on a separate computer.'])

    def test_npm_storage_limit_hint(self):
        r = row(coverage='Detected PlatformIO', packages='npm install hit the storage limit')
        notes = self._notes(r)
        self.assertEqual(vr.assess(r)['state'], 'blocked')
        self.assertEqual(notes, ['Check available space and storage limits before retrying.'])

    def test_outstanding_zips_and_external_arduino(self):
        r = row(coverage='Detected Rust', arduino='2 ZIPs outstanding · 3 external')
        notes = self._notes(r)
        self.assertEqual(vr.assess(r)['state'], 'blocked')
        self.assertIn('Review Arduino libraries · 2 ZIPs outstanding', notes)
        self.assertIn('Review Arduino libraries · 3 external', notes)

    def test_unresolved_arduino_label(self):
        r = row(coverage='Detected Rust', arduino='5 unresolved')
        notes = self._notes(r)
        self.assertIn('Review Arduino libraries · 5 unresolved', notes)

    def test_release_suffix_does_not_leak_into_notes(self):
        r = row(coverage='Detected PlatformIO' + SEP + PEND_REL)
        notes = self._notes(r)
        self.assertEqual(vr.assess(r)['state'], 'releases')
        self.assertEqual(notes, ['Follow the ZIP guide and test your build offline on a separate computer.'])
        for n in notes:
            self.assertNotIn('pending', n)

    def test_unknown_or_markup_text_stays_safe(self):
        for cov in ('Unknown', 'Detected Rust · <script>alert(1)</script>'):
            notes = self._notes(row(coverage=cov))
            self.assertEqual(notes, ['Follow the ZIP guide and test your build offline on a separate computer.'])
            self.assertNotIn('<script>', ' '.join(notes))

    def test_bounded_to_five_notes(self):
        r = row(coverage='Rust · 10 crates saved · 3 outstanding · Python · 5 files saved · 2 outstanding',
                arduino='2 ZIPs outstanding · 3 external · 4 unresolved',
                packages='npm incomplete')
        notes = self._notes(r)
        self.assertEqual(len(notes), 5)
        self.assertEqual(notes, [
            'Recheck dependencies and review any remaining gaps in the ZIP inventories.',
            'Review Rust inventory · 3 crates outstanding',
            'Review Python inventory · 2 files outstanding',
            'Review Arduino libraries · 2 ZIPs outstanding',
            'Review Arduino libraries · 3 external',
        ])


class MixedReadinessEvidenceTest(unittest.TestCase):
    """Evidence for readiness combinations that no single existing test covers.

    Each row mixes a dependency-classifier signal (a storage-limit gap, an
    unresolved Arduino library, or a source-only build) with release evidence.
    This pins the ``assess`` precedence for the mixed case, keeps the
    dependency/hint wired to ``progress.readiness``, and confirms blocked
    evidence is not masked when release counts are present at the same time.
    """

    # --- storage limit (blocked) + pending downloads ------------------------
    def test_storage_limit_with_pending_downloads(self):
        # A storage-limit gap blocks the row, but the release pending count
        # must remain visible alongside the blocked evidence instead of being
        # dropped by the higher-priority state.
        r = row(coverage='Detected PlatformIO' + SEP + PEND_REL,
                packages='npm install hit the storage limit')
        info = vr.assess(r)
        self.assertEqual(info['state'], 'blocked')
        self.assertEqual(info['dependency'], 'Incomplete')
        # both signals survive together: the block wins the state, and the
        # pending count is still reported next to it (not masked).
        self.assertEqual(info['release'], '4 pending')
        self.assertEqual(info['pending'], 4)
        # the dependency/hint come straight from the real classifier
        self.assertEqual(info['dependency'], progress_readiness(r)[0])
        self.assertEqual(info['hint'], progress_readiness(r)[1])

    # --- unresolved Arduino libraries + unsupported releases ----------------
    def test_unresolved_arduino_with_unsupported_releases(self):
        # Unresolved libraries are a review-level gap; unsupported releases
        # outrank that, yet the dependency label must stay the classifier's
        # 'Preparation required' rather than being rewritten by the release.
        r = row(coverage='Detected PlatformIO' + SEP + UNSUP_REL,
                arduino='5 unresolved')
        info = vr.assess(r)
        self.assertEqual(info['state'], 'releases')
        self.assertEqual(info['dependency'], 'Preparation required')
        self.assertEqual(info['release'], '3 unsupported')
        self.assertEqual(info['pending'], 0)
        self.assertEqual(info['dependency'], progress_readiness(r)[0])
        self.assertEqual(info['hint'], progress_readiness(r)[1])

    # --- source-only build + unsupported releases ---------------------------
    def test_source_only_with_unsupported_releases(self):
        # A source-only build is outranked by release problems, but the
        # 'Source only' dependency evidence must remain visible and match
        # progress.readiness.
        r = row(coverage='No recognized build manifest' + SEP + UNSUP_REL)
        info = vr.assess(r)
        self.assertEqual(info['state'], 'releases')
        self.assertEqual(info['dependency'], 'Source only')
        self.assertEqual(info['release'], '3 unsupported')
        self.assertEqual(info['pending'], 0)
        self.assertEqual(info['dependency'], progress_readiness(r)[0])
        self.assertEqual(info['hint'], progress_readiness(r)[1])


if __name__ == '__main__':
    unittest.main()
