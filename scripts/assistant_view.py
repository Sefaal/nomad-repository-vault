"""Render the interactive offline build assistant for a repository card.

This module is a pure, standard-library-only server-side renderer. It
exposes::

    assistant_html(row, names, plan=None, *, busy=False, has_selection=False)
        -> str

and a ``STYLES`` string for the scoped CSS it relies on. It composes output
from the four existing assistant helpers without modifying them:

* :func:`decision` from :mod:`scripts.offline_assistant`
* :func:`requirements` from :mod:`scripts.assistant_requirements`
* :func:`steps` from :mod:`scripts.assistant_steps`
* :func:`platform_steps` from :mod:`scripts.assistant_platforms`

The result is a standalone ``<section class="rv-assistant">`` with native
``<details>``/``<summary>`` disclosures for the three goals (use, preserve,
build). No scripts, forms, links, inline handlers or element IDs are
emitted, so any number of cards can coexist without duplicate IDs. All
dynamic data (including build targets) is HTML-escaped.
"""

import html
import sys
from pathlib import Path

_root = Path(__file__).resolve().parents[1]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from scripts.assistant_help import troubleshooting
from scripts.assistant_reports import report_help
from scripts.assistant_platforms import platform_steps  # noqa: E402
from scripts.assistant_requirements import requirements  # noqa: E402
from scripts.assistant_steps import steps  # noqa: E402
from scripts.offline_assistant import decision  # noqa: E402

__all__ = ['STYLES', 'assistant_html']

_GOALS = ('use', 'preserve', 'build')
_GOAL_LABELS = {'use': 'Use', 'preserve': 'Preserve', 'build': 'Build'}
_MAX_TARGETS = 20


def _esc(value):
    """HTML-escape any value (None-safe, quotes escaped too)."""
    return html.escape('' if value is None else str(value), quote=True)


def _render_body(body):
    """Split a step body into escaped prose and selectable command blocks.

    Lines indented in the source text are treated as command lines and are
    grouped into a ``<code class="rv-a-cmd">`` block; the rest becomes
    ``<p>`` prose. Everything is HTML-escaped.
    """
    parts = []
    text = []
    cmds = []

    def close_text():
        if text:
            parts.append('<p>' + _esc(' '.join(text)) + '</p>')
            del text[:]

    def close_cmds():
        if cmds:
            parts.append('<code class="rv-a-cmd">' + _esc('\n'.join(cmds)) + '</code>')
            del cmds[:]

    for line in (body or '').splitlines():
        if not line.strip():
            continue
        if line[:1] in (' ', '\t'):
            close_text()
            cmds.append(line.strip())
        else:
            close_cmds()
            text.append(line.strip())
    close_text()
    close_cmds()
    return ''.join(parts)


def _goal_details(goal, info, extra=''):
    name = _GOAL_LABELS[goal]
    label = 'Offline build assistant - %s - %s' % (name, info['heading'])
    return (
        '<details class="rv-a-goal rv-a-goal-%s" aria-label="%s">'
        '<summary><span class="rv-a-goal-name">%s</span>'
        '<span class="rv-a-goal-state">%s</span></summary>'
        '<p class="rv-a-next">%s</p>%s</details>'
    ) % (goal, _esc(label), _esc(name), _esc(info['heading']),
         _esc(info['next_step']), extra)


def _help_panel(title, entries):
    items = ''.join('<li><b>%s</b><p>%s</p></li>' % (_esc(name), _esc(text))
                    for name, text in entries)
    return ('<details class="rv-a-platform"><summary>%s</summary>'
            '<ul class="rv-a-plain">%s</ul></details>') % (_esc(title), items)


def _build_guidance(names, plan, has_selection):
    """Preparation steps, bounded target list, and per-platform guides."""
    parts = ['<div class="rv-a-build">']

    parts.append('<h4 class="rv-a-h">Preparation and offline testing</h4>')
    parts.append('<ol class="rv-a-steps">')
    for title, body in steps(has_selection=has_selection):
        parts.append('<li><b class="rv-a-step-title">%s</b>%s</li>'
                     % (_esc(title), _render_body(body)))
    parts.append('</ol>')

    parts.append('<h4 class="rv-a-h">Supported targets</h4>')
    records = list(requirements(names, plan) or [])
    if records:
        shown = records[:_MAX_TARGETS]
        remaining = len(records) - len(shown)
        parts.append('<ul class="rv-a-reqs">')
        for rec in shown:
            parts.append(
                '<li class="rv-a-req">'
                '<b class="rv-a-req-system">%s</b> &middot; '
                '<code class="rv-a-target">%s</code>'
                '<p class="rv-a-req-tools">%s</p>'
                '<code class="rv-a-cmd">%s</code>'
                '</li>'
                % (_esc(rec.get('system')), _esc(rec.get('target')),
                   _esc(rec.get('tools')), _esc(rec.get('check'))))
        parts.append('</ul>')
        if remaining > 0:
            noun = 'target' if remaining == 1 else 'targets'
            parts.append('<p class="rv-a-more">%d more %s not listed here; '
                         'the complete list is in BUILD-OFFLINE.txt in the '
                         'package.</p>' % (remaining, noun))
    else:
        parts.append('<p class="rv-a-fallback">No supported build manifest was '
                     'detected, so there is no supported target list. Review '
                     'the saved source, the README and any build instructions '
                     'manually before attempting an offline build. An empty '
                     'list is not a pass verdict.</p>')

    parts.append('<h4 class="rv-a-h">Prepare a separate offline test machine</h4>')
    for key, label in (('windows', 'Windows'), ('macos', 'macOS'),
                       ('linux', 'Linux')):
        items = ''.join('<li>%s</li>' % _esc(step)
                        for step in platform_steps(key))
        parts.append('<details class="rv-a-platform">'
                     '<summary>%s</summary>'
                     '<ol class="rv-a-plain">%s</ol></details>'
                     % (_esc(label), items))
    parts.append(_help_panel('How to read a verification report', report_help()))
    parts.append(_help_panel('Troubleshoot an offline build', troubleshooting()))
    parts.append('</div>')
    return ''.join(parts)


