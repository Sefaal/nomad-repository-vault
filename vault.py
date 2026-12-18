"""Local Git archival engine; no checkout or execution of archived code."""
import tempfile, signal, time, threading
from progress import drain
import os, re, subprocess, uuid, pathlib, datetime, json, hashlib
from urllib.parse import urlsplit

HOSTS={'github.com','gitlab.com','codeberg.org'}
def validate_url(url):
    p=urlsplit(url)
    if any(ord(c) <= 32 or ord(c) == 127 for c in url) or p.scheme!='https' or p.netloc not in HOSTS or p.query or p.fragment or not re.fullmatch(r'/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+',p.path) or any(x in ('.','..') for x in p.path.split('/')):
        raise ValueError('Only public HTTPS repository URLs on approved hosts are supported')
    return url

def git(path,*args,local=False,check=None,alternate=None,report=None,batch_input=None):
    env={k:v for k,v in os.environ.items() if not k.startswith(('GIT_', 'VAULT_'))}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null',GIT_TERMINAL_PROMPT='0',GIT_ALLOW_PROTOCOL='file' if local else 'https')
    if alternate:
        env['GIT_ALTERNATE_OBJECT_DIRECTORIES'] = str(alternate)
    if report:
        env['LC_ALL'] = 'C'
    command = ['git','-c','core.hooksPath=/dev/null','-c','http.followRedirects=false','-c','credential.helper=','-c','gc.auto=0','-C',str(path),*args]
    if batch_input is not None:
        return subprocess.run(command,env=env,check=True,input=batch_input,capture_output=True,timeout=300).stdout
    if not check:
        return subprocess.run(command,env=env,check=True,capture_output=True,text=True,timeout=300).stdout
    # Long writes (fetch and bundle) run in their own process group.
    check()
    deadline = time.monotonic() + 300
    with subprocess.Popen(command, env=env, start_new_session=True,
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE if report else subprocess.DEVNULL) as proc:
        if report:
            reader = threading.Thread(target=drain,args=(proc.stderr,report),daemon=True)
            reader.start()
        try:
            while proc.poll() is None:
                try:
                    proc.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    check()
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(command, 300)
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise
        finally:
            if report:
                reader.join(timeout=2)
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, command)
    check()

def refs(path,prefix):
    return dict(line.split(' ',1) for line in git(path,'for-each-ref','--format=%(refname) %(objectname)',prefix).splitlines())

def sync(path, url, *, fixture=False, check=lambda extra=0: None, report=None):
    if not fixture:
        validate_url(url)
    check()
    path = pathlib.Path(path).absolute()
    path.mkdir(parents=True, exist_ok=True)
    if not (path/'HEAD').exists():
        git(path, 'init', '--bare')
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex
    stage = 'refs/staging/'
    objects = path/'objects'
    # Fetch into a disposable object database. Existing objects are read only.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        git(tmp, 'init', '--bare')
        if report:
            report('Connecting to repository')
        git(tmp, 'fetch', '--progress', '--no-tags', '--no-write-fetch-head', '--', url,
            '+refs/*:'+stage+'*', local=fixture, check=check, alternate=objects, report=report)
        if report:
            report("Saving snapshot")
        observed = refs(tmp, stage)
        current = refs(path, 'refs/current/')
        new = {'refs/current/'+r[len(stage):]:oid for r,oid in observed.items()}
        # Reserve room for loose refs and transaction locks before promotion.
        check(16384 * (len(observed) + len(current) + 1))
        incoming = pathlib.Path(tmp)/'objects'
        for file in incoming.glob('*/*'):
            if file.is_file() and file.parent.name != 'info':
                target = objects/file.relative_to(incoming)
                target.parent.mkdir(exist_ok=True)
                if not target.exists():
                    file.rename(target)
    commands = ['start']
    for r,oid in observed.items():
        commands.append('create refs/archive/'+stamp+'/'+r[len(stage):]+' '+oid)
    for r,oid in new.items():
        commands.append('update '+r+' '+oid)
    for r in current.keys()-new.keys():
        commands.append('delete '+r)
    commands += ['prepare','commit']
    env = {k:v for k,v in os.environ.items() if not k.startswith(('GIT_', 'VAULT_'))}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null')
    subprocess.run(['git','-c','core.hooksPath=/dev/null','-C',str(path),'update-ref','--stdin'],
                   input='\n'.join(commands)+'\n',text=True,check=True,capture_output=True,env=env,timeout=30)
    return stamp,len(observed)


def export_bundle(path,destination,check=None):
    destination=pathlib.Path(destination).absolute()
    if destination.exists(): raise FileExistsError(destination)
    git(path,'bundle','create',str(destination),'--glob=refs/current/*','--glob=refs/archive/*',check=check)
    git(path,'bundle','verify',str(destination))
    with destination.open('rb') as f: digest=hashlib.file_digest(f,'sha256').hexdigest()
    return {'sha256':digest,'current':refs(path,'refs/current/'),'refs':refs(path,'refs/archive/')}
def small_blobs(path, requests):
    """Read at most 16 size-checked Git blobs at once, without a checkout."""
    import io
    for start in range(0,len(requests),16):
        chunk=requests[start:start+16]
        ids=list(dict.fromkeys(oid for _,oid in chunk))
        if not all(re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?',oid) for oid in ids):
            raise ValueError('Invalid object ID')
        def batch(flag,objects):
            data=('\n'.join(objects)+'\n').encode('ascii')
            return git(path,'--no-replace-objects','cat-file',flag,batch_input=data)
        sizes={}
        for oid,line in zip(ids,batch('--batch-check',ids).splitlines(),strict=True):
            key,kind,length=line.split()
            if key.decode()!=oid or kind!=b'blob':
                raise ValueError('Unexpected object')
            if 0<=int(length)<=131072:
                sizes[oid]=int(length)
        contents={}
        if sizes:
            stream=io.BytesIO(batch('--batch',sizes))
            for oid,size in sizes.items():
                if stream.readline()!=f'{oid} blob {size}\n'.encode():
                    raise ValueError('Unexpected blob header')
                contents[oid]=stream.read(size)
                if stream.read(1)!=b'\n':
                    raise ValueError('Truncated blob')
        for name,oid in chunk:
            yield name,contents.get(oid,b'')
