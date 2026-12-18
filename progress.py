"""Ephemeral, single-worker progress. Never forward raw Git messages."""
import re
import threading
import time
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


def readiness(row):
    """Summarize the last scan. No checkout, filesystem scan or inferred build pass."""
    scan=(row['coverage'] or '').partition(' · GitHub · ')[0]
    libraries=row['arduino'] or ''
    npm=row['packages'] or ''
    combined=' '.join((scan,libraries,npm))
    if 'storage limit' in combined.lower():
        return 'Incomplete','Check available space and storage limits before retrying.','missing'
    if 'incomplete' in combined.lower() or re.search(r'\b[1-9]\d* (?:ZIPs )?outstanding',combined):
        return 'Incomplete','Recheck dependencies and review any remaining gaps in the ZIP inventories.','missing'
    if not scan or scan=='Dependency scan pending':
        return 'Scan needed','Open Offline build to check dependencies.','warn'
    if scan=='No recognized build manifest' and not libraries and not npm:
        return 'Source only','Check the project instructions for build requirements.',''
    if re.search(r'\b[1-9]\d* (external|framework checks|unresolved)',libraries):
        return 'Preparation required','Review the library list and use the ZIP guide to prepare the targets you need.','warn'
    return 'Preparation required','Follow the ZIP guide and test your build offline on a separate computer.',''


def readiness_html(row):
    label,hint,color=readiness(row)
    return f'<p><b class="{color}">Offline build · {label}</b><br>{hint}</p>'


def coverage_html(value):
    scan,sep,assets=(value or 'Dependency scan pending').partition(' · GitHub · ')
    result='<p>'+escape(scan)+'</p>'
    if sep:
        complete=re.fullmatch(r'\d+ release files verified · 0 pending · 0 unsupported',assets)
        color='ok' if complete else 'warn'
        result+=f'<p class="{color}">GitHub · {escape(assets)}</p>'
    return result


def scheduled_wait(row):
    return ('automatic' in row.keys() and row['automatic'] and row['due'] is not None
            and row['due']<=time.time() and row['status'] not in ('Queued','Syncing','Checking'))


def snapshot(row):
    with _lock:
        active = _active
    if active and active[0] == row['id']:
        _,label,done,total = active
    elif scheduled_wait(row):
        label,done,total='Queued · scheduled update',None,None
    elif row['status'] in ('Queued','Checking','Syncing'):
        label,done,total = row['status'],None,None
        if label=='Queued' and 'job' in row.keys() and row['job']=='delete':
            label='Queued · delete repository'
        if label=='Queued' and 'job' in row.keys() and (row['job'] or '').startswith('release:'):
            label='Queued · resume release downloads'
    else:
        return None
    return dict(label=label,done=done,total=total)


def render(row,position=None):
    item = snapshot(row)
    if not item:
        return ''
    label,done,total = item['label'],item['done'],item['total']
    if position:
        label+=f' · #{position} in line'
    value = ''
    detail = ''
    if total:
        value = f'value="{done}" max="{total}"'
        detail = f'{done*100//total}% · {done:,} of {total:,}'
    return f"""<div class="transfer" role="status">
      <div class="line"><b>{escape(label)}</b><span>{detail}</span></div>
      <progress aria-label="{escape(label)}" {value}></progress></div>"""
