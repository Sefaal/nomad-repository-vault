"""Readiness assessment for saved Vault repositories.

This module turns the *saved* evidence on a repository row into a single,
precedence-ordered readiness state plus a short label, the dependency and
hint (reused from :mod:`progress`), a short GitHub-release label, and a
non-negative pending count.  It is pure and standard-library only: no
checkouts, no network, no side effects.

Precedence (highest first):

    busy  > unsaved > blocked > scan > releases > source > review

* ``busy``     -- an update/sync is running; stale scan details are suppressed.
* ``unsaved``  -- no successful sync has been recorded yet.
* ``blocked``  -- the dependency scan reports an incomplete/broken dependency.
* ``scan``     -- no usable dependency scan is available yet.
* ``releases`` -- the build is fine but GitHub releases are pending,
                  unsupported or failed.
* ``source``   -- no recognized build manifest and no packages to prepare.
* ``review``   -- nothing is structurally missing; the build still needs an
                  offline review.  This is *not* a ready/pass state.

GitHub release evidence is independent of build evidence: it is reported for
every saved state and, when it shows a problem, it outranks ``source``/
``review``.
"""
import re
from html import escape

import progress

# Separator between the dependency-scan half and the GitHub release half of the
# stored ``coverage`` value (see ``release_files.py`` and ``progress.py``).
_SEP = ' · GitHub · '

# Counters that may appear in the GitHub suffix, in the order they are
# reported by ``release_files.check_releases``.
_COUNTS = (
    ('verified', r'([0-9]{1,9}) release files verified'),
    ('pending', r'([0-9]{1,9}) pending'),
    ('unsupported', r'([0-9]{1,9}) unsupported'),
    ('failed', r'([0-9]{1,9}) download or checksum failures'),
)

# Release labels that represent a *good* (non-gap) outcome.
_RELEASE_OK = ('Listed files verified', 'None listed')

# One short, plain label per state.  None of these claim a ready/pass result.
_LABELS = {
    'busy': 'In progress',
    'unsaved': 'Awaiting sync',
    'blocked': 'Blocked',
    'scan': 'Scan needed',
    'releases': 'Releases need attention',
    'source': 'Source only',
    'review': 'Needs review',
}


def _release_counts(coverage):
    """Recognize complete counters only. Never infer success from partial evidence."""
    suffix = (coverage or '').partition(_SEP)[2]
    counts = dict.fromkeys(key for key, _ in _COUNTS)
    for part in suffix.split(' · '):
        for key, pattern in _COUNTS:
            match = re.fullmatch(pattern, part)
            if match:
                if counts[key] is not None:
                    return None
                counts[key] = int(match[1])
                break
        else:
            if re.search('pending|verified|unsupported|failures', part, re.I):
                return None
    return counts


def _release_label(counts):
    """Short human label for the release evidence described by *counts*."""
    if counts is None:
        return 'Unknown'
    issues = []
    if (counts['pending'] or 0) > 0:
        issues.append('%d pending' % counts['pending'])
    if (counts['unsupported'] or 0) > 0:
        issues.append('%d unsupported' % counts['unsupported'])
    if (counts['failed'] or 0) > 0:
        issues.append('%d download failures' % counts['failed'])
    if issues:
        return ' · '.join(issues)
    if any(counts[k] is None for k in ('verified', 'pending', 'unsupported')):
        # No issues, but the verified count was absent, so we cannot claim the
        # listed files were verified.
        return 'Unknown'
    if counts['verified'] > 0:
        return 'Listed files verified'
    return 'None listed'


def _has_release_issue(counts):
    """True when the release evidence reports pending/unsupported/failed."""
    if counts is None:
        return False
    return ((counts['pending'] or 0) > 0
            or (counts['unsupported'] or 0) > 0
            or (counts['failed'] or 0) > 0)