def assistant_html(row, names, plan=None, *, busy=False, has_selection=False):
    """Return a standalone ``<section class="rv-assistant">`` HTML string.

    ``row`` follows the same shape the other readiness helpers accept (at
    least ``row['last']`` and ``row['coverage']``). ``names`` is the
    repository file list and ``plan`` is the saved build plan (or None).
    Only eligible build decisions include preparation guidance.
    """
    infos = {goal: decision(row, goal, busy=busy) for goal in _GOALS}
    parts = ['<section class="rv-assistant" '
             'aria-label="Offline build assistant"><b class="rv-a-title">What do you want to do?</b>']
    for goal in _GOALS:
        extra = ''
        if goal == 'build' and infos[goal]['can_prepare']:
            extra = _build_guidance(names, plan, has_selection)
        parts.append(_goal_details(goal, infos[goal], extra))
    parts.append('</section>')
    return ''.join(parts)


STYLES = """
.rv-assistant{box-sizing:border-box;max-width:100%;margin:14px 0;padding:16px;border:1px solid #304652;border-radius:14px;background:#182832;color:#eff6f8;font-size:15px;line-height:1.55;overflow-wrap:anywhere}
.rv-assistant .rv-a-title{display:block;color:#84e6c3;font-size:1.05rem}
.rv-assistant .rv-a-build{padding:0 12px 10px}
.rv-assistant .rv-a-goal{margin:10px 0;border:1px solid #304652;border-radius:10px;background:#14232c}
.rv-assistant summary{cursor:pointer;padding:10px 12px;color:#b4c8d5;overflow-wrap:anywhere}
.rv-assistant summary::marker,.rv-assistant summary::-webkit-details-marker{color:#ffad60}
.rv-assistant summary:hover{color:#eff6f8;background:#213742}
.rv-assistant summary:focus-visible{outline:2px solid #84e6c3;outline-offset:2px;color:#eff6f8}
.rv-assistant .rv-a-goal[open]>summary{border-bottom:1px solid #304652}
.rv-assistant .rv-a-goal-name{font-weight:700;color:#edf6f8;display:inline-block;min-width:6em;margin-right:8px}
.rv-assistant .rv-a-goal-state{color:#b4c8d5}
.rv-assistant .rv-a-next{margin:10px 12px 14px;color:#b4c8d5;overflow-wrap:anywhere}
.rv-assistant .rv-a-h{margin:16px 0 4px;font-size:1rem;color:#84e6c3;overflow-wrap:anywhere}
.rv-assistant .rv-a-steps,.rv-assistant .rv-a-plain{margin:8px 0;padding-left:1.4em;overflow-wrap:anywhere}
.rv-assistant .rv-a-reqs{list-style:none;margin:8px 0;padding:0;overflow-wrap:anywhere}
.rv-assistant li{margin:6px 0;color:#b4c8d5;overflow-wrap:anywhere}
.rv-assistant .rv-a-req{padding:9px 0;border-bottom:1px solid #304652}
.rv-assistant .rv-a-req:last-child{border-bottom:none}
.rv-assistant .rv-a-req-system{color:#edf6f8}
.rv-assistant .rv-a-target,.rv-assistant .rv-a-cmd{box-sizing:border-box;display:inline-block;max-width:100%;user-select:text;-webkit-user-select:text;background:#101a21;border:1px solid #304652;border-radius:6px;padding:2px 6px;font:13px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:#95cfff;white-space:pre-wrap;overflow-wrap:anywhere}
.rv-assistant .rv-a-req .rv-a-cmd{display:block;margin-top:6px;padding:8px 10px}
.rv-assistant .rv-a-req-tools{margin:6px 0 0}
.rv-assistant .rv-a-more{margin:10px 0 0;color:#b4c8d5}
.rv-assistant .rv-a-fallback{margin:10px 0 0;color:#ffbe86}
.rv-assistant .rv-a-platform{margin:8px 0;border:1px solid #304652;border-radius:10px;background:#101a21}
.rv-assistant .rv-a-platform summary{padding:8px 10px;font-weight:600;color:#edf6f8}
@media(max-width:700px){.rv-assistant{padding:14px}.rv-assistant summary{padding:9px 10px}}
"""
