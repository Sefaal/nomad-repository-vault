"""Structural and safety tests for the readiness preview document.

These tests invoke the real preview CLI (``scripts/preview_readiness.py``) as a
subprocess, parse the HTML it writes to stdout, and assert structural and
safety properties.  No browser and no exact-CSS snapshots are used.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PREVIEW = REPO_ROOT / 'scripts' / 'preview_readiness.py'
TIMEOUT = 30

# Status strings the preview renders as the sync indicator inside a row body.
SYNC_KEYWORDS = ('Checked for updates', 'Synced', 'Syncing', 'Queued')
# The readiness indicator badge class (see scripts/vault_readiness.py).
READINESS_BADGE = 'rv-readiness-badge'
# Every readiness state produced by vault_readiness.assess().
KNOWN_STATES = {'busy', 'unsaved', 'blocked', 'scan', 'releases', 'source', 'review'}

# HTML tags that never carry a closing tag.
_VOID = {'meta', 'link', 'img', 'br', 'hr', 'input', 'area', 'base', 'col',
         'embed', 'source', 'track', 'wbr'}


class _Node:
    """A minimal element node (tag, attributes, children)."""

    __slots__ = ('tag', 'attrs', 'children', 'tags')

    def __init__(self, tag, attrs):
        self.tag = tag
        self.attrs = dict(attrs)  # boolean attrs map to None
        self.children = []  # list of _Node or str
        self.tags = None


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = set()
        self.root = _Node('#document', [])
        self.root.tags = self.tags
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.tags.add(tag)
        self.stack[-1].children.append(_Node(tag, attrs))

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


def _parse(html):
    tree = _Tree()
    tree.feed(html)
    tree.close()
    return tree.root


def _iter(node):
    for child in node.children:
        if isinstance(child, _Node):
            yield child
            yield from _iter(child)


def _classes(node):
    return (node.attrs.get('class') or '').split()


def _has_class(node, token):
    return token in _classes(node)


def _has_attr(node, name):
    return name in node.attrs


def _text(node):
    parts = []

    def walk(n):
        for c in n.children:
            if isinstance(c, str):
                parts.append(c)
            else:
                walk(c)

    walk(node)
    return ' '.join(''.join(parts).split())


def _invoke(cwd):
    return subprocess.run(
        [sys.executable, '-IB', str(PREVIEW)],
        cwd=str(cwd),
        timeout=TIMEOUT,
        capture_output=True,
        text=True,
    )


def _csp(html):
    m = re.search(
        r'<meta\s+(?:name|http-equiv)="Content-Security-Policy"\s+content="([^"]*)"',
        html, re.IGNORECASE)
    return m.group(1) if m else ''


class PreviewDocumentTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix='rv-preview-'))
        self.before = set(os.listdir(self.tmpdir))
        self.proc = _invoke(self.tmpdir)
        self.after = set(os.listdir(self.tmpdir))
        self.html = self.proc.stdout

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _root(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        return _parse(self.html)

    def test_cli_emits_a_complete_document(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        self.assertGreater(len(self.html), 0, 'stdout must not be empty')
        self.assertTrue(self.html.lstrip().lower().startswith('<!doctype'),
                        'output must be an HTML document')
        self.assertIn('</html>', self.html)

    def test_sample_data_notice_present(self):
        root = self._root()
        notices = [n for n in _iter(root) if _has_class(n, 'sample-notice')]
        self.assertEqual(len(notices), 1, 'exactly one sample-data notice')
        text = _text(notices[0])
        self.assertIn('Sample data preview', text)
        self.assertIn('fabricated', text)

    def test_readiness_and_sync_indicators_are_separate(self):
        root = self._root()
        readiness = [n for n in _iter(root) if _has_class(n, READINESS_BADGE)]
        sync = [n for n in _iter(root)
                if n.tag == 'p' and any(k in _text(n) for k in SYNC_KEYWORDS)]
        self.assertTrue(readiness, 'expected at least one readiness badge')
        self.assertTrue(sync, 'expected at least one sync-status indicator')
        # The two indicators must be distinct elements, not one merged thing.
        self.assertFalse(set(map(id, readiness)) & set(map(id, sync)),
                         'readiness and sync indicators must be separate')
        for n in readiness:
            self.assertFalse(
                any(k in _text(n) for k in SYNC_KEYWORDS),
                'readiness badge must not carry a sync status')
        for n in sync:
            self.assertFalse(
                _text(n).startswith('Offline'),
                'sync status must not be the readiness label')

    def test_all_five_examples_render(self):
        root = self._root()
        articles = [n for n in _iter(root) if _has_attr(n, 'data-repo')]
        rows = [n for n in _iter(root) if _has_class(n, 'repo-row')]
        self.assertEqual(len(articles), 5, 'expected five sample rows')
        self.assertEqual(len(rows), 5, 'expected five repo-row details')
        states = {n.attrs['data-state'] for n in rows}
        self.assertEqual(len(states), 5, 'expected five distinct states')
        self.assertTrue(states <= KNOWN_STATES,
                        'unexpected readiness state(s): %r' % states)
        self.assertIn('busy', states)
        self.assertIn('unsaved', states)

    def test_at_least_one_expanded_row(self):
        root = self._root()
        rows = [n for n in _iter(root) if _has_class(n, 'repo-row')]
        self.assertTrue(
            any(_has_attr(n, 'open') for n in rows),
            'expected at least one expanded (open) repo row')

    def test_nomad_indexing_and_review_labels(self):
        root = self._root()
        text = _text(root)
        self.assertIn('NOMAD AI indexing', text)
        self.assertIn('Review for NOMAD', text)
        self.assertTrue(
            any(_has_class(n, 'index-panel') for n in _iter(root)),
            'expected an index panel')

    def test_no_duplicate_nonempty_ids(self):
        root = self._root()
        ids = [n.attrs['id'] for n in _iter(root)
               if (n.attrs.get('id') or '').strip()]
        self.assertEqual(len(ids), len(set(ids)),
                         'duplicate non-empty id(s): %r' % sorted(ids))

    # -- safety ------------------------------------------------------------

    def test_no_external_resource_loading(self):
        root = self._root()
        for n in _iter(root):
            self.assertNotIn('href', n.attrs,
                             'unexpected href on <%s>' % n.tag)
            self.assertNotIn('src', n.attrs,
                             'unexpected src on <%s>' % n.tag)
        self.assertFalse(root.tags & {'link', 'img', 'base'},
                         'no external asset tags: %r' % (
                             root.tags & {'link', 'img', 'base'}))
        for n in _iter(root):
            for name, value in n.attrs.items():
                if isinstance(value, str) and re.match(
                        r'(?i)^(https?:)?//', value):
                    self.fail('%s=%r looks like an external URL' % (name, value))
        self.assertNotIn('url(', self.html, 'no CSS url() references allowed')
        csp = _csp(self.html)
        for directive in ('default-src \'none\'', 'img-src \'none\'',
                          'connect-src \'none\'', 'base-uri \'none\''):
            self.assertIn(directive, csp)

    def test_no_executable_scripts(self):
        root = self._root()
        self.assertNotIn('script', root.tags, 'no <script> elements allowed')
        for n in _iter(root):
            for name in n.attrs:
                self.assertFalse(
                    len(name) > 2 and name.lower().startswith('on'),
                    'inline event handler %s on <%s>' % (name, n.tag))
        self.assertIn('script-src \'none\'', _csp(self.html))

    def test_form_submission_prevented(self):
        root = self._root()
        self.assertNotIn('form', root.tags, 'no <form> elements allowed')
        controls = [n for n in _iter(root)
                    if n.tag in ('button', 'input', 'select', 'textarea')]
        self.assertTrue(controls, 'expected some disabled controls')
        for n in controls:
            self.assertTrue(
                _has_attr(n, 'disabled'),
                '<%s> must be disabled' % n.tag)
        csp = _csp(self.html)
        self.assertIn('form-action \'none\'', csp)
        self.assertIn('navigate-to \'none\'', csp)

    def test_no_file_appears_in_temp_cwd(self):
        self.assertEqual(self.after, self.before,
                         'CLI must not create files in the cwd; new=%r' % (
                             sorted(self.after - self.before)))


if __name__ == '__main__':
    unittest.main()