def assess(row, busy=False):
    """Classify a repository row into a readiness state.

    ``row`` may be a ``dict`` or a ``sqlite3.Row``.  Only ``row['last']``,
    ``row['coverage']`` (via :mod:`progress`) and, for saved rows, the release
    half of ``coverage`` are consulted.  Returns a dict with keys ``state``,
    ``label``, ``dependency``, ``hint``, ``release`` and ``pending``.
    """
    if busy:
        # An update is running: do not surface any (possibly stale) scan data.
        return dict(state='busy', label=_LABELS['busy'], dependency='', hint='',
                    release='', pending=0)
    if not row['last']:
        # Never synced successfully: there is no evidence to show yet.
        return dict(state='unsaved', label=_LABELS['unsaved'], dependency='',
                    hint='', release='', pending=0)

    dependency, hint, _ = progress.readiness(row)
    counts = _release_counts(row['coverage'])
    release = _release_label(counts)
    pending = counts['pending'] if (counts and counts['pending'] is not None) else 0
    if pending < 0:
        pending = 0

    if dependency == 'Incomplete':
        state = 'blocked'
    elif dependency == 'Scan needed':
        state = 'scan'
    elif _has_release_issue(counts):
        state = 'releases'
    elif dependency == 'Source only':
        state = 'source'
    else:
        state = 'review'
    return dict(state=state, label=_LABELS[state], dependency=dependency,
                hint=hint, release=release, pending=pending)


def gap_notes(row, busy=False):
    """Return a list of short strings describing what is still missing."""
    info = assess(row, busy=busy)
    if info['state'] == 'busy':
        return ['Update in progress']
    if info['state'] == 'unsaved':
        return ['No successful sync recorded']
    notes = []
    if info['hint']:
        notes.append(info['hint'])
    scan = (row['coverage'] or '').partition(_SEP)[0]
    for language, unit in [('Rust', 'crates'), ('Python', 'files')]:
        match = re.search(rf'(?:^| · ){language} · [0-9]+ {unit} saved · ([1-9][0-9]{{0,8}}) outstanding(?: · |$)', scan)
        if match:
            notes.append(f'Review {language} inventory · {match[1]} {unit} outstanding')
    libraries = scan + ' · ' + (row['arduino'] or '')
    for label in ('ZIPs outstanding', 'external', 'unresolved'):
        match = re.search(rf'(?:^| · )([1-9][0-9]{{0,8}}) {label}(?: · |$)', libraries)
        if match:
            notes.append(f'Review Arduino libraries · {match[1]} {label}')
    if 'incomplete' in (row['packages'] or '').lower() or 'npm incomplete' in scan.lower():
        notes.append('Review incomplete npm packages before building offline.')
    return notes[:5]


def badge_html(row, busy=False):
    info = assess(row, busy)
    label = escape(info['label'])
    return (f'<span class="rv-readiness-badge vr vr-{info["state"]}" '
            f'aria-label="Offline readiness · {label}">Offline · {label}</span>')


def panel_html(row, csrf, busy=False, *, include_badge=True):
    info = assess(row, busy)
    parts = ['<section class="rv-readiness vr-panel"><h3>Offline readiness</h3>',
             badge_html(row, busy) if include_badge else ""]
    if info['state'] in ('busy', 'unsaved'):
        message = ('Wait for the current update to finish.' if busy else
                   'Complete the first download to check offline availability.')
        return ''.join(parts) + '<p>' + message + '</p></section>'
    rid = row['id'] if 'id' in row.keys() else None
    valid = isinstance(rid, str) and re.fullmatch('[a-f0-9]{32}', rid)
    url = row['url'] if 'url' in row.keys() else ''
    def link(title, suffix=''):
        return f'<a href="/repo/{rid}{suffix}">{title}</a>' if valid else title
    parts.extend(['<dl>', '<dt>'+link('Source')+'</dt><dd>Successful sync recorded</dd>',
                  '<dt>'+link('Dependencies', '?tab=build')+'</dt><dd>'+escape(info['dependency'])+'</dd>',
                  '<dt>'+link('Releases', '?tab=releases')+'</dt><dd>'+escape(info['release'])+'</dd>',
                  '<dt>Offline build</dt><dd>Try a build offline before relying on it.</dd>',
                  '<dt>Recovery</dt><dd>Verify a restore separately after exporting.</dd></dl>',
                  '<ul>'])
    parts.extend('<li>'+escape(note)+'</li>' for note in gap_notes(row))
    parts.append('</ul>')
    if valid:
        parts.append('<p>'+link('Open offline build assistant', '?tab=build#offline-assistant')+'</p>')
    parts.append('''<details class="rv-test-guide"><summary>How to test offline</summary>
      <p>Only need to run the app? Check Releases for a compatible download.
      If you only want to read the code, keep the saved source. Build from source
      when you need to turn the code into a working program yourself.</p>
      <ol>
        <li>While online, open Offline builds, review missing items and download the offline build package.</li>
        <li>On a separate test computer, verify the ZIP, extract it into a new folder and open
        <code>BUILD-OFFLINE.txt</code>. Review the code and run only trusted tools.
        Follow the preparation steps while connected. Keep the whole folder.</li>
        <li>At that computer, turn off Wi-Fi, unplug Ethernet and disconnect any other network access.
        Leave the Vault server connected. For a virtual machine, disconnect its network adapter.</li>
        <li>Follow the offline steps in the guide for your target. If a download is requested,
        reconnect to prepare the missing item, then disconnect and try again.</li>
        <li>Reconnect after the test. If a report was created, open <code>report.json</code> under
        View offline test results in Offline builds. A pass covers only the check you ran.
        Keep your tools and test the resulting program where applicable.</li>
      </ol></details>''')
    if valid and isinstance(csrf, str) and csrf.strip():
        actions = [('/export', 'Download recovery ZIP')]
        if info['pending'] and isinstance(url, str) and url.startswith('https://github.com/'):
            actions.append(('/releases', 'Resume release downloads (internet required)'))
        for route, label in actions:
            parts.append(f'<form method="post" action="{route}">'
                         f'<input type="hidden" name="csrf" value="{escape(csrf)}">'
                         f'<input type="hidden" name="id" value="{rid}">'
                         f'<button class="secondary">{label}</button></form>')
    return ''.join(parts) + '</section>'


