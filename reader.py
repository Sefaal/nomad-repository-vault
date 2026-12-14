"""Read-only file access to explicitly shared, archived Git snapshots."""
import hmac
import json
import os
import re
import subprocess
from urllib.parse import parse_qs, urlsplit

from vault import git, refs

MAX_BYTES = 16 * 1024**2


def authorized(header):
    token = os.getenv('VAULT_READER_TOKEN','')
    return len(token)>=32 and hmac.compare_digest(header.encode(),('Bearer '+token).encode())


def read(db, root, target):
    url = urlsplit(target)
    match = re.fullmatch(r'/api/v1/repos/([0-9a-f]{32})(/file)?',url.path)
    if not match:
        raise ValueError
    with db() as c:
        row = c.execute('SELECT url,last FROM repos WHERE shared=1 AND id=?',(match[1],)).fetchone()
    if not row or not row['last']:
        raise ValueError
    repo = root/'repos'/match[1]
    query = parse_qs(url.query)
    stamp = query.get('snapshot',[row['last']])[0]
    if not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}',stamp):
        raise ValueError
    prefix = 'refs/archive/'+stamp+'/'
    available = {r[len(prefix):]:oid for r,oid in refs(repo,prefix).items()
                 if r.startswith((prefix+'heads/',prefix+'tags/'))}
    if not available:
        raise ValueError
    if not match[2]:
        return 'application/json', json.dumps(dict(source=row['url'],snapshot=stamp,refs=available)).encode()
    if 'snapshot' not in query:
        raise ValueError
    oid = available[query['ref'][0]]
    name = query['path'][0]
    if any(s in ('','.','..') for s in name.split('/')) or '\0' in name:
        raise ValueError
    result = git(repo,'--literal-pathspecs','ls-tree','-z',oid,'--',name)
    meta, filename = result.partition('\t')[::2]
    mode, kind, blob = meta.split()
    if filename!=name+'\0' or mode not in ('100644','100755') or kind!='blob':
        raise ValueError
    if int(git(repo,'cat-file','-s',blob))>MAX_BYTES:
        raise ValueError
    data = subprocess.check_output(['git','-C',str(repo),'cat-file','blob',blob],
        env={'PATH':os.environ['PATH'],'GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_NOSYSTEM':'1'},
        timeout=20,stderr=subprocess.DEVNULL)
    return 'application/octet-stream', data
