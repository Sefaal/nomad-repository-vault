"""Control-level tests for the offline-readiness panel and badge.

Unlike :mod:`test_vault_readiness` (classification) and
:mod:`test_readiness_evidence` (rendered text), this suite checks the
*controls* emitted by ``panel_html`` / ``badge_html``:

* navigation (source/build/release) points at the correct ``/repo/<id>``
  routes and degrades to plain text for an invalid repository id;
* recovery and resume actions are POST-only forms with hidden ``csrf`` and
  ``id`` inputs -- never GET forms or plain links;
* no mutation controls render when the token is missing, the id is invalid,
  or the row is busy/unsaved;
* the resume action appears only when releases are pending *and* the
  repository is hosted on ``https://github.com/``;
* untrusted data (token, coverage summary, library text) is escaped and
  never echoed as live markup;
* the badge stays visible without colour (class-only styling) and embeds
  no links;
* rendering is deterministic and does not mutate the input row.

The markup is inspected with the standard library's ``html.parser``.  No
server is started and no form is submitted; rows are plain dicts plus one
real ``sqlite3.Row`` built from an in-memory database.
"""
import sqlite3
import unittest
from html.parser import HTMLParser

from scripts import vault_readiness as vr

VALID_ID = 'a' * 32
GITHUB = 'https://github.com/octo/widget'
TOKEN = 'tok-123'
REVIEW_COV = 'Detected PlatformIO · GitHub · 1440 release files verified · 0 pending · 0 unsupported'
PENDING_COV = 'Detected PlatformIO · GitHub · 1440 release files verified · 5 pending · 0 unsupported'


def drow(coverage=REVIEW_COV, rid=VALID_ID, url=GITHUB, last='2026-01-01T00:00:00Z',
         arduino=''):
    """A well-formed saved repository row as a plain dict."""
    return {'id': rid, 'last': last, 'coverage': coverage,
            'arduino': arduino, 'packages': '', 'url': url, 'status': 'Idle'}


def srow(coverage=REVIEW_COV, rid=VALID_ID, url=GITHUB, last='2026-01-01T00:00:00Z',
         arduino=''):
    """The same row as a real ``sqlite3.Row`` (in-memory DB, no mocks)."""
    data = drow(coverage=coverage, rid=rid, url=url, last=last, arduino=arduino)
    keys = list(data.keys())
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    sql = 'SELECT ' + ', '.join('? AS ' + key for key in keys)
    return conn.execute(sql, [data[key] for key in keys]).fetchone()


