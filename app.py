"""Single-process LAN preview. Use behind TLS for non-loopback access."""
import ssl, re, hashlib
import coordination
import reconciliation
import knowledge
import nomad_files
import enrichment
import assistant_jobs
import clone_access
from progress import snapshot
from activity import suggestion
import reader
from preferences import Settings, form_page, storage_panel, provision_tls
from urllib.parse import urlsplit
from library import browse, tips, primary
import build_package
import build_selection
from storage import usage
from clone import serve
from packages import package_zip
from storage import Budget, StorageFull, setting
import tempfile, zipfile, json, shutil, subprocess
from dashboard import dashboard
import os, sqlite3, threading, time, secrets, hmac, html, base64, uuid, pathlib, logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from vault import export_bundle, validate_url
ROOT=pathlib.Path(os.environ.get('VAULT_DATA','data')).absolute()
if os.environ.get('VAULT_REQUIRE_MOUNT')=='1' and not os.path.ismount(ROOT):
 # Bind mounts may share a device. Linux lists them separately in mountinfo.
 if str(ROOT) not in [line.split()[4] for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()]:
  raise SystemExit('Missing Vault data mount')
BUDGET=Budget.configured(ROOT)
HOURS=setting('VAULT_SYNC_INTERVAL_HOURS',24,720)
TOKEN=secrets.token_urlsafe(32)
LOCK=threading.Lock()
# Only the dashboard estimate may be stale. Admission always measures current use.
_panel_lock=threading.Lock()
_panel_usage=(0,0)
def shared_estimate():
 global _panel_usage
 with _panel_lock:
  expires,total=_panel_usage
  if time.monotonic()>=expires:
   total=sum(usage(ROOT/name) for name in ("arduino-cache","crate-cache","python-cache","checkpoints")
             if (ROOT/name).is_dir())
   _panel_usage=(time.monotonic()+15,total)
  return total

def db():
 c=sqlite3.connect(ROOT/'catalog.sqlite',timeout=15); c.row_factory=sqlite3.Row; return c
import recovery
import release_files
from jobs import remove_archive, migrate, run_one, search, waiting
def restore_interrupted_delete(c):
 parent=ROOT/'repos'
 if parent.is_symlink(): return
 for rid, in c.execute('SELECT id FROM repos'):
  if not re.fullmatch('[a-f0-9]{32}',rid): continue
  staged=parent/('.deleting-'+rid)
  original=parent/rid
  if staged.is_dir() and not staged.is_symlink() and not os.path.lexists(original):
   staged.rename(original)

with db() as c:
 recovery.checkpoint(c,ROOT)
 migrate(c)
 clone_access.migrate(c)
 restore_interrupted_delete(c)
 c.execute("UPDATE submissions SET state='Upload interrupted. Check NOMAD before retrying.' WHERE state='Sending to NOMAD…'")
 c.execute(f"PRAGMA user_version={recovery.SCHEMA}")
SETTINGS=Settings(db,BUDGET,HOURS)
BUDGET=SETTINGS.budget
HOURS=SETTINGS.values['hours']
AI_URL=assistant_jobs.endpoint(os.getenv('VAULT_NOMAD_URL',''))
READERS=threading.BoundedSemaphore(2)

AI_GATE=coordination.Gate()

def run_topic(task):
 # Zero signals successful progress with more work in this topic.
 while True:
  delay=task()
  if delay:
   return delay

def ai_worker():
 tasks=[lambda: assistant_jobs.process(db,SETTINGS,AI_URL,AI_GATE),
        lambda: enrichment.process(db,SETTINGS,AI_URL,ROOT,AI_GATE)]
 while True:
  try:
   wait=run_topic(lambda: knowledge.dispatch(db,ROOT,AI_URL,AI_GATE)) if not SETTINGS.setup else 15
   delay=min(wait,*(run_topic(task) for task in tasks))
   tasks.reverse()
  except Exception:
   logging.warning('AI queue paused')
   delay=60
  time.sleep(delay)

def worker():
 while True:
  try:
   if not SETTINGS.setup: run_one(db, ROOT, BUDGET, LOCK)
  except Exception:
   logging.exception('Worker error')
  time.sleep(2)

