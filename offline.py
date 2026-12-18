"""Static PlatformIO inventory and bounded Arduino Library Manager downloads."""
import gzip
import hashlib
import json
import os
import re
import http.client
import tempfile
import time
import urllib.request
import io
from pathlib import Path

from storage import StorageFull
from vault import git

MIB = 1024 * 1024
INDEX = 'https://downloads.arduino.cc/libraries/library_index.json.gz'
PREFIX = 'https://downloads.arduino.cc/libraries/github.com/'
SPEC = re.compile(r'([\w-]+)/([\w .+-]+?)\s*@\s*([~^]?)(\d+\.\d+\.\d+)', re.ASCII)
LIMIT = 64 * MIB


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError('Unexpected redirect')


def request(url, timeout=12):
    return urllib.request.build_opener(NoRedirect()).open(url, timeout=timeout)


def declarations(data, bundled=()):
    active = False
    for raw in data.decode('utf-8-sig', 'replace').splitlines():
        line = re.split(r'\s+[;#]', raw, 1)[0].strip()
        if not line or line.startswith((';','#')):
            continue
        if line.startswith('[') or '=' in line:
            key, _, line = line.partition('=')
            active = key.strip().lower() == 'lib_deps'
        if active:
            for item in line.split(','):
                item = item.strip()
                if not item or re.fullmatch(r'\$\{[^}]+\.lib_deps\}', item):
                    continue
                match = SPEC.fullmatch(item)
                if match:
                    owner, name, op, version = match.groups()
                    yield f'{owner}/{name} @ {op}{version}'
                elif re.fullmatch(r'[\w-]{1,64}/[\w.+-]{1,96}',item,re.ASCII):
                    yield 'Unversioned · '+item
                elif re.fullmatch(r'[\w .+-]{1,96}', item, re.ASCII):
                    yield item
                elif item.startswith('file://') and item[7:] in bundled:
                    yield 'In source · '+item.split('/')[-1]
                elif re.fullmatch(r'https://github\.com/[\w-]+/[\w.-]+(?:[/#][\w./+-]+)?',item,re.ASCII):
                    yield 'GitHub · '+item.split('/')[3]+'/'+item.split('/')[4].split('#')[0]+' · '+hashlib.sha256(item.encode()).hexdigest()[:8]
                else:
                    # Do not copy arbitrary Git URLs, local paths or embedded credentials.
                    yield 'Local path' if item.startswith(('file://','symlink://')) else 'Other declaration'


def inventory(path, oid):
    if not git(path,'ls-tree',oid,'--','platformio.ini'):
        return None
    items = {}
    total = count = 0
    partial = False
    tree = git(path,'ls-tree','-r','-z',oid).split('\0')
    bundled = {line.partition('\t')[2].rsplit('/',1)[0] for line in tree
               if line.startswith('100') and line.endswith(('/library.properties','/library.json'))
               and re.fullmatch(r'[\w./+-]+',line.partition('\t')[2],re.ASCII)}
    targets = set()
    for line in tree:
        meta, _, filename = line.partition('\t')
        if filename.split('/')[-1] != 'platformio.ini':
            continue
        mode, kind, blob = meta.split()
        if kind != 'blob' or mode == '120000':
            partial = True
            continue
        if count >= 160 or total >= 3*MIB or len(items) >= 192:
            partial = True
            break
        size = int(git(path,'cat-file','-s',blob))
        if size > 256*1024:
            partial = True
            continue
        count += 1
        total += size
        data = git(path,'cat-file','blob',blob).encode()
        for target in re.findall(rb'(?m)^[ \t]*\[env:([a-zA-Z0-9_][a-zA-Z0-9_.-]{0,99})\]',data):
            if len(targets)>=2048:
                partial=True
                break
            targets.add(target.decode())
        for spec in declarations(data,bundled):
            if len(spec)>180 or len(items)>=192:
                partial = True
                break
            status = 'Needs review'
            if spec.startswith('Unversioned · '):
                status = 'No version specified · resolve with PlatformIO'
            elif spec.startswith('In source · '):
                status = 'Source directory present'
            elif spec.startswith('GitHub · '):
                status = 'Fetch with PlatformIO'
            elif spec in ('Wire','SPI','SubGhz'):
                status = 'Check board framework'
            items[spec] = {'spec':spec, 'status':status}
    return dict(commit=oid, configs=count, targets=sorted(targets,key=lambda t:(t.lower(),t)), truncated=partial, items=list(items.values()))


def versions(value):
    if not re.fullmatch(r'\d{1,6}\.\d{1,6}\.\d{1,6}',value):
        raise ValueError
    return tuple(map(int,value.split('.')))


def accepts(base, op, version):
    if not op:
        return version == base
    n = 2 if op == '~' else 1 if base[0] else 2 if base[1] else 3
    return version >= base and version[:n] == base[:n]