class Collector(HTMLParser):
    """Collect anchors, forms (with inputs/buttons) and badge spans."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.forms = []
        self.badges = []
        self.scripts = []
        self._anchor = False
        self._form = None
        self._badge = False
        self._button = None

    def handle_starttag(self, tag, attrs):
        ad = dict(attrs)
        if tag == 'script':
            self.scripts.append(ad)
        elif tag == 'a':
            self._anchor = True
            self.anchors.append({'attrs': ad, 'text': ''})
        elif tag == 'form':
            self._form = {'attrs': ad, 'inputs': [], 'buttons': []}
            self.forms.append(self._form)
        elif tag == 'input':
            if self._form is not None:
                self._form['inputs'].append(ad)
        elif tag == 'button':
            self._button = {'attrs': ad, 'text': ''}
            if self._form is not None:
                self._form['buttons'].append(self._button)
        elif tag == 'span' and 'rv-readiness-badge' in (ad.get('class') or '').split():
            self._badge = True
            self.badges.append({'attrs': ad, 'text': ''})

    def handle_data(self, data):
        if self._anchor and self.anchors:
            self.anchors[-1]['text'] += data
        if self._badge and self.badges:
            self.badges[-1]['text'] += data
        if self._button is not None:
            self._button['text'] += data

    def handle_endtag(self, tag):
        if tag == 'a':
            self._anchor = False
        elif tag == 'form':
            self._form = None
        elif tag == 'button':
            self._button = None
        elif tag == 'span':
            self._badge = False


def collect(html):
    collector = Collector()
    collector.feed(html)
    collector.close()
    return collector


class BadgeTest(unittest.TestCase):
    def assert_badge(self, row, state, label, busy=False):
        html = vr.badge_html(row, busy=busy)
        col = collect(html)
        self.assertEqual(len(col.badges), 1)
        attrs = col.badges[0]['attrs']
        classes = (attrs.get('class') or '').split()
        for expected in ('rv-readiness-badge', 'vr', 'vr-' + state):
            self.assertIn(expected, classes)
        self.assertEqual(attrs.get('aria-label'), 'Offline readiness · ' + label)
        self.assertEqual(col.badges[0]['text'], 'Offline · ' + label)
        # Visible without colour: styling is class-only, no link, no live markup.
        self.assertNotIn('style', attrs)
        self.assertNotIn('color', attrs)
        self.assertNotIn('href', attrs)
        self.assertEqual(col.anchors, [])
        self.assertEqual(col.scripts, [])
        self.assertNotIn('<a ', html)
        self.assertNotIn('href=', html)
        self.assertNotIn('<script', html)

    def test_badge_states_are_visible_without_colour_and_links(self):
        self.assert_badge(drow(), 'review', 'Needs review')
        self.assert_badge(drow(coverage=PENDING_COV), 'releases', 'Releases need attention')
        self.assert_badge(drow(coverage='incomplete'), 'blocked', 'Blocked')
        self.assert_badge(drow(coverage='Dependency scan pending'), 'scan', 'Scan needed')
        self.assert_badge(drow(coverage='No recognized build manifest'), 'source', 'Source only')
        self.assert_badge(drow(), 'busy', 'In progress', busy=True)
        self.assert_badge(drow(last=''), 'unsaved', 'Awaiting sync')


class NavigationTest(unittest.TestCase):
    def expected_anchors(self):
        return [('/repo/' + VALID_ID, 'Source'),
                ('/repo/' + VALID_ID + '?tab=build', 'Dependencies'),
                ('/repo/' + VALID_ID + '?tab=releases', 'Releases'),
                ('/repo/' + VALID_ID + '?tab=build#offline-assistant', 'Open offline build assistant')]

    def test_panel_links_point_at_source_build_and_release(self):
        for row in (drow(), srow()):
            anchors = [(a['attrs'].get('href'), a['text'])
                       for a in collect(vr.panel_html(row, TOKEN)).anchors]
            self.assertEqual(anchors, self.expected_anchors())

    def test_navigation_is_relative_and_read_only(self):
        col = collect(vr.panel_html(drow(coverage=PENDING_COV), TOKEN))
        self.assertTrue(col.anchors)
        for anchor in col.anchors:
            href = anchor['attrs'].get('href') or ''
            self.assertTrue(href.startswith('/repo/'), href)
            self.assertNotIn('http', href)
            self.assertNotIn(href, ('/export', '/releases'))

    def test_sqlite_row_renders_the_same_controls(self):
        html = vr.panel_html(srow(coverage=PENDING_COV), TOKEN)
        col = collect(html)
        self.assertEqual([(a['attrs'].get('href'), a['text']) for a in col.anchors],
                         self.expected_anchors())
        self.assertEqual([f['attrs'].get('action') for f in col.forms], ['/export', '/releases'])
        self.assertIn('vr-releases', html)


class ActionFormTest(unittest.TestCase):
    def forms(self, row, token=TOKEN):
        return collect(vr.panel_html(row, token)).forms

    def test_recovery_form_is_post_with_hidden_csrf_and_id(self):
        form = self.forms(drow(coverage=PENDING_COV))[0]
        self.assertEqual(form['attrs'].get('method'), 'post')
        self.assertEqual(form['attrs'].get('action'), '/export')
        self.assertEqual([(i.get('type'), i.get('name'), i.get('value')) for i in form['inputs']],
                         [('hidden', 'csrf', TOKEN), ('hidden', 'id', VALID_ID)])
        self.assertEqual([b['text'] for b in form['buttons']], ['Download recovery ZIP'])

    def test_resume_form_is_post_with_hidden_csrf_and_id(self):
        form = self.forms(drow(coverage=PENDING_COV))[1]
        self.assertEqual(form['attrs'].get('method'), 'post')
        self.assertEqual(form['attrs'].get('action'), '/releases')
        self.assertEqual([(i.get('type'), i.get('name'), i.get('value')) for i in form['inputs']],
                         [('hidden', 'csrf', TOKEN), ('hidden', 'id', VALID_ID)])
        self.assertEqual([b['text'] for b in form['buttons']],
                         ['Resume release downloads (internet required)'])

    def test_actions_are_post_only_and_never_links(self):
        html = vr.panel_html(drow(coverage=PENDING_COV), TOKEN)
        col = collect(html)
        self.assertTrue(col.forms)
        for form in col.forms:
            self.assertEqual(form['attrs'].get('method'), 'post')
        self.assertNotIn('method="get"', html)
        self.assertNotIn('method="GET"', html)
        for anchor in col.anchors:
            self.assertNotIn(anchor['attrs'].get('href'), ('/export', '/releases'))

    def test_token_with_quotes_and_ampersand_is_escaped(self):
        token = 'tok"en&\'x'
        html = vr.panel_html(drow(coverage=PENDING_COV), token)
        self.assertIn('value="tok&quot;en&amp;&#x27;x"', html)
        self.assertNotIn('tok"en&\'x', html)
        col = collect(html)
        values = [i.get('value') for f in col.forms for i in f['inputs']
                  if i.get('name') == 'csrf']
        self.assertEqual(values, [token, token])


class NoControlsTest(unittest.TestCase):
    def assert_no_controls(self, html):
        self.assertNotIn('<form', html)
        self.assertNotIn('method=', html)
        self.assertEqual(collect(html).forms, [])

    def test_no_controls_when_token_missing_or_blank(self):
        for token in (None, '', '   '):
            self.assert_no_controls(vr.panel_html(drow(coverage=PENDING_COV), token))

    def test_no_controls_when_id_invalid(self):
        for rid in ('abc', 'a' * 31, 'a' * 33, 'A' * 32, 'g' * 32, 12345, None):
            self.assert_no_controls(vr.panel_html(drow(rid=rid), TOKEN))

    def test_no_controls_when_id_key_is_absent(self):
        row = {'last': '2026-01-01T00:00:00Z', 'coverage': REVIEW_COV,
               'arduino': '', 'packages': '', 'url': GITHUB, 'status': 'Idle'}
        self.assert_no_controls(vr.panel_html(row, TOKEN))

    def test_invalid_id_degrades_navigation_to_plain_text(self):
        for rid in ('abc', 'A' * 32, 12345):
            html = vr.panel_html(drow(rid=rid), TOKEN)
            self.assertNotIn('<a ', html)
            self.assertNotIn('href=', html)
            self.assertEqual(collect(html).anchors, [])

    def test_busy_hides_controls_and_details(self):
        html = vr.panel_html(drow(coverage=PENDING_COV), TOKEN, busy=True)
        self.assert_no_controls(html)
        for fragment in ('<dl>', '<ul>', '<a ', '<li>', 'href='):
            self.assertNotIn(fragment, html)
        self.assertIn('vr-busy', html)

    def test_unsaved_hides_controls_and_details(self):
        html = vr.panel_html(drow(last=''), TOKEN)
        self.assert_no_controls(html)
        for fragment in ('<dl>', '<ul>', '<a ', '<li>', 'href='):
            self.assertNotIn(fragment, html)
        self.assertIn('vr-unsaved', html)

class ResumeGatingTest(unittest.TestCase):
    def actions(self, url=GITHUB):
        row = drow(coverage=PENDING_COV, url=url)
        return [f['attrs'].get('action') for f in collect(vr.panel_html(row, TOKEN)).forms]

    def test_resume_present_only_when_pending_and_github(self):
        self.assertEqual(self.actions(), ['/export', '/releases'])

    def test_no_resume_when_pending_is_zero(self):
        row = drow(coverage=REVIEW_COV)
        actions = [f['attrs'].get('action') for f in collect(vr.panel_html(row, TOKEN)).forms]
        self.assertEqual(actions, ['/export'])

    def test_no_resume_when_url_is_not_github_https(self):
        for url in ('https://gitlab.com/octo/widget', 'http://github.com/octo/widget',
                    'github.com/octo/widget', 'https://github.com', None, 123):
            self.assertEqual(self.actions(url), ['/export'])

    def test_no_resume_when_url_key_is_absent(self):
        row = drow(coverage=PENDING_COV)
        del row['url']
        actions = [f['attrs'].get('action') for f in collect(vr.panel_html(row, TOKEN)).forms]
        self.assertEqual(actions, ['/export'])


class UntrustedMarkupTest(unittest.TestCase):
    def test_untrusted_summary_markup_is_never_echoed(self):
        row = drow(coverage='Detected <script>window.__pwned=1</script> · GitHub · 0 pending')
        html = vr.panel_html(row, TOKEN)
        self.assertNotIn('<script>', html)
        self.assertNotIn('<img', html)
        self.assertNotIn('window.__pwned', html)
        col = collect(html)
        self.assertEqual(col.scripts, [])
        self.assertIn('vr-review', html)

    def test_csrf_token_markup_is_escaped(self):
        token = '"><script>alert(1)</script>'
        html = vr.panel_html(drow(coverage=PENDING_COV), token)
        self.assertNotIn('<script>', html)
        col = collect(html)
        self.assertEqual(col.scripts, [])
        values = [i.get('value') for f in col.forms for i in f['inputs']
                  if i.get('name') == 'csrf']
        self.assertEqual(values, [token, token])

    def test_untrusted_arduino_markup_is_never_echoed(self):
        row = drow(arduino='1 ZIPs outstanding · <img src=x onerror=alert(1)> 0 external · 0 unresolved')
        html = vr.panel_html(row, TOKEN)
        self.assertNotIn('<img', html)
        self.assertNotIn('onerror=', html)
        self.assertIn('vr-blocked', html)
        self.assertIn('Review Arduino libraries · 1 ZIPs outstanding', html)


class DeterminismTest(unittest.TestCase):
    def test_repeated_rendering_is_identical(self):
        rows = [drow(),
                drow(coverage=PENDING_COV),
                drow(coverage=PENDING_COV, url='https://gitlab.com/octo/widget'),
                drow(rid='abc')]
        for row in rows:
            self.assertEqual(vr.panel_html(row, TOKEN), vr.panel_html(row, TOKEN))
            self.assertEqual(vr.badge_html(row), vr.badge_html(row))

    def test_busy_and_unsaved_rendering_are_identical(self):
        row = drow(coverage=PENDING_COV)
        self.assertEqual(vr.panel_html(row, TOKEN, busy=True),
                         vr.panel_html(row, TOKEN, busy=True))
        self.assertEqual(vr.panel_html(row, TOKEN, busy=False), vr.panel_html(row, TOKEN))

    def test_sqlite_row_rendering_is_identical(self):
        row = srow(coverage=PENDING_COV)
        self.assertEqual(vr.panel_html(row, TOKEN), vr.panel_html(row, TOKEN))

    def test_rendering_does_not_mutate_the_row(self):
        row = drow(coverage=PENDING_COV)
        before = dict(row)
        vr.panel_html(row, TOKEN)
        vr.badge_html(row)
        self.assertEqual(dict(row), before)


class StaleBusyUnsavedTest(unittest.TestCase):
    """Stale data must be suppressed when busy or unsaved."""

    def test_busy_suppresses_all_details_even_with_valid_data(self):
        html = vr.panel_html(drow(coverage=PENDING_COV), TOKEN, busy=True)
        self.assertNotIn('<form', html)
        self.assertNotIn('<dl>', html)
        self.assertNotIn('<ul>', html)
        self.assertNotIn('href=', html)
        col = collect(html)
        self.assertEqual(col.forms, [])
        self.assertEqual(col.anchors, [])
        self.assertIn('vr-busy', html)

    def test_unsaved_suppresses_all_details_even_with_valid_data(self):
        html = vr.panel_html(drow(coverage=PENDING_COV, last=''), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<dl>', html)
        self.assertNotIn('<ul>', html)
        self.assertNotIn('href=', html)
        col = collect(html)
        self.assertEqual(col.forms, [])
        self.assertEqual(col.anchors, [])
        self.assertIn('vr-unsaved', html)

    def test_unsaved_with_none_last(self):
        row = drow(coverage=PENDING_COV)
        row['last'] = None
        html = vr.panel_html(row, TOKEN)
        self.assertIn('vr-unsaved', html)
        self.assertNotIn('<form', html)
        self.assertNotIn('<dl>', html)

    def test_busy_takes_precedence_over_unsaved(self):
        html = vr.panel_html(drow(coverage=PENDING_COV, last=''), TOKEN, busy=True)
        self.assertIn('vr-busy', html)
        self.assertNotIn('vr-unsaved', html)

    def test_busy_badge_hides_pending_label(self):
        html = vr.badge_html(drow(coverage=PENDING_COV), busy=True)
        self.assertIn('vr-busy', html)
        self.assertIn('In progress', html)
        self.assertNotIn('Releases need attention', html)

    def test_unsaved_badge_hides_pending_label(self):
        html = vr.badge_html(drow(coverage=PENDING_COV, last=''))
        self.assertIn('vr-unsaved', html)
        self.assertIn('Awaiting sync', html)
        self.assertNotIn('Releases need attention', html)


class SqliteRowHostileTest(unittest.TestCase):
    """sqlite3.Row with hostile or stale data must be handled safely."""

    def test_sqlite_row_busy_suppresses_details(self):
        html = vr.panel_html(srow(coverage=PENDING_COV), TOKEN, busy=True)
        self.assertNotIn('<form', html)
        self.assertNotIn('<dl>', html)
        self.assertIn('vr-busy', html)

    def test_sqlite_row_unsaved_suppresses_details(self):
        html = vr.panel_html(srow(coverage=PENDING_COV, last=''), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<dl>', html)
        self.assertIn('vr-unsaved', html)

    def test_sqlite_row_hostile_coverage_escaped(self):
        row = srow(coverage='<svg/onload=alert(1)> \u00b7 GitHub \u00b7 0 pending')
        html = vr.panel_html(row, TOKEN)
        self.assertNotIn('<svg', html)
        self.assertNotIn('onload=', html)

    def test_sqlite_row_invalid_id_no_actions(self):
        html = vr.panel_html(srow(rid='g' * 32, coverage=PENDING_COV), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<a ', html)
        col = collect(html)
        self.assertEqual(col.forms, [])
        self.assertEqual(col.anchors, [])

    def test_sqlite_row_badge_busy_state(self):
        html = vr.badge_html(srow(coverage=PENDING_COV), busy=True)
        self.assertIn('vr-busy', html)
        self.assertIn('In progress', html)

    def test_sqlite_row_badge_unsaved_state(self):
        html = vr.badge_html(srow(coverage=PENDING_COV, last=''))
        self.assertIn('vr-unsaved', html)
        self.assertIn('Awaiting sync', html)


class HostileCoverageMarkupTest(unittest.TestCase):
    """Hostile markup in coverage must always be escaped, never live."""

    def test_svg_onload_escaped(self):
        html = vr.panel_html(drow(coverage='<svg/onload=alert(1)> \u00b7 GitHub \u00b7 0 pending'), TOKEN)
        self.assertNotIn('<svg', html)

    def test_iframe_escaped(self):
        html = vr.panel_html(drow(coverage='<iframe src="x"></iframe> \u00b7 GitHub \u00b7 0 pending'), TOKEN)
        self.assertNotIn('<iframe', html)

    def test_anchor_js_uri_escaped(self):
        html = vr.panel_html(drow(coverage='<a href="javascript:alert(1)">go</a> \u00b7 GitHub \u00b7 0 pending'), TOKEN)
        self.assertNotIn('<a href="javascript:', html)
        col = collect(html)
        for a in col.anchors:
            self.assertNotIn('javascript:', a['attrs'].get('href', ''))

    def test_meta_refresh_escaped(self):
        html = vr.panel_html(drow(coverage='<meta http-equiv="refresh"> \u00b7 GitHub \u00b7 0 pending'), TOKEN)
        self.assertNotIn('<meta', html)

    def test_form_in_coverage_not_live(self):
        html = vr.panel_html(drow(coverage='<form action="evil"></form> \u00b7 GitHub \u00b7 0 pending'), TOKEN)
        col = collect(html)
        for f in col.forms:
            self.assertIn(f['attrs'].get('action'), ('/export', '/releases'))

    def test_multiple_script_tags_escaped(self):
        html = vr.panel_html(drow(coverage='<script>x</script><script>y</script> \u00b7 GitHub \u00b7 0 pending'), TOKEN)
        self.assertNotIn('<script', html)
        col = collect(html)
        self.assertEqual(col.scripts, [])

    def test_button_in_coverage_not_live(self):
        html = vr.panel_html(drow(coverage='<button onclick="alert(1)">c</button> \u00b7 GitHub \u00b7 0 pending'), TOKEN)
        col = collect(html)
        for f in col.forms:
            for b in f['buttons']:
                self.assertNotIn('onclick', b['attrs'])


class MalformedIdTest(unittest.TestCase):
    """Malformed IDs must never produce forms or navigation links."""

    def test_empty_id(self):
        html = vr.panel_html(drow(rid=''), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<a ', html)

    def test_whitespace_id(self):
        html = vr.panel_html(drow(rid=' ' * 32), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<a ', html)

    def test_uppercase_id(self):
        html = vr.panel_html(drow(rid='F' * 32), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<a ', html)

    def test_mixed_case_id(self):
        html = vr.panel_html(drow(rid='aF' * 16), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<a ', html)

    def test_id_with_html(self):
        html = vr.panel_html(drow(rid='<img src=x>' + 'a' * 21), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<img', html)

    def test_id_with_newline(self):
        html = vr.panel_html(drow(rid='\n' + 'a' * 31), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<a ', html)

    def test_id_with_null_byte(self):
        html = vr.panel_html(drow(rid='\x00' + 'a' * 31), TOKEN)
        self.assertNotIn('<form', html)
        self.assertNotIn('<a ', html)

    def test_id_non_string(self):
        for rid in (123, 1.5, [], {}, True, None):
            html = vr.panel_html(drow(rid=rid), TOKEN)
            self.assertNotIn('<form', html)
            self.assertNotIn('<a ', html)

    def test_id_valid_chars_wrong_length(self):
        for length in (1, 16, 31, 33, 64):
            html = vr.panel_html(drow(rid='a' * length), TOKEN)
            self.assertNotIn('<form', html)
            self.assertNotIn('<a ', html)


class WhitespaceTokenTest(unittest.TestCase):
    """Whitespace-only and edge-case tokens must produce no action forms."""

    def test_whitespace_only_tokens(self):
        for token in ('\t', '\n', '\r\n', ' \t\n\r ', '\u00a0', '\x0b', '\x0c'):
            html = vr.panel_html(drow(coverage=PENDING_COV), token)
            self.assertNotIn('<form', html)
            col = collect(html)
            self.assertEqual(col.forms, [])

    def test_non_string_tokens(self):
        for token in (123, 1.5, [], {}, True, False, b'tok'):
            html = vr.panel_html(drow(coverage=PENDING_COV), token)
            self.assertNotIn('<form', html)
            col = collect(html)
            self.assertEqual(col.forms, [])

    def test_none_token_no_forms(self):
        html = vr.panel_html(drow(coverage=PENDING_COV), None)
        self.assertNotIn('<form', html)

    def test_token_with_surrounding_ws_is_still_escaped(self):
        token = '  tok"en&x  '
        html = vr.panel_html(drow(coverage=PENDING_COV), token)
        self.assertNotIn('tok"en&x', html)
        col = collect(html)
        values = [i.get('value') for f in col.forms for i in f['inputs'] if i.get('name') == 'csrf']
        self.assertEqual(values, [token, token])


class BadgeStateVisibilityTest(unittest.TestCase):
    """Badge must convey state via class/text only, no colour, links, or scripts."""

    def test_all_states_class_only_no_colour_no_links(self):
        cases = [
            (drow(), False, 'vr-review', 'Needs review'),
            (drow(coverage=PENDING_COV), False, 'vr-releases', 'Releases need attention'),
            (drow(coverage='incomplete'), False, 'vr-blocked', 'Blocked'),
            (drow(coverage='Dependency scan pending'), False, 'vr-scan', 'Scan needed'),
            (drow(coverage='No recognized build manifest'), False, 'vr-source', 'Source only'),
            (drow(), True, 'vr-busy', 'In progress'),
            (drow(last=''), False, 'vr-unsaved', 'Awaiting sync'),
        ]
        for row, busy, expected_class, expected_label in cases:
            html = vr.badge_html(row, busy=busy)
            col = collect(html)
            self.assertEqual(len(col.badges), 1)
            attrs = col.badges[0]['attrs']
            classes = (attrs.get('class') or '').split()
            self.assertIn(expected_class, classes)
            self.assertNotIn('style', attrs)
            self.assertNotIn('color', attrs)
            self.assertNotIn('href', attrs)
            self.assertEqual(col.anchors, [])
            self.assertEqual(col.scripts, [])
            self.assertNotIn('<a ', html)
            self.assertNotIn('<script', html)
            self.assertIn('Offline \u00b7 ' + expected_label, col.badges[0]['text'])
            self.assertIn('Offline readiness \u00b7 ' + expected_label, attrs.get('aria-label', ''))

    def test_badge_sqlite_row_states(self):
        html = vr.badge_html(srow(coverage=PENDING_COV), busy=True)
        self.assertIn('vr-busy', html)
        self.assertIn('In progress', html)
        html = vr.badge_html(srow(coverage=PENDING_COV, last=''))
        self.assertIn('vr-unsaved', html)
        self.assertIn('Awaiting sync', html)

    def test_badge_aria_label_matches_visible_text(self):
        for row, busy in [(drow(), False), (drow(coverage=PENDING_COV), False),
                          (drow(coverage='incomplete'), False), (drow(), True),
                          (drow(last=''), False)]:
            html = vr.badge_html(row, busy=busy)
            col = collect(html)
            attrs = col.badges[0]['attrs']
            text = col.badges[0]['text']
            aria = attrs.get('aria-label', '')
            text_label = text.split('Offline \u00b7 ', 1)[1] if 'Offline \u00b7 ' in text else ''
            aria_label = aria.split('Offline readiness \u00b7 ', 1)[1] if 'Offline readiness \u00b7 ' in aria else ''
            self.assertEqual(text_label, aria_label)


if __name__ == '__main__':
    unittest.main()
