"""Archive crates.io inputs pinned by Cargo.lock files without running Cargo."""
import json
import re
import time
from build_inventory import collect

import offline
from vault import git

PREFIX = 'https://static.crates.io/crates/'
REGISTRY = 'registry+https://github.com/rust-lang/crates.io-index'


def plan(path, oid, tree=None):
    return collect(path,oid,git,'Cargo.lock',parse,500,tree)


def parse(lock,oid):
    items={}
    skipped=0
    for entry in lock['package']:
        if 'source' not in entry:
            continue
        name,version,digest=entry['name'],entry['version'],entry.get('checksum','')
        if (entry['source']!=REGISTRY or not re.fullmatch('[A-Za-z0-9_-]{1,64}',name)
            or not re.fullmatch(r'[0-9][a-zA-Z0-9.+-]{0,95}',version)
            or not re.fullmatch('[0-9a-f]{64}',digest) or len(items)>=500):
            skipped+=1
            continue
        filename=f'{name}-{version}.crate'
        if filename in items and items[filename]['sha256']!=digest:
            raise ValueError
        items[filename]=dict(filename=filename,sha256=digest,url=PREFIX+name+'/'+filename)
    return dict(commit=oid,items=list(items.values()),skipped=skipped)


def folder(path):
    return path.parent.parent/'crate-cache'


def capture(path,oid,check,report,tree=None):
    data=plan(path,oid,tree)
    if data is None:
        return ''
    cache=folder(path)
    cache.mkdir(exist_ok=True)
    deadline=time.monotonic()+120
    remaining=128*offline.MIB
    saved=0
    for n,item in enumerate(data['items']):
        report('Saving Rust crates',n,len(data['items']))
        file=cache/item['sha256']
        if file.is_file():
            item['size']=file.stat().st_size
            if offline.verified(file,item):
                saved+=1
                continue
        if remaining<=0 or time.monotonic()>deadline:
            break
        try:
            with offline.request(item['url']) as response:
                size=int(response.headers['Content-Length'])
                if not 0<size<=min(remaining,32*offline.MIB):
                    continue
                check(size+65536)
                remaining-=size
                item['size']=size
                offline.store_response(response,file,item,deadline)
                saved+=1
        except (OSError,ValueError,TypeError,offline.http.client.HTTPException):
            continue
    missing=len(data['items'])+data['skipped']-saved
    return f'Rust · {saved} crates saved · {missing} outstanding'


def export(path,oid,z,check):
    try:
        data=plan(path,oid)
    except (ValueError,TypeError,KeyError,AttributeError):
        return
    if data is None:
        return
    files=[folder(path)/item['sha256'] for item in data['items']]
    check(sum(f.stat().st_size for f in files if f.is_file())+512*1024)
    for item in data['items']:
        file=folder(path)/item['sha256']
        item['saved']=False
        if file.is_file():
            item['size']=file.stat().st_size
            if not offline.verified(file,item):
                raise ValueError('Invalid crate')
            z.write(file,'cargo/'+item['filename'])
            item['saved']=True
    z.writestr('cargo/inventory.json',json.dumps(data,indent=2))
