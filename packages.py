"""Archive integrity-pinned npm registry files without invoking a package manager."""
import base64
import hashlib
import hmac
import http.client
import json
import os
import re
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

from library import primary, tips
from storage import StorageFull
from vault import git

HOST = 'registry.npmjs.org'
LIMIT = 128 * 1024**2
MAX_PACKAGES = 500


def lockfile(path):
    names = tips(path)
    ref = primary(names)
    if not ref:
        return None
    oid = names[ref]
    target = oid+':package-lock.json'
    if not git(path,'ls-tree',oid,'--','package-lock.json'):
        return None
    if int(git(path,'cat-file','-s',target)) > 2*1024**2:
        raise ValueError
    lock = json.loads(git(path,'cat-file','blob',target))
    if lock.get('lockfileVersion') not in (2,3) or not isinstance(lock.get('packages'),dict):
        raise ValueError
    return ref, oid, lock


def plan(lock):
    downloads = {}
    for key, item in lock['packages'].items():
        if not key:
            continue
        url = item.get('resolved','')
        integrity = item.get('integrity','')
        if not re.fullmatch(r'https://registry\.npmjs\.org/(?:@[\w.-]+/)?[\w.-]+/-/[\w.+-]+\.tgz',url,re.ASCII):
            raise ValueError
        if '..' in url.split('/') or not integrity.startswith('sha512-'):
            raise ValueError
        digest = base64.b64decode(integrity[7:],validate=True)
        if len(digest)!=64:
            raise ValueError
        name = digest.hex()+'.tgz'
        downloads[name] = url.split(HOST,1)[1]
        item['resolved'] = 'file:vault-packages/'+name
    if len(downloads)>MAX_PACKAGES:
        raise ValueError
    # npm 7+ uses the packages map. Remove legacy v2 remote URLs.
    lock.pop('dependencies',None)
    lock['lockfileVersion'] = 3
    return downloads


def fetch(dest, route, check, remaining, deadline):
    client = http.client.HTTPSConnection(HOST,timeout=12)
    try:
        client.request('GET',route)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError
        digest = hashlib.sha512()
        with tempfile.NamedTemporaryFile(dir=dest.parent) as output:
            while chunk := response.read(256*1024):
                if time.monotonic()>deadline or output.tell()+len(chunk)>remaining:
                    raise ValueError
                if output.tell() % (4*1024**2)==0:
                    check(min(remaining-output.tell(),4*1024**2))
                output.write(chunk)
                digest.update(chunk)
            if not hmac.compare_digest(digest.hexdigest(),dest.stem):
                raise ValueError
            output.flush()
            check()
            os.link(output.name,dest)
            return output.tell()
    finally:
        client.close()


def capture(path, check, report=None):
    try:
        entry = lockfile(path)
        if not entry:
            return None
        ref, oid, lock = entry
        downloads = plan(lock)
        cache = path/'vault-packages'
        cache.mkdir(exist_ok=True)
        marker = cache/(oid+'.json')
        if marker.is_file():
            return f'npm · {len(downloads)} packages cached'
        deadline = time.monotonic()+120
        remaining = LIMIT
        for i,(name,route) in enumerate(downloads.items()):
            if report:
                report('Caching npm packages',i,len(downloads))
            dest = cache/name
            if not dest.exists():
                remaining -= fetch(dest,route,check,remaining,deadline)
        metadata = json.dumps(dict(ref=ref,commit=oid,lock=lock,files=list(downloads))).encode()
        check(len(metadata)+4096)
        with tempfile.NamedTemporaryFile(dir=cache) as ready:
            ready.write(metadata)
            ready.flush()
            os.link(ready.name,marker)
        return f'npm · {len(downloads)} packages cached'
    except StorageFull:
        return 'npm incomplete · storage limit'
    except Exception:
        return 'npm incomplete · check lock format, integrity, limits or connectivity'


def package_zip(path, package, check):
    names = tips(path)
    oid = names[primary(names)]
    cache = path/'vault-packages'
    meta = json.loads((cache/(oid+'.json')).read_text())
    lock = json.dumps(meta['lock'],indent=2).encode()
    files = [cache/name for name in meta['files'] if re.fullmatch('[0-9a-f]{128}\\.tgz',name)]
    if len(files)!=len(meta['files']):
        raise ValueError
    check(sum(f.stat().st_size for f in files)+len(lock)+1024*1024)
    with ZipFile(package,'w') as z:
        z.writestr('offline-package-lock.json',lock)
        z.writestr('BUILD.txt',f"""For a disposable source copy at commit {oid} ({meta['ref']}).
Verify the project and dependencies before use. Extract this ZIP separately.
Copy vault-packages into the project root and replace package-lock.json in
that copy with offline-package-lock.json. With compatible Node.js and npm 9+
in an isolated offline build environment, try npm ci --offline --ignore-scripts.
No toolchain is included. Installation and compilation have not been tested.
Never run untrusted builds on the Vault server.
""")
        for f in files:
            z.write(f,'vault-packages/'+f.name)
            check()
