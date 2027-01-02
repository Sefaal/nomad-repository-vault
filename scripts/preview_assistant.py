#!/usr/bin/env python3
"""Standalone offline preview of the assistant view.

Renders a complete, self-contained HTML document to stdout showing all six
fabricated assistant examples using the real :mod:`scripts.assistant_view`
renderer.  No production data, no live endpoints, no JavaScript, no network.

Safety measures applied:

* a restrictive Content-Security-Policy (reused from
  :data:`scripts.preview_readiness.CSP`) blocks forms, scripts and navigation;
* no ``<script>`` elements, ``<a>`` links, ``<form>`` elements, inline event
  handlers, or remote asset references are emitted;
* all dynamic text is HTML-escaped.

Usage::

    python3 -B scripts/preview_assistant.py > preview_assistant.html
"""
import html
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.assistant_examples import examples  # noqa: E402
from scripts.assistant_view import STYLES, assistant_html  # noqa: E402
from scripts.preview_readiness import CSP  # noqa: E402


def build_document():
    """Return a complete, self-contained HTML string for the assistant preview.

    The document includes:

    * a responsive viewport meta tag;
    * a document language declaration (``<html lang="en">``);
    * the restrictive CSP from :data:`scripts.preview_readiness.CSP` as an
      early ``<meta>`` tag;
    * a sample-only notice making clear all data is fabricated;
    * one ``<section>`` per assistant example with an escaped title heading
      and the rendered :func:`assistant_html` output;
    * the :data:`assistant_view.STYLES` included exactly once.

    No links, forms, scripts, remote assets, event handlers, navigation or
    production data appear in the output.
    """
    parts = []
    parts.append('<!DOCTYPE html>')
    parts.append('<html lang="en">')
    parts.append('<head>')
    parts.append('<meta charset="utf-8">')
    parts.append('<meta name="viewport" content="width=device-width,initial-scale=1">')
    parts.append('<meta http-equiv="Content-Security-Policy" content="%s">'
                 % html.escape(CSP, quote=True))
    parts.append('<title>Offline Assistant Preview</title>')
    parts.append('<style>')
    parts.append('body{margin:0;padding:16px;background:#0c1520;color:#eff6f8;'
                 'font:15px/1.55 system-ui,-apple-system,sans-serif;overflow-wrap:anywhere}')
    parts.append('h1{font-size:1.4rem;margin:0 0 12px;color:#84e6c3}')
    parts.append('.sample-notice{margin:0 0 20px;padding:14px 16px;'
                 'border:1px solid #ffbe86;border-radius:10px;background:#1a1208}')
    parts.append('.sample-notice h2{font-size:1rem;margin:0 0 6px;color:#ffbe86}')
    parts.append('.sample-notice p{margin:0;color:#b4c8d5}')
    parts.append('.example{margin:0 0 24px}')
    parts.append('.example h2{font-size:1.05rem;margin:0 0 8px;color:#edf6f8}')
    parts.append(STYLES)
    parts.append('</style>')
    parts.append('</head>')
    parts.append('<body>')

    # Document heading
    parts.append('<h1>Offline Build Assistant &#8212; Developer Preview</h1>')

    # Sample-only notice
    parts.append('<section class="sample-notice">')
    parts.append('<h2>Sample data preview</h2>')
    parts.append('<p>Every example below is a fabricated sample built only to '
                 'demonstrate the offline build assistant. The repository rows, '
                 'file lists and build targets are invented; nothing here '
                 'reflects a real repository or production data. '
                 'All controls are native browser &lt;details&gt; elements; '
                 'no scripts, links, forms or network access are present.</p>')
    parts.append('</section>')

    # Render each assistant example
    for i, ex in enumerate(examples(), 1):
        parts.append('<article class="example">')
        parts.append('<h2>%d. %s</h2>' % (i, html.escape(ex['title'], quote=True)))
        parts.append(assistant_html(
            ex['row'], ex['names'],
            busy=ex['busy'],
            has_selection=ex['has_selection'],
        ))
        parts.append('</article>')

    parts.append('</body>')
    parts.append('</html>')
    return '\n'.join(parts) + '\n'


if __name__ == '__main__':
    print(build_document(), end='')