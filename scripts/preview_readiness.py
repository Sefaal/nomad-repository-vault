#!/usr/bin/env python3
"""Developer-only offline preview of the readiness dashboard.

Renders a complete, self-contained HTML document to stdout using the real
:mod:`dashboard` page shell plus the ``badge_html`` / ``panel_html`` /
``STYLES`` pieces from :mod:`vault_readiness`.  Every repository row is a
fabricated sample built around the five readiness states (saved with pending
releases, incomplete dependencies, source only, busy, unsaved).  The output
is a UI demonstration only: no production data, no live endpoints, no
JavaScript, no network access.

Safety measures applied to the rendered document:

* a restrictive Content-Security-Policy (``form-action 'none'`` and
  ``navigate-to 'none'``) blocks every form submission and navigation;
* all ``href`` attributes are removed so sample controls cannot navigate;
* every button/input/select/textarea is disabled;
* external asset references (icons, favicons, images) are stripped;
* no ``<script>`` elements are emitted anywhere.

Usage::

    python3 -IB scripts/preview_readiness.py > preview.html
"""
import re
import sys
from html import escape
from pathlib import Path

CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'none'; "
       "img-src 'none'; connect-src 'none'; base-uri 'none'; "
       "form-action 'none'; navigate-to 'none'; frame-src 'none'; object-src 'none'")

NOTICE = """
<section class="sample-notice">
  <h3>Sample data preview</h3>
  <p>Every repository below is a fabricated sample built only to demonstrate the
  offline-readiness badge and panel. The names, sizes, sync timestamps, coverage
  notes and NOMAD indexing states are invented; nothing here reflects a real
  repository or production data. All links and buttons are disabled.</p>
</section>"""

# One fabricated row per readiness state, in dashboard row convention.
ROWS = (
    dict(id='0123a456789bcedf0123a456789bcedf',
         url='https://github.com/sample-org/lighthouse-sensor',
         last='20261201T090000Z', status='Checked for updates',
         coverage='Rust · 12 crates saved · 0 outstanding · GitHub · '
                  '3 release files verified · 2 pending · 0 unsupported',
         arduino='', packages='', size=24 * 1048576, busy=False,
         indexed=dict(enabled=True, state='Enabled · 1,284 files indexed'),
         expanded=True),
    dict(id='fedcba9876543210fedcba9876543210',
         url='https://github.com/sample-org/packet-bridge',
         last='20261118T164500Z', status='Synced',
         coverage='Python · 3 files saved · 2 outstanding',
         arduino='', packages='', size=8 * 1048576, busy=False, indexed=None, expanded=False),
    dict(id='11112222333344445555666677778888',
         url='https://codeberg.org/sample-org/static-notes',
         last='20261105T081000Z', status='Synced',
         coverage='No recognized build manifest',
         arduino='', packages='', size=int(1.25 * 1048576), busy=False, indexed=None, expanded=False),
    dict(id='9f8e7d6c5b4a39281706f5e4d3c2b1a0',
         url='https://gitlab.com/sample-org/telemetry-gate',
         last='20261120T143000Z', status='Syncing',
         coverage='Rust · 21 crates saved · 0 outstanding',
         arduino='', packages='', size=52 * 1048576, busy=True, indexed=None, expanded=False),
    dict(id='deadbeefcafe1234deadbeefcafe1234',
         url='https://github.com/sample-org/mesh-lens',
         last=None, status='Queued',
         coverage='',
         arduino='', packages='', size=0, busy=False, indexed=None, expanded=False),
)


def _sample_actions(busy):
    disabled = ' disabled' if busy else ''
    return (f'<div class="actions">'
            f'<button class="secondary" {disabled}>Check for updates</button>'
            f'<button class="secondary" {disabled}>Download recovery ZIP</button>'
            f'<button class="danger" {disabled}>Delete repo</button>'
            f'</div>')


