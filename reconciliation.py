"""Read-only snapshots of NOMAD's stored files. Empty results can mean an outage."""
import hashlib
import http.client
from html import escape
from pathlib import PurePosixPath
import threading
import time

import coordination

_lock = threading.Lock()
_cache = {}
INTERVAL = 30
PREFIX = 'Submitted to NOMAD. Check Knowledge Base for completion · '


def inventory(origin):
    files = coordination.read_status(origin, '/api/rag/files', 6*1024*1024)['files']
    jobs = coordination.read_status(origin, '/api/rag/active-jobs')
    if not isinstance(files,list) or not files or len(files)>=10000 or not isinstance(jobs,list):
        raise ValueError
    records = {}
    for row in files:
        name = PurePosixPath(row['source']).name
        if not name or row.get('fileName',name)!=name or 'state' not in row:
            raise ValueError
        if name.startswith('vault-'):
            state = row['state']
            if state=='indexed' and type(row.get('active')) is not bool:
                state='unknown'
            if state=='indexed' and row.get('active') is False:
                state='inactive'
            if state not in ('indexed','inactive','failed','processing','queued'):
                state='unknown'
            records[name] = state if name not in records else 'unknown'
    for job in jobs:
        name = job['fileName']
        if not isinstance(name,str) or not name:
            raise ValueError
        records[name]='processing'
    return records


def refresh(origin,force=False):
    """One bounded read per interval across tabs. Never do I/O inside a DB transaction."""
    if not _lock.acquire(False):
        return None
    try:
        now=time.monotonic()
        stamp,previous,_,_=snapshot(origin)
        if not force and stamp and now-stamp<INTERVAL:
            return previous
        try:
            records=inventory(origin)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, http.client.HTTPException, RecursionError):
            records=None
        _cache[origin]=(time.monotonic(),records,previous,time.strftime('%H:%M:%S UTC',time.gmtime()))
        return records
    finally:
        _lock.release()


def snapshot(origin):
    return _cache.get(origin,(0,None,None,''))


def invalidate(origin):
    with _lock:
        _cache.pop(origin,None)


def compare(receipts,snap):
    _,records,previous,_=snap
    counts={}
    missing={}
    issues=[]
    if records is None:
        return counts,missing,issues
    # Require evidence from the same topic before treating absences as recoverable.
    reliable=previous is not None and time.monotonic()-snap[0]<2*INTERVAL and any(
        name in records and name in previous for name in receipts.values())
    reliable=reliable and not any(state in ('queued','processing') for state in records.values())
    for key,name in receipts.items():
        state=records.get(name,'unconfirmed')
        if state=='unconfirmed' and reliable and name not in previous:
            state='missing'
            missing[key]=name
        counts[state]=counts.get(state,0)+1
        if state!='indexed':
            issues.append((name,state))
    return counts,missing,issues


def signature(missing):
    return hashlib.sha256(repr(sorted(missing.items())).encode()).hexdigest()


def panel(receipts,snap,total,rid,topic,digest,token,can_retry):
    stamp,records,_,checked=snap
    if not receipts:
        return ''
    if records is None:
        return '<p>NOMAD indexing · '+('Status unavailable. Retrying automatically.' if stamp else 'Checking stored files…')+'</p>'
    counts,missing,issues=compare(receipts,snap)
    if not can_retry and missing:
        counts['unconfirmed']=counts.get('unconfirmed',0)+counts.pop('missing')
        issues=[(name,'unconfirmed' if state=='missing' else state) for name,state in issues]
    indexed=counts.pop('indexed',0)
    inactive=counts.pop('inactive',0)
    confirmed=indexed+inactive
    text=f'<p><strong>{confirmed} of {total} indexed in NOMAD</strong> · {indexed} active'
    if inactive:
        text+=f' · {inactive} inactive'
    for state,count in sorted(counts.items()):
        label='awaiting confirmation' if state=='unconfirmed' else state
        text+=f' · {count} {label}'
    text+=f' · Checked {checked}</p><progress aria-label="Indexed in NOMAD" value="{confirmed}" max="{total}"></progress>'
    if issues:
        if counts.get("failed"):
            text+="<p>NOMAD reported failure. Check the file in Knowledge Base for details.</p>"
        text+='<details class="index-issues"><summary>Check individual files</summary><ul>'
        text+=''.join(f'<li>{escape(name)} · {state}</li>' for name,state in issues)
        text+='</ul></details>'
    if can_retry and missing:
        text+=f"""<form method="post" action="/retry-missing">
        <input type="hidden" name="csrf" value="{escape(token)}"><input type="hidden" name="id" value="{rid}">
        <input type="hidden" name="topic" value="{topic}"><input type="hidden" name="digest" value="{digest}">
        <input type="hidden" name="selection" value="{signature(missing)}">
        <label><input type="checkbox" name="approve" required> I checked NOMAD and want to restore the missing files listed above.</label>
        <button class="secondary">Retry missing files</button></form>"""
    return text
