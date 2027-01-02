#!/bin/sh
# Two disposable containers, one newly created volume, no network or published ports.
set -eu
image=${1:-localhost/repository-vault:0.7.1-preview}
TEST_PASSWORD=$(python3 -c "import secrets; print(secrets.token_hex(24))")
export TEST_PASSWORD
volume=$(docker volume create)
trap 'docker volume rm "$volume" >/dev/null' EXIT
for phase in first restart; do
  docker run --rm -i --network none --read-only --tmpfs /tmp --cap-drop ALL \
    --security-opt no-new-privileges --memory 512m --cpus 0.5 --pids-limit 64 \
    -v "$volume:/data" -e TEST_PASSWORD -e VAULT_MIN_FREE_GB=1 -e VAULT_SYNC_INTERVAL_HOURS=6 \
    "$image" python - "$phase" <<'PY'
import base64, os, secrets, ssl, subprocess, sys, time, http.client, re
from urllib.parse import urlencode
assert os.getuid() == 10001
first = sys.argv[1] == 'first'
reader_token=secrets.token_hex(32)
os.environ['VAULT_READER_TOKEN']=reader_token
os.environ['VAULT_SETUP_CODE'] = secrets.token_hex(24)
os.environ['VAULT_TLS_IP'] = '127.0.0.1'
password = os.environ['VAULT_SETUP_CODE'] if first else os.environ['TEST_PASSWORD']
auth = {'Authorization':'Basic '+base64.b64encode(('admin:'+password).encode()).decode()}
def request(headers, fields=None, target='/add'):
    c = http.client.HTTPSConnection('127.0.0.1',8080,context=context,timeout=4)
    if fields:
        c.request('POST',target,urlencode(fields),headers)
    else:
        c.request('GET','/' if target=='/add' else target,headers=headers)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data