def _index_panel(row):
    """NOMAD AI indexing block, mirroring the live dashboard placement.

    Sits inside the row body alongside the readiness panel: the indexing
    state in the summary, the ``Review for NOMAD`` action at the end.
    """
    index = row['indexed']
    enabled = bool(index and index['enabled'])
    review = ('<a>Review for NOMAD</a>' if enabled else '')
    return (f'<details class="index-panel">'
            f'<summary>NOMAD AI indexing for knowledge base · '
            f'<span>{escape(index["state"]) if index else "Off"}</span></summary>'
            f'<p>Search up to 4,000 paths locally. Review guides, configurations, '
            f'dependencies and saved releases separately. Changes save automatically. '
            f'Local search updates on sync. Sending to NOMAD requires separate '
            f'review. Switching off clears the local file index. Remove shared '
            f'copies separately in NOMAD.</p>{review}</details>')


def _row_card(row, busy, state, badge, panel):
    """One repository card following the real ``details.repo-row`` convention."""
    url = row['url']
    namespace = escape(url.removeprefix('https://').rsplit('/', 1)[0])
    name = escape(url.removeprefix('https://'))
    size = f"{row['size']/1048576:,.2f} MiB"
    open_attr = ' open' if row.get('expanded') else ''
    body = (f'<p>{escape(row["status"])} · {size}</p>')
    if row['last']:
        scan, sep, assets = row['coverage'].partition(' · GitHub · ')
        body += f'<p>{escape(scan)}</p>'
        if sep:
            body += (f'<p class="{"ok" if "0 pending" in assets else "warn"}">'
                     f'GitHub · {escape(assets)}</p>')
    else:
        body += '<p class="warn">No successful sync yet</p>'
    if row.get('indexed'):
        body += _index_panel(row)
    body += panel + _sample_actions(busy)
    return (
        f'<article data-repo="{row["id"]}" data-namespace="{namespace}">'
        f'<details class="repo-row" data-state="{state}" '
        f'data-last="{escape(str(row["last"] or ""))}"{open_attr}>'
        f'<summary><span class="repo-name">{name}</span>'
        f'<span class="repo-meta">{size} · {badge}</span></summary>'
        f'{body}'
        f'</details></article>')



def _disable_controls(doc):
    def _patch(match):
        tag = match.group(0)
        if ' disabled' in tag:
            return tag
        cut = tag.index(' ') if ' ' in tag else len(tag) - 1
        return tag[:cut] + ' disabled' + tag[cut:]
    return re.sub(r'<(button|input|select|textarea)(?=[\s>])[^>]*>', _patch, doc)


def build_document(dashboard, vault_readiness):
    cards = []
    for row in ROWS:
        info = vault_readiness.assess(row, busy=row['busy'])
        cards.append(_row_card(row, row['busy'], info['state'],
                               vault_readiness.badge_html(row, row['busy']),
                               vault_readiness.panel_html(row, '', row['busy'])))
    body = (
        '<header class="brand hero"><div><small>GIT ARCHIVE / SAMPLE PREVIEW</small>'
        '<h1>Repository Vault</h1></div></header>'
        '<div id="totals"><p>5 sample repositories · 4 with fabricated sync history · '
        'all data is invented for this UI demonstration</p></div>'
        + NOTICE
        + '<div class="line"><h2>Repositories</h2><small>sample rows · controls disabled</small></div>'
        + '<div id="repo-list">' + ''.join(cards) + '</div>')
    doc = dashboard.page(body, home=True)
    # Inline the readiness styles through the existing page style block.
    doc = doc.replace('</style>', vault_readiness.STYLES.rstrip() + '\n    </style>', 1)
    # Restrictive CSP: no scripts, no forms, no navigation, no external fetches.
    doc = doc.replace('<title>Repository Vault</title>',
                      '<title>Repository Vault · Sample preview</title>\n'
                      '    <meta http-equiv="Content-Security-Policy" content="%s">' % CSP, 1)
    # Remove external references (favicon/touch icons, images) and strip links.
    doc = re.sub(r'\n?\s*<link rel="[^"]*"[^>]*>', '', doc)
    doc = re.sub(r'\n?\s*<meta name="apple-[^"]*"[^>]*>', '', doc)
    doc = re.sub(r'\n?\s*<img [^>]*>', '', doc)
    doc = re.sub(r' href="[^"]*"', '', doc)
    # Inert sample controls: every interactive element is disabled.
    return _disable_controls(doc)


def main():
    root = Path(__file__).resolve().parent.parent
    for entry in (str(root), str(root / 'scripts')):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    import dashboard
    import vault_readiness
    sys.stdout.write(build_document(dashboard, vault_readiness))
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()

