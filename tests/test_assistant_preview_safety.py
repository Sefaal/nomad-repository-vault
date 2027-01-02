#!/usr/bin/env python3
"""Safety tests for the offline assistant preview document.

Uses html.parser.HTMLParser and unittest on the actual build_document()
output to verify the rendered HTML is safe for offline preview.
"""
import sys
from html.parser import HTMLParser
from pathlib import Path
from unittest import TestCase

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.preview_assistant import build_document


class _DocCollector(HTMLParser):
    """Collect all elements, attributes, and details/summary relationships."""

    def __init__(self):
        super().__init__()
        self.elements = []
        self._details_stack = []
        self._details_info = []

    def _record(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        if tag == 'details':
            self._details_info.append([len(self.elements) - 1, False])
            self._details_stack.append(len(self._details_info) - 1)
        elif tag == 'summary' and self._details_stack:
            self._details_info[self._details_stack[-1]][1] = True

    def details_missing_summary(self):
        return [idx for idx, has in self._details_info if not has]

    def handle_starttag(self, tag, attrs):
        self._record(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._record(tag, attrs)

    def handle_endtag(self, tag):
        if tag == 'details' and self._details_stack:
            self._details_stack.pop()


def _collect():
    doc = build_document()
    c = _DocCollector()
    c.feed(doc)
    c.close()
    return doc, c


class TestOfflinePreviewSafety(TestCase):
    """Verify build_document() output is safe for offline preview."""

    FORBIDDEN_ELEMENTS = frozenset(
        ('script', 'a', 'form', 'iframe', 'object', 'embed',
         'applet', 'base', 'link', 'frame'))
    RESOURCE_ATTRS = frozenset(
        ('src', 'href', 'action', 'poster', 'data', 'srcset'))

    def test_csp_disallows_network_scripts_forms(self):
        """CSP meta must block scripts, forms, navigation and network."""
        _, c = _collect()
        csp_values = [
            attrs.get('content', '')
            for tag, attrs in c.elements
            if tag == 'meta'
            and attrs.get('http-equiv', '').lower() == 'content-security-policy'
        ]
        self.assertEqual(len(csp_values), 1, "Expected exactly one CSP meta tag")
        csp = csp_values[0]
        for directive in (
            "default-src 'none'",
            "script-src 'none'",
            "form-action 'none'",
            "navigate-to 'none'",
            "connect-src 'none'",
        ):
            self.assertIn(directive, csp, "CSP missing: %s" % directive)

    def test_no_active_or_external_elements(self):
        """No script, link, form, embed or other active elements."""
        _, c = _collect()
        found = sorted(set(tag for tag, _ in c.elements
                           if tag in self.FORBIDDEN_ELEMENTS))
        self.assertEqual(found, [],
                         "Forbidden elements present: %s" % found)

    def test_no_event_handler_attributes(self):
        """No inline event handler attributes (onclick, onerror, etc.)."""
        _, c = _collect()
        bad = ['%s[@%s]' % (tag, name)
               for tag, attrs in c.elements
               for name in attrs if name.lower().startswith('on')]
        self.assertEqual(bad, [],
                         "Event handler attributes found: %s" % bad)

    def test_no_resource_urls_or_duplicate_ids(self):
        """No src/href/action attributes; no duplicate nonempty IDs."""
        _, c = _collect()
        bad = ['%s[@%s]' % (tag, name)
               for tag, attrs in c.elements
               for name in self.RESOURCE_ATTRS if name in attrs]
        self.assertEqual(bad, [],
                         "Resource attributes found: %s" % bad)
        seen = {}
        dups = []
        for tag, attrs in c.elements:
            eid = attrs.get('id', '').strip()
            if eid:
                if eid in seen:
                    dups.append(eid)
                seen[eid] = True
        self.assertEqual(dups, [], "Duplicate IDs: %s" % dups)

    def test_all_details_have_summary_labels(self):
        """Every <details> element must contain a <summary> child."""
        _, c = _collect()
        missing = c.details_missing_summary()
        self.assertEqual(missing, [],
                         "Details without summary at indices: %s" % missing)