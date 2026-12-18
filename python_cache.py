"""Collect locked PyPI distributions as opaque files. Never import packages."""
import http.client
import json
import re
import time
from build_inventory import collect

import offline
from vault import git

URL = re.compile(r'https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{60}/([a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,200}\.(?:whl|tar\.gz|zip))')
MAX = 128 * offline.MIB


def priority(item):
    """Prefer common runtime wheels before spending a batch on other platforms."""
    name=item['filename']
    if name.endswith('-any.whl'):
        rank=0
    elif name.endswith('.whl') and name.count('-')>=4:
        tag,abi,platform=name[:-4].rsplit('-',3)[-3:]
        compatible=(tag in ('py3','cp312') or
                    (abi=='abi3' and re.fullmatch(r'cp3(?:[2-9]|1[0-2])',tag)))
        if compatible and 'manylinux' in platform and 'x86_64' in platform:
            rank=1
        elif compatible and 'macosx' in platform and ('arm64' in platform or 'universal2' in platform):
            rank=2
        else:
            rank=4
    else:
        rank=3
    return rank,item['size']


def inventory(path, oid, tree=None):
    return collect(path,oid,git,'uv.lock',parse,2000,tree)


def parse(lock,oid):
    entries={}
    skipped=0
    for package in lock['package']:
        source=package['source']
        if source in ({'editable':'.'},{'virtual':'.'}):
            continue
        if source.get('registry','').rstrip('/')!='https://pypi.org/simple':
            skipped+=1
            continue
        candidates=list(package.get('wheels',[]))
        if 'sdist' in package:
            candidates.append(package['sdist'])
        if not candidates:
            skipped+=1
        for dist in candidates:
            match=URL.fullmatch(dist.get('url',''))
            size=dist.get('size',0)
            if (not match or type(size)!=int or not 0<size<=MAX or
                not re.fullmatch('sha256:[0-9a-f]{64}',dist.get('hash','')) or
                re.match(r'(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])\.',match[1]) or
                len(entries)>=2000):
                skipped+=1
                continue
            previous=entries.get(match[1].lower())
            if previous and (previous['sha256']!=dist['hash'][7:] or previous['size']!=size):
                raise ValueError
            entries[match[1].lower()]=dict(filename=match[1],url=dist['url'],
                                           size=size,sha256=dist['hash'][7:])
    items=sorted(entries.values(),key=priority)
    return dict(commit=oid,items=items,skipped=skipped)


def capture(path,oid,check,report,tree=None):
    plan=inventory(path,oid,tree)
    if plan is None:
        return ''
    cache=path.parent.parent/'python-cache'
    cache.mkdir(exist_ok=True)
    deadline=time.monotonic()+120
    remaining=MAX
    saved=0
    for n,item in enumerate(plan['items']):
        report('Saving Python distributions',n,len(plan['items']))
        dest=cache/item['sha256']
        if offline.verified(dest,item):
            saved+=1
        elif item['size']<=remaining and time.monotonic()<deadline:
            check(item['size']+65536)
            remaining-=item['size']
            try:
                offline.store(dest,item,deadline)
                saved+=1
            except (OSError,ValueError,http.client.HTTPException):
                continue
    return f"Python · {saved} files saved · {len(plan['items'])-saved+plan['skipped']} outstanding"


def export(path,oid,z,check):
    try:
        plan=inventory(path,oid)
    except (ValueError,KeyError,TypeError,AttributeError,RecursionError):
        z.writestr('python/inventory.json',json.dumps({'error':'Unsupported uv.lock'}))
        return
    if plan is None:
        return
    cache=path.parent.parent/'python-cache'
    check(sum(i['size'] for i in plan['items'] if (cache/i['sha256']).is_file())+2*offline.MIB)
    for item in plan['items']:
        file=cache/item['sha256']
        item['saved']=file.is_file()
        if item['saved']:
            if not offline.verified(file,item):
                raise ValueError('Invalid Python distribution')
            z.write(file,'python/packages/'+item['filename'])
    z.writestr('python/inventory.json',json.dumps(plan,indent=2))