def index_entries(stream):
    # Parse one JSON entry at a time. The full expanded index exceeds 60 MB.
    decoder = json.JSONDecoder()
    buf = ''
    first = True
    total = 0
    with gzip.GzipFile(fileobj=stream) as zipped, io.TextIOWrapper(zipped) as src:
        while True:
            chunk = src.read(65536)
            total += len(chunk)
            if total > 96*MIB or len(buf)>MIB:
                raise ValueError
            buf = (buf+chunk).lstrip()
            if first:
                header = re.match(r'\{\s*"libraries"\s*:\s*\[',buf)
                if not header:
                    raise ValueError
                buf = buf[header.end():]
                first = False
            pos = 0
            while True:
                while pos<len(buf) and buf[pos] in ' ,\r\n\t':
                    pos += 1
                if pos==len(buf) or buf[pos]==']':
                    break
                try:
                    record,pos = decoder.raw_decode(buf,pos)
                except ValueError:
                    break
                yield record
            buf = buf[pos:]
            if not chunk:
                if not re.fullmatch(r'\]\s*\}\s*',buf):
                    raise ValueError
                return


def matches(items, stream):
    wanted = {}
    for item in items:
        match = SPEC.fullmatch(item['spec'])
        if match:
            owner,name,op,base = match.groups()
            wanted.setdefault((owner.lower(),name.lower()),[]).append((item,op,versions(base)))
            item['status'] = 'No Arduino match'
    for entry in index_entries(stream):
        url = entry.get('url','')
        if not url.startswith(PREFIX):
            continue
        owner,_,filename = url[len(PREFIX):].partition('/')
        targets = wanted.get((owner.lower(),entry['name'].lower()))
        if not targets or not re.fullmatch(r'[a-zA-Z0-9_.+-]+\.zip',filename):
            continue
        if not re.fullmatch('SHA-256:[0-9a-f]{64}',entry.get('checksum','')):
            continue
        try:
            version = versions(entry['version'])
        except ValueError:
            continue
        for item,op,base in targets:
            if accepts(base,op,version) and ('version' not in item or versions(item['version'])<version):
                item.update(version=entry['version'],size=int(entry['size']),url=url,
                            sha256=entry['checksum'][8:],status='Pending')


def verified(file, item):
    if not file.is_file() or file.stat().st_size != item['size']:
        return False
    with file.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256']


def cache_dir(path):
    return path.parent.parent/'arduino-cache'


def store(file, item, deadline):
    with request(item["url"]) as response:
        store_response(response,file,item,deadline)


def store_response(response,file,item,deadline):
    with tempfile.TemporaryDirectory(dir=file.parent) as tmpdir, (Path(tmpdir)/'part').open('wb') as tmp:
        digest = hashlib.sha256()
        read=getattr(response,'read1',response.read)
        while block := read(128*1024):
            if time.monotonic()>deadline:
                raise TimeoutError('File transfer deadline exceeded')
            if tmp.tell()+len(block)>item['size']:
                raise ValueError
            digest.update(block)
            tmp.write(block)
        if tmp.tell()!=item['size'] or digest.hexdigest()!=item['sha256']:
            raise ValueError
        tmp.flush()
        os.replace(tmp.name,file)


def capture(path,oid,check,report,manual=False):
    plan = inventory(path,oid)
    if not plan:
        return None
    folder = cache_dir(path)
    folder.mkdir(exist_ok=True)
    report('Matching Arduino libraries')
    deadline = time.monotonic()+120
    items = plan['items']
    if any(SPEC.fullmatch(i['spec']) for i in items):
        with request(INDEX) as stream:
            matches(items,stream)
    remaining = LIMIT
    downloads=[i for i in items if 'sha256' in i]
    for n,item in enumerate(downloads):
        report('Saving Arduino libraries',n,len(downloads))
        file = folder/item['sha256']
        if verified(file,item):
            item['status']='Saved'
        elif item['size']>LIMIT:
            item['status']='Over 64 MiB · manual download'
        elif item['size']>16*MIB and not manual:
            item['status']='Large library · retry manually'
        elif not 0<item['size']<=remaining or time.monotonic()>deadline:
            item['status']='Download limit'
        else:
            try:
                check(item['size']+65536)
                remaining -= item['size']
                store(file,item,deadline)
                item['status']='Saved'
            except StorageFull:
                item['status']='Storage limit'
            except (OSError,ValueError,http.client.HTTPException):
                item['status']='Download or checksum failed'
    report('Finalizing library report')
    data=json.dumps(plan)
    check(len(data)+4096)
    with tempfile.TemporaryDirectory(dir=path) as temp:
        tmp=Path(temp)/'plan'
        tmp.write_text(data)
        os.replace(tmp,path/'offline.json')
    return summary(plan)


def summary(plan):
    saved=sum(i['status']=='Saved' for i in plan['items'])
    unique=len({i['sha256'] for i in plan['items'] if i['status']=='Saved'})
    bundled=sum(i['status']=='Source directory present' for i in plan['items'])
    failed=sum('sha256' in i and i['status']!='Saved' for i in plan['items'])
    external=sum(i['status'] in ('Fetch with PlatformIO','No Arduino match') for i in plan['items'])
    framework=sum(i['status']=='Check board framework' for i in plan['items'])
    other=len(plan['items'])-saved-bundled-failed-external-framework
    return f'Arduino · {unique} ZIPs saved · {saved} entries matched · {bundled} in source · {failed} ZIPs outstanding · {external} external · {framework} framework checks · {other} unresolved'


def load(path,oid):
    try:
        plan=json.loads((path/'offline.json').read_text())
        if plan['commit']==oid:
            return plan
    except (OSError,ValueError,KeyError):
        pass
    return None