STYLES = """
.rv-readiness-badge{display:inline-block;max-width:100%;padding:2px 8px;border:1px solid #304652;border-radius:999px;background:#14232c;color:#b4c8d5;font-size:.78rem;font-weight:600;line-height:1.4;overflow-wrap:anywhere}
.rv-readiness-badge.vr-busy{background:rgba(149,207,255,.14);color:#95cfff;border-color:rgba(149,207,255,.42)}
.rv-readiness-badge.vr-unsaved{background:rgba(180,200,213,.14);color:#b4c8d5;border-color:rgba(180,200,213,.42)}
.rv-readiness-badge.vr-blocked{background:rgba(255,151,157,.14);color:#ff979d;border-color:rgba(255,151,157,.42)}
.rv-readiness-badge.vr-scan{background:rgba(255,190,134,.14);color:#ffbe86;border-color:rgba(255,190,134,.42)}
.rv-readiness-badge.vr-releases{background:rgba(255,190,134,.14);color:#ffbe86;border-color:rgba(255,190,134,.42)}
.rv-readiness-badge.vr-source{background:rgba(149,207,255,.14);color:#95cfff;border-color:rgba(149,207,255,.42)}
.rv-readiness-badge.vr-review{background:rgba(132,230,195,.14);color:#84e6c3;border-color:rgba(132,230,195,.42)}
.rv-readiness{box-sizing:border-box;max-width:100%;margin:14px 0;padding:16px;border:1px solid #304652;border-radius:14px;background:#182832;color:#eff6f8;font-size:15px;line-height:1.55;overflow-wrap:anywhere}
.rv-readiness h3{margin:0 0 12px;font-size:1.05rem;color:#eff6f8;overflow-wrap:anywhere}
.rv-readiness dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 16px;margin:0}
.rv-readiness dt{margin:0;color:#b4c8d5;font-weight:600;overflow-wrap:anywhere}
.rv-readiness dd{margin:0;color:#eff6f8;overflow-wrap:anywhere}
.rv-readiness ul{margin:14px 0 0;padding:0 0 0 20px;list-style:disc}
.rv-readiness li{margin:5px 0;color:#b4c8d5;overflow-wrap:anywhere}
.rv-readiness a{color:#84e6c3;text-underline-offset:2px;overflow-wrap:anywhere}
.rv-test-guide{margin:12px 0;border-top:1px solid #304652;padding-top:8px}
.rv-readiness .rv-test-guide summary{color:#84e6c3;cursor:pointer;font-weight:600}
.rv-test-guide ol{padding-left:1.4em}
.rv-readiness form{display:flex;flex-wrap:wrap;gap:10px 12px;margin:14px 0 0}
.rv-readiness button{min-height:44px}
.rv-readiness a:focus-visible,.rv-readiness button:focus-visible{outline:2px solid #84e6c3;outline-offset:2px}
@media(max-width:560px){.rv-readiness{padding:14px}.rv-readiness dl{grid-template-columns:1fr;gap:2px}.rv-readiness dt{margin-top:8px}.rv-readiness form{gap:8px}}
"""
