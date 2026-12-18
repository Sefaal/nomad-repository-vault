"""Read public GitHub release metadata and cache digest-verified assets."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
import hashlib
import json
import os
import re
import tempfile
import stat
import time
import urllib.error
import urllib.request
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

import offline
from vault import refs
from storage import StorageFull

LIMIT=128*offline.MIB
MAX_PASSES=32
TRANSFERS=2
SOCKET_TIMEOUT=30
FILE_TIMEOUT=300
BATCH_SECONDS=120
NAME=re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9._+-]{0,159}')
DIGEST=re.compile('[a-f0-9]{64}')


def read_index(path):
    file=path/'release-files'/'index.json'
    return json.loads(file.read_text()) if file.exists() else {}


class StopRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def download(url):
    try:
        return urllib.request.build_opener(StopRedirect()).open(url,timeout=SOCKET_TIMEOUT)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code not in (301,302,303,307,308):
            raise
        location=exc.headers.get('Location','')
        parsed=urlsplit(location)
        if parsed.scheme!='https' or parsed.netloc!='release-assets.githubusercontent.com':
            raise ValueError('Unexpected asset host')
        return offline.request(location,timeout=SOCKET_TIMEOUT)


def rank(tag, published):
    # A product prefix groups releases like server-v1.2 and server-v1.3.
    match=re.fullmatch(r'(?:([a-zA-Z_][\w.-]*?)[-_])?[vV]?(\d+(?:\.\d+)*)',tag)
    if match:
        return match[1] or '',tuple(map(int,match[2].split('.')))
    if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ',published or ''):
        return None,published
    return None


def select_tags(releases,index):
    dates={item['tag']:item.get('published_at') for item in index.values()}
    dates.update({tag:r.get('published_at') for tag,r in releases.items()})
    families=defaultdict(list)
    for tag,published in dates.items():
        parsed=rank(tag,published)
        if parsed:
            family,order=parsed
            families[family].append((order,tag))
    keep=set(releases)
    retire={}
    for group in families.values():
        group.sort(reverse=True)
        if len(group)>2:
            newest=frozenset(tag for _,tag in group[:2])
            for _,tag in group[2:]:
                keep.discard(tag)
                retire[tag]=newest
    return keep,retire


def prune(index,retire,completed):
    # Never infer deletion just because a tag disappeared from a paginated feed.
    retired=set()
    for key,item in list(index.items()):
        replacements=retire.get(item['tag'])
        if replacements and replacements.issubset(completed):
            retired.add(item['sha256'])
            del index[key]
    return retired.difference(item['sha256'] for item in index.values())


def capture(path,url,check,report):
    return capture_batch(path,url,check,report)[0]


# The single archive worker can resume a download across many bounded passes.
# Forget prior checks on every fresh sync, manual retry or process restart.
_continuations = {}


def verified_for_pass(file, item, checks):
    try:
        info=file.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_size!=item['size']:
        return False
    signature=(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    digest=item['sha256']
    if checks.get(digest)==signature:
        return True
    if not offline.verified(file,item):
        return False
    if len(checks)<4096:
        checks[digest]=signature
    return True


def capture_batch(path,url,check,report,attempt=1,retain_two=True,policy=None):
    """Return public status and whether a bounded continuation can make progress."""
    expected,checks=_continuations.pop(path,(None,{}))
    if attempt==1 or expected!=attempt:
        checks={}
    match=re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)',url.removesuffix('.git'),re.ASCII)
    if not match:
        return '',False
    prefix='refs/current/tags/'
    tags={ref[len(prefix):] for ref in refs(path,prefix)}
    if not tags:
        return 'No Git tags for release matching',False
    repo=match[1]
    report('Checking GitHub releases')
    with offline.request(f'https://api.github.com/repos/{repo}/releases?per_page=6',timeout=SOCKET_TIMEOUT) as response:
        raw=response.read(8*offline.MIB+1)
    if len(raw)>8*offline.MIB:
        raise ValueError
    folder=path/'release-files'
    folder.mkdir(exist_ok=True)
    index=read_index(path)
    batches=[]
    skipped=0
    releases={r['tag_name']:r for r in json.loads(raw)
              if not r['draft'] and not r['prerelease'] and r['tag_name'] in tags
              and r['assets'] and NAME.fullmatch(r['tag_name'])}
    keep,retire=select_tags(releases,index) if retain_two else (set(releases),{})
    outstanding={}
    for tag,release in releases.items():
        if tag not in keep:
            continue
        outstanding[tag]=len(release['assets'])
        batch=[]
        batches.append(batch)
        for asset in release['assets']:
            name=asset['name']
            algorithm,_,digest=(asset.get('digest') or '').partition(':')
            size=asset['size']
            url=asset['browser_download_url']
            if (not NAME.fullmatch(name) or not NAME.fullmatch(tag) or tag=='..' or
                algorithm!='sha256' or not DIGEST.fullmatch(digest) or not 0<size<=LIMIT or
                url.lower()!=f'https://github.com/{repo}/releases/download/{tag}/{name}'.lower() or
                not url.endswith(f'/releases/download/{tag}/{name}')):
                skipped+=1
                continue
            item=dict(tag=tag,name=name,size=size,sha256=digest)
            key=hashlib.sha256(json.dumps(item,sort_keys=True).encode()).hexdigest()
            # Preserve keys used by the previous index format.
            item['published_at']=release.get('published_at')
            batch.append((key,item,url))
    # Share a bounded pass between release families instead of starving later tags.
    queue=[entry for group in zip_longest(*batches) for entry in group if entry]
    remaining=LIMIT
    deadline=None
    saved=added=failed=0
    reason=''
    def record(key,item):
        nonlocal saved
        index[key]=item
        saved+=1
        outstanding[item['tag']]-=1
        report('Release files verified',saved,len(queue))

    def fetch(url,file,item):
        file_deadline=time.monotonic()+FILE_TIMEOUT
        with download(url) as response:
            offline.store_response(response,file,item,file_deadline)

    pending_files={}
    def flush(pool):
        nonlocal reason,added,failed
        if not pending_files:
            return
        if policy and not policy()[0]:
            reason='downloads paused'
            pending_files.clear()
            return
        try:
            check(sum(entries[0][1]['size']+65536 for entries in pending_files.values()))
        except StorageFull:
            reason='storage limit'
            pending_files.clear()
            return
        report('Saving release files',saved,len(queue))
        futures=[(pool.submit(fetch,entries[0][2],file,entries[0][1]),entries)
                 for file,entries in pending_files.items()]
        pending_files.clear()
        for future,entries in futures:
            try:
                future.result()
            except urllib.error.HTTPError as exc:
                failed+=1
                if exc.code in (403,429):
                    reason='GitHub access or rate limit'
            except (TimeoutError,urllib.error.URLError,ConnectionError,offline.http.client.HTTPException):
                if reason!='GitHub access or rate limit':
                    reason='connection interrupted'
            except (ValueError,OSError):
                failed+=1
            else:
                added+=1
                for key,item,_ in entries:
                    record(key,item)

    with ThreadPoolExecutor(max_workers=TRANSFERS) as pool:
        for key,item,url in queue:
            file=folder/item['sha256']
            if verified_for_pass(file,item,checks):
                record(key,item)
                continue
            if reason:
                continue
            if file in pending_files:
                if item['size']==pending_files[file][0][1]['size']:
                    pending_files[file].append((key,item,url))
                else:
                    failed+=1
                continue
            if item['size']>remaining:
                reason='batch size limit'
                continue
            if deadline is None:
                deadline=time.monotonic()+BATCH_SECONDS
            if time.monotonic()>=deadline:
                reason='batch time limit'
                continue
            remaining-=item['size']
            pending_files[file]=[(key,item,url)]
            if len(pending_files)==TRANSFERS:
                flush(pool)
        flush(pool)
    completed={tag for tag,count in outstanding.items() if count==0}
    if policy:
        active,keep_two=policy()
        if not active or not keep_two:
            retire={}
    retired=prune(index,retire,completed)
    data=json.dumps(index)
    check(len(data)+4096)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        file=Path(tmp)/'index'
        file.write_text(data)
        with file.open('rb') as handle:
            os.fsync(handle.fileno())
        os.replace(file,folder/'index.json')
    if retired:
        # Make the reduced index durable before removing any archive bytes.
        fd=os.open(folder,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        for digest in retired:
            if DIGEST.fullmatch(digest):
                (folder/digest).unlink(missing_ok=True)
    pending=len(queue)-saved
    summary=f'GitHub · {saved} release files verified · {pending} pending · {skipped} unsupported'
    if failed:
        summary+=f' · {failed} download or checksum failures'
    if reason:
        summary+=' · '+reason if reason!='batch time limit' else ' · Scheduled batch break'
    resume=bool(added and pending and reason in ('batch size limit','batch time limit','connection interrupted'))
    if reason=='connection interrupted' and attempt<3:
        resume=True
    if pending and not resume:
        summary+=' · Paused. Choose Resume releases to retry.'
    if resume and attempt<MAX_PASSES and len(_continuations)<4:
        _continuations[path]=(attempt+1,checks)
    return summary,resume


def panel(path,fields):
    rows=[]
    for key,item in read_index(path).items():
        if not DIGEST.fullmatch(key):
            continue
        rows.append(f"""<form class="line asset" method="post" action="/release-file">{fields}
        <input type="hidden" name="asset" value="{key}">
        <b>{escape(item['tag'])} · {escape(item['name'])}</b>
        <button class="secondary">Download · {item['size']/1048576:.1f} MiB</button></form>""")
    if not rows:
        return ''
    return f"""<details id="releases" open><summary>Saved release files · {len(rows)}</summary>

    <label>Filter by filename or version<input type="search" id="asset-search" placeholder="Search saved files"></label>
    <p id="asset-count" role="status"></p>
    <p>Check the version and compatibility before use. Release files can differ from the current source.</p>
    {''.join(rows)}</details>"""


def get(path,key):
    item=read_index(path)[key]
    if not DIGEST.fullmatch(item['sha256']) or not NAME.fullmatch(item['name']):
        raise ValueError
    file=path/'release-files'/item['sha256']
    if not offline.verified(file,item):
        raise ValueError
    return file,item['name']


def page_content(path,row,csrf):
    from progress import render,scheduled_wait
    fields=f'<input type="hidden" name="csrf" value="{escape(csrf)}"><input type="hidden" name="id" value="{escape(row["id"])}">'
    saved=panel(path,fields)
    if not row['url'].startswith('https://github.com/'):
        return '<p>Release downloads currently support public GitHub repositories.</p>'+saved
    disabled='disabled' if scheduled_wait(row) or row['status'] in ('Syncing','Queued','Checking') else ''
    status=(row['coverage'] or '').partition(' · GitHub · ')[2]
    action='Resume releases' if re.search(r'\b[1-9]\d* pending',status) else 'Check releases'
    return f"""<p>Published files are separate from source and build dependencies.
    Check the release version and compatibility before use.</p>
    <div id="checks" role="status">{render(row) or escape(status or 'No release check recorded.')}</div>
    <form class="actions" method="post" action="/releases">{fields}
    <button {disabled}>{action}</button></form>
    <details><summary>Release settings</summary>
    <form method="post" action="/release-settings">{fields}
    <p><label><input type="checkbox" name="release_auto" {'checked' if row['release_auto'] else ''}> Download releases when syncing source</label></p>
    <p><label><input type="checkbox" name="retain_two" {'checked' if row['retain_two'] else ''}> Keep two versions per release family</label></p>
    <p>Older versions are removed only after both replacements verify. Turn retention off to keep all saved versions.
    Each check examines six recent GitHub releases. Turning downloads off stops queued batches after active files finish. Saved files stay available. Manual checks still work.</p>
    <button>Save release settings</button></form></details>
    {saved or '<p>No release files saved yet.</p>'}"""