import pathlib, sqlite3, resource
if not first:
    from vault import git, sync
    source = pathlib.Path('/tmp/source')
    source.mkdir()
    git(source,'init','-b','main')
    (source/'README.md').write_text('# Offline fixture')
    git(source,'add','README.md')
    git(source,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','fixture')
    git(source,'tag','v1')
    # Distinct tips trigger Git's compressed upload-pack request.
    for i in range(36):
        oid = git(source,'-c','user.name=Test','-c','user.email=test@example.invalid','commit-tree','HEAD^{tree}','-m',str(i)).strip()
        git(source,'branch',f'fixture-{i}',oid)
    with sqlite3.connect('/data/catalog.sqlite') as db:
        rid = db.execute('SELECT id FROM repos').fetchone()[0]
        stamp, _ = sync(pathlib.Path('/data/repos')/rid,str(source),fixture=True)
        db.execute("UPDATE repos SET last=?,job=NULL,status='Archived'",(stamp,))
proc = subprocess.Popen(['python','app.py'])
try:
    for _ in range(60):
        try:
            context = ssl.create_default_context(cafile='/data/tls.crt')
            assert request({})[0] == 401
            break
        except (FileNotFoundError,ConnectionRefusedError):
            time.sleep(.1)
    status, page = request(auth)
    assert status == 200 and b'value="6"' in page
    assert b"/rv.svg" in page and b"/apple-touch-icon.png" in page
    for icon in ("/rv.svg", "/favicon.png", "/apple-touch-icon.png"):
        assert request({},target=icon)[1] == pathlib.Path("/app"+icon).read_bytes()
    url = 'https://github.com/example/fixture.git'
    if first:
        assert b'Set up Repository Vault' in page
        code = re.search(rb'name="csrf" value="([^"]+)"',page)[1].decode()
        password = os.environ['TEST_PASSWORD']
        assert request(auth,dict(csrf=code,password=password,confirm=password,mode='shared',
                                 maximum=2,reserve=1,hours=6,warning=80),'/setup')[0]==303
        assert request(auth)[0]==401
        auth = {'Authorization':'Basic '+base64.b64encode(('admin:'+password).encode()).decode()}
        status,page=request(auth)
        assert status==200 and b'of 2 GB' in page
        token = re.search(rb'name="csrf" value="([^"]+)"',page)[1].decode()
        assert request(auth,dict(csrf=token,url=url))[0] == 303
    else:
        assert b'of 2 GB' in page
        assert b'example/fixture.git' in page and b'Automatic updates off' in page
        assert b'How to test offline' in page and b'BUILD-OFFLINE.txt' in page
        assert b'NOMAD AI indexing' in page and page.count(b'action="/export"')==1
        assert not pathlib.Path('/app/scripts/preview_readiness.py').exists()
        assert not pathlib.Path('/app/scripts/preview_assistant.py').exists()
        assert b'?tab=build#offline-assistant' in page
        import json,hashlib
        endpoint='/api/v1/repos/'+rid
        headers={'Authorization':'Bearer '+reader_token}
        assert request(headers)[0]==401
        assert request(auth,target=endpoint)[0]==401
        assert request(headers,target=endpoint)[0]==404
        csrf = re.search(rb'name="csrf" value="([^"]+)"',page)[1].decode()
        assert request(auth,dict(csrf=csrf,id=rid,shared='on'),'/share')[0]==303
        status,manifest=request(headers,target=endpoint)
        assert status==200 and json.loads(manifest)['snapshot']==stamp
        query=urlencode(dict(snapshot=stamp,ref='heads/main',path='README.md'))
        assert request(headers,target=endpoint+'/file?'+query)==(200,b'# Offline fixture')
        assert request(auth,dict(csrf=csrf,id=rid),'/share')[0]==303
        assert request(headers,target=endpoint)[0]==404
        import io,zipfile
        status,build=request(auth,target='/repo/'+rid+'?tab=build')
        assert status==200 and b'Source only' in build
        assert build.count(b'id="offline-assistant"')==1
        assert build.count(b'class="rv-a-goal ')==3
        assert b'class="rv-a-build"' not in build
        rev=re.search(rb'name="revision" value="([a-f0-9]+)"',build)[1].decode()
        status,body=request(auth,dict(csrf=csrf,id=rid,revision=rev),'/build-package')
        assert status==200
        with zipfile.ZipFile(io.BytesIO(body)) as backup:
            assert backup.read('source/README.md')==b'# Offline fixture'
            assert b'UNVERIFIED' in backup.read('BUILD-OFFLINE.txt')
        assert b'Clone Assistant' in request(auth,target='/repo/'+rid)[1]
        assert request(auth,target='/assistant.js')[0] == 200
        assert request(auth,target='/vault.crt')[1] == pathlib.Path('/data/tls.crt').read_bytes()
        fields = dict(csrf=csrf,id=rid,action='create',value='7')
        assert request(auth,dict(fields,csrf='bad'),'/clone-tokens')[0] == 403
        issued = json.loads(request(auth,fields,'/clone-tokens')[1])
        git_auth = {'Authorization':'Basic '+base64.b64encode(('vault:'+issued['token']).encode()).decode()}
        for url in ('/', '/settings', '/vault.crt', '/repo/'+rid, '/git/'+rid+'.git/git-receive-pack'):
            assert request(git_auth,target=url)[0] == 401
        assert request(git_auth,fields,'/clone-tokens')[0] == 401
        env = dict(os.environ,GIT_SSL_CAINFO="/data/tls.crt",GIT_TERMINAL_PROMPT="0",
                   GIT_CONFIG_COUNT="1",GIT_CONFIG_KEY_0="http.extraHeader",
                   GIT_CONFIG_VALUE_0="Authorization: "+git_auth["Authorization"])
        address = 'https://vault@127.0.0.1:8080/git/'+rid+'.git'
        subprocess.run(['git','clone',address,'/tmp/copy'],check=True,env=env,timeout=30)
        assert pathlib.Path('/tmp/copy/README.md').read_text() == '# Offline fixture'
        assert git('/tmp/copy','tag').strip() == 'v1'
        assert len(git('/tmp/copy','branch','-r','--list','origin/fixture-*').splitlines()) == 36
        assert subprocess.run(['git','-C','/tmp/copy','push','origin','HEAD:refs/heads/test'],
                              env=env,stderr=subprocess.PIPE,timeout=10).returncode != 0
        assert request(auth,dict(fields,action='revoke',value=issued['created']),'/clone-tokens')[0]==200
        assert request(git_auth,target='/git/'+rid+'.git/info/refs?service=git-upload-pack')[0]==401
    with open(f'/proc/{proc.pid}/status') as f:
        print([s.strip() for s in f if s.startswith(('VmRSS:', 'VmHWM:'))])
    print(sys.argv[1], 'OK')
finally:
    proc.terminate()
    proc.wait(timeout=5)
PY
done

# Stress the separate upload and download queues in the built image.
# The tmpfs size leaves room for the 1 GB admission reserve. RAM stays capped.
docker run --rm --network none --read-only --tmpfs /tmp:size=2g --cap-drop ALL \
  --security-opt no-new-privileges --memory 512m --cpus 0.5 --pids-limit 64 \
  -v "$PWD/tests:/app/tests:ro" -e VAULT_REQUIRE_MOUNT=0 \
  "$image" python -m unittest discover -s tests -p test_efficiency.py -v