class Handler(BaseHTTPRequestHandler):
 timeout=30
 def log_request(self,*args):
  pass  # Never log URLs or credentials.
 def auth(self):
  self.first=SETTINGS.setup
  if not self.first and isinstance(getattr(self,'connection',None),ssl.SSLSocket):
   git_route=re.fullmatch(r'/git/([a-f0-9]{32})[.]git/(?:info/refs[?]service=git-upload-pack|git-upload-pack)',self.path)
   if git_route:
    with db() as c:
     if clone_access.authorized(c,self.headers.get('Authorization',''),git_route[1]):
      return True
  if SETTINGS.authorized(self.headers.get('Authorization','')) and self.first==SETTINGS.setup:
   return True
  # Drain small denied forms so an unread TLS record cannot mask the 401.
  if getattr(self,'command',None)=='POST' and not self.headers.get('Transfer-Encoding'):
   length=self.headers.get('Content-Length','')
   if re.fullmatch('[0-9]{1,4}',length) and int(length)<=8192:
    self.rfile.read(int(length))
  self.send_response(401); self.send_header('Content-Length','0'); self.send_header('WWW-Authenticate','Basic realm="Repository Vault"'); self.end_headers(); return False
 def reply(self,body,status=200,mime="text/html; charset=utf-8"):
  if AI_URL and not SETTINGS.setup and mime.startswith('text/html') and '<footer>' in body:
   body=body.replace('<footer>', '<script defer src="/ai-status.js"></script><footer><span id="ai-state" role="status">AI · Checking…</span>',1)
  self.send_response(status); self.send_header('Content-Type',mime); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Security-Policy',"default-src 'none'; img-src 'self'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"); self.end_headers(); self.wfile.write(body.encode())
 def repository(self,post=False):
  try:
   url=urlsplit(self.path)
   match=re.fullmatch(r'/git/([a-f0-9]{32})\.git/(info/refs|git-upload-pack)',url.path)
   if match:
    if (post and (match[2]!='git-upload-pack' or url.query)) or (not post and
        (match[2]!='info/refs' or url.query!='service=git-upload-pack')):
     return self.reply('Read only',403)
   elif not post:
    match=re.fullmatch(r'/repo/([a-f0-9]{32})',url.path)
   if not match: return self.reply('Not found',404)
   with db() as c:
    row=c.execute('SELECT * FROM repos WHERE id=? AND last IS NOT NULL',(match[1],)).fetchone()
   if not row: return self.reply('Not found',404)
   path=ROOT/'repos'/row['id']
   if url.path.startswith('/git/'): return serve(self,path,not post)
   host=self.headers.get('Host','')
   if not re.fullmatch(r'(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?',host):
    return self.reply('Invalid host',400)
   scheme='https' if isinstance(self.connection,ssl.SSLSocket) else 'http'
   assistant=None
   if scheme=='https':
    pem,fingerprint=clone_access.certificate(ROOT)
    assistant=(TOKEN,fingerprint,hashlib.sha256(pem.encode()).hexdigest())
   return self.reply(browse(path,row,parse_qs(url.query),scheme+'://'+host,assistant,TOKEN))
  except (ValueError,subprocess.SubprocessError):
   return self.reply('Unavailable file or revision',404)
 def reader_api(self):
  if SETTINGS.setup or not reader.authorized(self.headers.get('Authorization','')):
   return self.reply('Unauthorized',401)
  if not READERS.acquire(False): return self.reply('Busy',503)
  try:
   try:
    mime,data=reader.read(db,ROOT,self.path)
   except (ValueError,KeyError,subprocess.SubprocessError):
    return self.reply('Snapshot or file unavailable',404)
   self.send_response(200)
   self.send_header('Content-Type',mime)
   self.send_header('Content-Length',str(len(data)))
   self.send_header('X-Content-Type-Options','nosniff')
   self.send_header('Cache-Control','no-store')
   self.send_header('X-Content-SHA256',hashlib.sha256(data).hexdigest())
   self.end_headers()
   self.wfile.write(data)
  finally:
   READERS.release()
 def vault_origin(self):
  host=self.headers.get('Host','')
  if not re.fullmatch(r'(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?',host):
   raise ValueError
  return ('https://' if isinstance(self.connection,ssl.SSLSocket) else 'http://')+host
 def do_GET(self):
  # Browsers may request bookmark icons before sending login credentials.
  icons={'/rv.svg':'rv.svg','/favicon.ico':'favicon.png','/favicon.png':'favicon.png',
         '/apple-touch-icon.png':'apple-touch-icon.png',
         '/apple-touch-icon-precomposed.png':'apple-touch-icon.png'}
  if self.path in icons:
   icon=pathlib.Path(__file__).with_name(icons[self.path])
   data=icon.read_bytes()
   self.send_response(200)
   self.send_header('Content-Type','image/svg+xml' if icon.suffix=='.svg' else 'image/png')
   self.send_header('Content-Length',str(len(data)))
   self.send_header('X-Content-Type-Options','nosniff')
   self.send_header('Cache-Control','public, max-age=86400')
   self.end_headers()
   self.wfile.write(data)
   return
  if self.path.startswith('/api/v1/'): return self.reader_api()
  if not self.auth(): return
  if not self.first and self.path=='/assistant.js':
   return self.reply(pathlib.Path(__file__).with_name('assistant.js').read_text(),mime='application/javascript')
  if not self.first and self.path=='/vault.crt' and isinstance(self.connection,ssl.SSLSocket):
   pem,fingerprint=clone_access.certificate(ROOT)
   data=pem.encode()
   self.send_response(200)
   self.send_header('Content-Type','application/octet-stream')
   self.send_header('Content-Disposition',f'attachment; filename="vault-{fingerprint[:12]}.pem"')
   self.send_header('Content-Length',str(len(data)))
   self.send_header('Cache-Control','no-store')
   self.end_headers()
   return self.wfile.write(data)
  if AI_URL and self.path=='/models.js':
   return self.reply(pathlib.Path(__file__).with_name('models.js').read_text(),mime='application/javascript')
  if AI_URL and self.path in ('/models','/models?refresh=1'):
   result=SETTINGS.catalog.get(AI_URL,force='?' in self.path)
   return self.reply(json.dumps(result),mime='application/json')
  if self.first or self.path=='/settings': return self.reply(form_page(SETTINGS,TOKEN,AI_URL))
  if AI_URL and self.path=='/ai-status.js':
   return self.reply(pathlib.Path(__file__).with_name('ai-status.js').read_text(),mime='application/javascript')
  if AI_URL and self.path=='/ai-status':
   status=AI_GATE.status(AI_URL)
   review_id=self.headers.get('X-Review','')
   if re.fullmatch('[a-f0-9]{32}',review_id):
    with db() as c:
     sent=c.execute('SELECT 1 FROM submissions WHERE repo=? LIMIT 1',(review_id,)).fetchone()
    if sent:
     reconciliation.refresh(AI_URL)
   with db() as c:
    status['waiting']=c.execute('SELECT count(*) FROM outbox').fetchone()[0]
    rid=self.headers.get('X-Review','')
    if re.fullmatch('[a-f0-9]{32}',rid):
     status['stamp']=knowledge.review_stamp(c,rid,reconciliation.snapshot(AI_URL)[0])
     if status['state']=='Indexing':
      status['indexing']=knowledge.active_files(c,rid,AI_GATE.jobs)
   return self.reply(json.dumps(status),mime='application/json')
  match=re.fullmatch('/knowledge/([a-f0-9]{32})',self.path)
  if match:
   try:
    with db() as c:
     c.execute('BEGIN')
     result=knowledge.review(c,match[1],self.vault_origin(),TOKEN,AI_URL,ROOT/"repos"/match[1],SETTINGS.values["model"],self.headers.get("X-Known-Documents","")[:4096].split(","))
    return self.reply(result)
   except ValueError:
    return self.reply('No indexed files available. Refresh the library.',409)
  if self.path=='/progress':
   with db() as c:
    c.execute('BEGIN')
    positions=waiting(c)
    work={}
    for row in c.execute('SELECT id,status,job,automatic,due FROM repos'):
     item=snapshot(row)
     if item:
      if row['id'] in positions:
       item['label']+=f" · #{positions[row['id']]} in line"
      work[row['id']]=item
   return self.reply(json.dumps(work),mime='application/json')
  if self.path=='/progress.js':
   return self.reply(pathlib.Path(__file__).with_name('progress.js').read_text(),mime='application/javascript')
  if self.path!='/' and not self.path.startswith('/?'): return self.repository()
  query=parse_qs(urlsplit(self.path).query).get('q',[''])[0][:100]
  return self.library(query)
 def library(self,query='',error='',status=200):
  with db() as c:
   positions=waiting(c)
   rows=search(c,query)
   estimated=c.execute('SELECT coalesce(sum(bytes_used),0) FROM repos').fetchone()[0]
  estimated+=shared_estimate()
  warning=''
  if (ROOT/"catalog.sqlite").stat().st_size+estimated>=BUDGET.maximum: warning='Vault storage limit reached'
  elif shutil.disk_usage(ROOT).free<=BUDGET.reserve: warning='Insufficient free space above the server reserve'
  self.reply(dashboard(((row,row['bytes_used'] or 0) for row in rows),TOKEN,HOURS,BUDGET,' '.join(filter(None,(error,warning))),query,
     storage_panel(SETTINGS,estimated+(ROOT/'catalog.sqlite').stat().st_size),
     SETTINGS.values['model'] if AI_URL else '',len(os.getenv('VAULT_READER_TOKEN',''))>=32,positions=positions),status)
 def download(self,repo_id,revision=None):
  with db() as c:
   row=c.execute('SELECT * FROM repos WHERE id=?',(repo_id,)).fetchone()
  if not row: return self.reply('Unknown repository',404)
  if not row['last']: return self.reply('Wait for a successful sync, then refresh.',409)
  if not LOCK.acquire(blocking=False):
   return self.reply('Archive busy. Retry after the current sync or export.',409)
  try:
   if self.path=='/release-file':
    try:
     file,name=release_files.get(ROOT/'repos'/row['id'],revision)
    except (KeyError,ValueError,OSError):
     return self.reply('Release unavailable. Recheck downloads.',409)
    with file.open('rb') as source:
     self.send_response(200)
     self.send_header('Content-Type','application/octet-stream')
     self.send_header('X-Content-Type-Options','nosniff')
     self.send_header('Cache-Control','no-store')
     self.send_header('Content-Length',str(file.stat().st_size))
     self.send_header('Content-Disposition',f'attachment; filename="{name}"')
     self.end_headers()
     shutil.copyfileobj(source,self.wfile)
    return
   self.send_package(repo_id,row,revision)
  finally:
   LOCK.release()
 def send_package(self,repo_id,row,revision):
  with tempfile.TemporaryDirectory(dir=ROOT) as temp:
   bundle=pathlib.Path(temp)/'archive.bundle'
   package=bundle.with_suffix('.zip')
   try:
    if self.path=='/build-package':
     path=ROOT/'repos'/row['id']
     names=tips(path)
     if not names or names[primary(names)]!=revision:
      return self.reply('The source changed. Reload Offline build before exporting.',409)
     selection=json.loads(row['build_selection'] or '{}')
     if selection.get('targets') and selection.get('revision')!=revision:
      return self.reply('The source changed. Review and save your build choices again or clear them.',409)
     build_package.export(path,revision,package,BUDGET.check,selection)
     repo_id='offline-'+revision[:12]
    elif self.path=='/packages':
     if not (row['packages'] or '').endswith('packages cached'): return self.reply('No package cache',404)
     package_zip(ROOT/'repos'/row['id'],package,BUDGET.check)
     repo_id='dependencies-'+repo_id
    else:
     manifest=export_bundle(ROOT/'repos'/row['id'],bundle,check=BUDGET.check)
     manifest['source']=row['url']
     metadata=json.dumps(manifest,indent=2,sort_keys=True).encode()
     BUDGET.check(bundle.stat().st_size+len(metadata)+65536)
     with zipfile.ZipFile(package,'w') as output:
      output.write(bundle,bundle.name)
      output.writestr('manifest.json',metadata)
      output.write(pathlib.Path(__file__).with_name('RESTORE.md'),'RESTORE.md')
   except (ValueError,KeyError):
    return self.reply('Could not verify all files. Recheck dependencies. For links, submodules or incompatible filenames use the recovery ZIP.',409)
   except StorageFull as e:
    return self.reply(str(e)+'. Export needs extra temporary space.',507)
   except (OSError,subprocess.SubprocessError):
    return self.reply('Export failed. Check for archived refs and available disk space.',503)
   bundle.unlink(missing_ok=True)
   self.send_response(200)
   self.send_header('Content-Type','application/zip')
   self.send_header('Cache-Control','no-store')
   self.send_header('Content-Disposition',f'attachment; filename="vault-{repo_id}.zip"')
   self.send_header('Content-Length',str(package.stat().st_size))
   self.end_headers()
   with package.open('rb') as stream:
    shutil.copyfileobj(stream,self.wfile)
 def do_POST(self):
  global BUDGET,HOURS,TOKEN
  if not self.auth(): return
  if self.first and self.path!='/setup': return self.reply('Complete setup first',403)
  if self.path.startswith('/git/'): return self.repository(post=True)
  try:
   n=int(self.headers.get('Content-Length','0'))
   if not 0<n<=(524288 if self.path=='/build-choices' else 8192): raise ValueError
   data=parse_qs(self.rfile.read(n).decode(),max_num_fields=28000); get=lambda k:data[k][0]
   if not hmac.compare_digest(get('csrf'),TOKEN): return self.reply('Invalid CSRF token',403)
   if self.path=='/manage-nomad':
    args=(db,ROOT,self.vault_origin(),AI_URL,TOKEN,data,AI_GATE)
    if 'confirm' not in data or self.headers.get('Accept')!='application/x-ndjson':
     return self.reply(nomad_files.manage(*args))
    self.send_response(200)
    self.send_header('Content-Type','application/x-ndjson')
    self.send_header('Cache-Control','no-store')
    self.send_header('X-Content-Type-Options','nosniff')
    self.send_header('X-Accel-Buffering','no')
    self.send_header('Connection','close')
    self.close_connection=True
    self.end_headers()
    connected=True
    def report(done,total,message):
     nonlocal connected
     if connected:
      try:
       self.wfile.write((json.dumps([done,total,message])+'\n').encode())
      except OSError:
       connected=False
    try:
     nomad_files.manage(*args,report=report)
    except (ValueError,KeyError):
     report(0,0,'Invalid request. Preview again.')
    return
   if self.path=='/clone-tokens':
    if not isinstance(self.connection,ssl.SSLSocket): return self.reply('HTTPS required',403)
    with db() as c:
     result=clone_access.manage(c,get('id'),get('action'),data.get('value',[''])[0])
    return self.reply(json.dumps(result),mime='application/json')
   if self.path in ('/setup','/settings'):
    if self.first!=(self.path=='/setup'): return self.reply('Already configured',409)
    if not LOCK.acquire(False): return self.reply('Vault busy. Retry after the current job.',409)
    try:
     try:
      SETTINGS.save(data,self.first,AI_URL)
     except (ValueError,KeyError):
      return self.reply(form_page(SETTINGS,TOKEN,AI_URL,'Check password confirmation, model and storage limits.'),400)
     BUDGET=SETTINGS.budget
     HOURS=SETTINGS.values['hours']
     if self.first: TOKEN=secrets.token_urlsafe(32)
    finally:
     LOCK.release()
    self.send_response(303); self.send_header('Location','/'); self.end_headers(); return
   if self.path=='/regenerate':
    rid,topic=get('id'),get('topic')
    resume=topic.startswith('resume-')
    if resume:
     topic=topic[7:]
    if (resume or topic not in ('all','retry')) and (topic not in knowledge.TOPICS or topic=='releases'): raise ValueError
    if not AI_URL or not re.fullmatch('[a-f0-9]{32}',rid) or not re.fullmatch('[0-9]{1,18}',get('epoch')):
     raise ValueError
    with db() as c:
     c.execute('BEGIN IMMEDIATE')
     if c.execute("SELECT 1 FROM submissions WHERE repo=? AND state='Sending to NOMAD…'",(rid,)).fetchone():
      return self.reply('An upload is underway. Wait for it to finish.',409)
     if not resume and topic!='retry' and c.execute('''SELECT 1 FROM repos WHERE id=? AND
        (enhance_due IS NOT NULL OR EXISTS(SELECT 1 FROM outbox WHERE repo=? AND (topic=? OR ?='all')))''',
        (rid,rid,topic,topic)).fetchone():
      return self.reply('Wait for preparation or cancel the queued submission first.',409)
     enrichment.reset(c,rid,topic,int(get('epoch')),resume=resume)
    anchor='enhancement' if topic in ('all','retry') else topic
    self.send_response(303); self.send_header('Location','/knowledge/'+rid+'#'+anchor); self.end_headers(); return
   if self.path=='/enhance':
    rid=get('id')
    if not re.fullmatch('[a-f0-9]{32}',rid): raise ValueError
    model=get('model') if data.get('enabled')==['on'] else ''
    if data.get('enabled') and (not AI_URL or not model or model not in SETTINGS.catalog.get(AI_URL)['names']):
     return self.reply('Select an installed chat model. Refresh the model list and retry.',409)
    with db() as c:
     c.execute('BEGIN IMMEDIATE')
     if c.execute('SELECT 1 FROM outbox WHERE repo=?',(rid,)).fetchone():
      return self.reply('Cancel queued submissions before changing the model.',409)
     enrichment.configure(c,rid,model)
    self.send_response(303); self.send_header('Location','/knowledge/'+rid+'#enhancement'); self.end_headers(); return
   if self.path in ('/send-index','/cancel-index','/retry-missing'):
    rid,topic,digest=get('id'),get('topic'),get('digest')
    if not AI_URL or not re.fullmatch('[a-f0-9]{32}',rid) or not re.fullmatch('[a-z0-9-]+',topic):
     raise ValueError
    restore=self.path=='/retry-missing'
    if restore:
     if data.get('approve')!=['on']: raise ValueError
     before=reconciliation.snapshot(AI_URL)
     records=reconciliation.refresh(AI_URL,force=True)
     if records is None:
      return self.reply('Unable to verify stored files. Nothing queued.',409)
    with db() as c:
     c.execute('BEGIN IMMEDIATE')
     if self.path=='/cancel-index':
      if not c.execute('DELETE FROM outbox WHERE repo=? AND topic=? AND digest=?',(rid,topic,digest)).rowcount:
       return self.reply('Already started or no longer queued. Check NOMAD.',409)
     else:
      if data.get('approve')!=['on']: raise ValueError
      origin=self.vault_origin()
      packets=[]
      _,current=knowledge.document(c,rid,origin,ROOT/'repos'/rid,topic,ready=True,packets=packets)
      if digest!=current:
       return self.reply('Document changed. Review it again before sending.',409)
      receipts={}
      _,_,pending,blocked=knowledge.delivery(c,rid,topic,packets,AI_URL,receipts)
      if restore:
       _,missing,_=reconciliation.compare(receipts,before)
       if (pending or blocked or not missing or reconciliation.signature(missing)!=get('selection')
           or any(name in records for name in missing.values())
           or not any(name in records for name in receipts.values())
           or c.execute('SELECT 1 FROM outbox WHERE repo=? AND topic=?',(rid,topic)).fetchone()):
        return self.reply('File status changed. Review again before retrying.',409)
       c.executemany('DELETE FROM submissions WHERE repo=? AND digest=?',[(rid,key) for key in missing])
      elif blocked and all(map(knowledge.uncertain,blocked.values())) and data.get('retry')==['yes']:
       c.executemany('DELETE FROM submissions WHERE repo=? AND digest=?',[(rid,key) for key in blocked])
      elif blocked or not pending:
       return self.reply('Already submitted. Check NOMAD Knowledge Base.',409)
      if not c.execute(
          'INSERT OR IGNORE INTO outbox VALUES(?,?,?,?,?)',(rid,topic,digest,origin,AI_URL)).rowcount:
       return self.reply('Already queued or submitted. Check NOMAD Knowledge Base.',409)
    self.send_response(303); self.send_header('Location','/knowledge/'+rid+'#'+topic); self.end_headers(); return
   if self.path=='/release-file': return self.download(get('id'),get('asset'))
   if self.path=='/build-package': return self.download(get('id'),get('revision'))
   if self.path in ('/export','/packages'): return self.download(get('id'))
   with db() as c:
    auto=int(data.get('automatic',[''])[0]=='on')
    if self.path in ('/add','/schedule'):
     try:
      hours=int(data.get('hours',[HOURS])[0])
      if not 1<=hours<=720: raise ValueError
     except ValueError:
      return self.library(error='Enter a whole number of hours from 1 to 720.',status=400)
     if self.path=='/add':
      try:
       address=get('url').strip().removesuffix('/')
       if re.fullmatch(r'https://github[.]com/[A-Za-z0-9-]+',address,re.I):
        return self.library(error='This GitHub link is missing the repository name. Open the account’s Repositories tab, choose a public repository and paste its full URL here.',status=400)
       url=validate_url(address)
       if url.startswith('https://github.com/') and url.count('/')!=4:
        raise ValueError
      except (KeyError,ValueError):
       return self.library(error='Use the public HTTPS repository address from GitHub, GitLab or Codeberg. For example, https://github.com/owner/project. Remove branch, file and query details.',status=400)
      BUDGET.check(65536)
      auto_files=int('release_options' not in data or data.get('release_auto')==['on'])
      keep=int('release_options' not in data or data.get('retain_two')==['on'])
      # Compare aliases inside the insert so simultaneous requests cannot race.
      identity=url.lower().removesuffix('.git')
      added=c.execute('''INSERT INTO repos(id,url,hours,due,status,automatic,job,release_auto,retain_two)
                SELECT ?,?,?,0,'Queued',?,'sync',?,? WHERE NOT EXISTS (
                  SELECT 1 FROM repos WHERE lower(rtrim(url,'/')) IN (?,?))
                ON CONFLICT(url) DO NOTHING''',
                (uuid.uuid4().hex,url,hours,auto,auto_files,keep,identity,identity+'.git'))
      if not added.rowcount:
       return self.library(error='This repository is already in your vault. Check its status below.',status=409)
     else:
      c.execute('UPDATE repos SET automatic=?,hours=?,due=? WHERE id=?',
                (auto,hours,time.time()+hours*3600,get('id')))
    elif self.path=='/index-files':
     knowledge.configure(c,get('id'),data.get('enabled')==['on'])
    elif self.path in ('/release-settings','/build-choices'):
     rid=get('id')
     if not re.fullmatch('[a-f0-9]{32}',rid): raise ValueError
     c.execute('BEGIN IMMEDIATE')
     row=c.execute('SELECT * FROM repos WHERE id=?',(rid,)).fetchone()
     if not row or not row['last'] or row['job']=='delete':
      return self.reply('Repository unavailable.',409)
     if self.path=='/release-settings':
      enabled=int(data.get('release_auto')==['on'])
      stop=int(row['release_auto'] and not enabled)
      c.execute('UPDATE repos SET release_auto=?,retain_two=?,release_epoch=release_epoch+? WHERE id=?',
                (enabled,int(data.get('retain_two')==['on']),stop,rid))
      if stop:
       c.execute("UPDATE repos SET job=NULL,status='Release downloads paused' WHERE id=? AND job LIKE 'release:%'",(rid,))
     else:
      if row['job'] or row['status'] in ('Syncing','Checking','Queued'):
       return self.reply('Refresh after this repository finishes syncing.',409)
      path=ROOT/'repos'/rid
      names=tips(path)
      try:
       selection=build_selection.save(path,names[primary(names)],data)
      except (ValueError,KeyError,subprocess.SubprocessError):
       return self.reply('Target list changed or invalid. Refresh and review your choices.',409)
      c.execute('UPDATE repos SET build_selection=? WHERE id=?',(selection,rid))
    elif self.path=='/delete':
     rid=get('id')
     if not re.fullmatch('[a-f0-9]{32}',rid) or data['id']!=[rid] or data.get('confirm')!=[rid]:
      return self.reply('Deletion requires confirmation.',400)
     immediate=LOCK.acquire(False)
     try:
      c.execute('BEGIN IMMEDIATE')
      row=c.execute('SELECT * FROM repos WHERE id=?',(rid,)).fetchone()
      if not row: return self.reply('Repository not found.',404)
      if row['job'] or row['status'] in ('Syncing','Checking','Queued'):
       return self.reply('This repository has active work. Retry when it finishes.',409)
      if immediate:
       if not remove_archive(c,ROOT,rid):
        return self.reply('Removed from library. Storage cleanup incomplete.',500)
      else:
       c.execute("UPDATE repos SET status='Queued',job='delete' WHERE id=?",(rid,))
     except (OSError,sqlite3.Error):
      c.rollback()
      return self.reply('Deletion failed. Check storage and refresh the library.',500)
     finally:
      if immediate: LOCK.release()
    elif self.path=='/recommend':
     c.execute('BEGIN IMMEDIATE')
     row=c.execute('SELECT * FROM repos WHERE id=?',(get('id'),)).fetchone()
     result=suggestion(row) if row else None
     if not result or int(get('hours'))!=result[0]:
      return self.reply('Recommendation changed. Refresh the library and try again.',409)
     hours=result[0]
     if hours:
      c.execute('UPDATE repos SET hours=?,due=? WHERE id=?',(hours,time.time()+hours*3600,row['id']))
     else:
      c.execute('UPDATE repos SET automatic=0 WHERE id=?',(row['id'],))
    elif self.path in ('/sync','/check','/dependencies','/releases'):
     job='release:01' if self.path=='/releases' else self.path[1:]
     result=c.execute("""UPDATE repos SET job=?,status='Queued' WHERE id=?
       AND job IS NULL AND status NOT IN ('Syncing','Checking')
       AND (last IS NOT NULL OR ?='sync')""",(job,get('id'),job))
     if not result.rowcount: return self.reply('Unavailable or busy. Refresh and retry.',409)
    elif self.path=='/share' and len(os.getenv('VAULT_READER_TOKEN',''))>=32:
     c.execute('UPDATE repos SET shared=? WHERE id=?',(int(data.get('shared')==['on']),get('id')))
    elif self.path=='/check-all':
     c.execute("""UPDATE repos SET job='check',status='Queued' WHERE last IS NOT NULL
       AND job IS NULL AND status NOT IN ('Syncing','Checking')""")
    else: return self.reply('Not found',404)
  except StorageFull as e: return self.reply(str(e),507)
  except (ValueError,KeyError,AssertionError,sqlite3.IntegrityError): return self.reply('Invalid or duplicate request',400)
  if self.path=='/index-files' and self.headers.get('Accept')=='application/json':
   return self.reply(json.dumps({'enabled':data.get('enabled')==['on']}),mime='application/json')
  location='/'
  if self.path in ('/dependencies','/build-choices','/releases','/release-settings'):
   tab='releases' if self.path in ('/releases','/release-settings') else 'build'
   anchor='build-choices' if self.path=='/build-choices' else 'checks'
   location=f"/repo/{get('id')}?tab={tab}#{anchor}"
  self.send_response(303); self.send_header('Location',location); self.end_headers()
