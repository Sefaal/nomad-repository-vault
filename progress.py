"""Ephemeral, single-worker progress. Never forward raw Git messages."""
import re
import threading
from html import escape

_lock = threading.Lock()
_active = None
_PHASES = {
    b'Counting objects': 'Counting objects',
    b'Compressing objects': 'Compressing objects',
    b'Receiving objects': 'Downloading Git objects',
    b'Unpacking objects': 'Unpacking Git objects',
    b'Resolving deltas': 'Reconstructing changes',
    b'Checking connectivity': 'Checking history',
}
_LINE = re.compile(rb'^(?:remote: )?([A-Za-z ]+):\s*(\d{1,3})%\s*\((\d{1,12})/(\d{1,12})\)')


def drain(pipe, report):
    # Git separates live updates with carriage returns, often across reads.
    pending = b''
    while data := pipe.read1(8192):
        *lines, pending = re.split(rb'[\r\n]',pending+data)
        pending = pending[:512]
        for line in lines:
            match = _LINE.match(line)
            if match and match[1] in _PHASES:
                done,total = int(match[3]),int(match[4])
                if 0 <= done <= total and total:
                    report(_PHASES[match[1]],done,total)


def reporter(repo_id):
    def report(label, done=None, total=None):
        global _active
        with _lock:
            _active = (repo_id,label,done,total) if label else None
    return report


def snapshot(row):
    with _lock:
        active = _active
    if active and active[0] == row['id']:
        _,label,done,total = active
    elif row['status'] in ('Queued','Checking','Syncing'):
        label,done,total = row['status'],None,None
    else:
        return None
    return dict(label=label,done=done,total=total)


def render(row):
    item = snapshot(row)
    if not item:
        return ''
    label,done,total = item['label'],item['done'],item['total']
    value = ''
    detail = ''
    if total:
        value = f'value="{done}" max="{total}"'
        detail = f'{done*100//total}% · {done:,} of {total:,}'
    return f"""<div class="transfer" role="status">
      <div class="line"><b>{escape(label)}</b><span>{detail}</span></div>
      <progress aria-label="{escape(label)}" {value}></progress></div>"""