class Server(ThreadingHTTPServer):
 def finish_request(self,request,client_address):
  request.settimeout(30)
  if self.context:
   with self.context.wrap_socket(request,server_side=True) as secure:
    super().finish_request(secure,client_address)
  else:
   super().finish_request(request,client_address)

 def handle_error(self,request,client_address):
  logging.warning('Dashboard connection closed or invalid TLS request')


def tls_context(bind):
 if bind=='127.0.0.1' and not (ROOT/'tls.crt').exists():
  return None
 context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
 context.minimum_version=ssl.TLSVersion.TLSv1_2
 try:
  context.load_cert_chain(ROOT/'tls.crt',ROOT/'tls.key')
 except OSError:
  raise SystemExit('HTTPS requires readable tls.crt and tls.key in the data directory')
 return context


if __name__=='__main__':
 if not SETTINGS.values['credential'] and not 16<=len(SETTINGS.code or SETTINGS.legacy)<=128:
  raise SystemExit('Set a 16–128 byte VAULT_SETUP_CODE or legacy VAULT_PASSWORD')
 provision_tls(ROOT)
 if (ROOT/'tls.crt').exists():
  der=ssl.PEM_cert_to_DER_cert((ROOT/'tls.crt').read_text().split('-----END CERTIFICATE-----')[0]+'-----END CERTIFICATE-----')
  logging.warning('Vault certificate SHA-256 %s',hashlib.sha256(der).hexdigest())
 bind=os.environ.get('VAULT_BIND','127.0.0.1')
 context=tls_context(bind)
 with Server((bind,8080),Handler) as server:
  server.context=context
  if AI_URL: threading.Thread(target=ai_worker,daemon=True).start()
  threading.Thread(target=worker,daemon=True).start()
  server.serve_forever()
