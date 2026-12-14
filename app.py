"""Single-process LAN preview. Use behind TLS for non-loopback access."""
import ssl, re, hashlib
import assistant_jobs
import clone_access
from progress import snapshot
from activity import suggestion
import reader
from preferences import Settings, form_page, storage_panel, provision_tls
from urllib.parse import urlsplit
from library import browse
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
def db():
 c=sqlite3.connect(ROOT/'catalog.sqlite',timeout=15); c.row_factory=sqlite3.Row; return c
from jobs import migrate, run_one, search
with db() as c:
 migrate(c)
 clone_access.migrate(c)
SETTINGS=Settings(db,BUDGET,HOURS)
BUDGET=SETTINGS.budget
HOURS=SETTINGS.values['hours']
AI_URL=assistant_jobs.endpoint(os.getenv('VAULT_NOMAD_URL',''))
READERS=threading.BoundedSemaphore(2)

def ai_worker():
 while True:
  try:
   delay=assistant_jobs.process(db,SETTINGS,AI_URL)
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
  self.send_response(status); self.send_header('Content-Type',mime); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"); self.end_headers(); self.wfile.write(body.encode())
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
   return self.reply(browse(path,row,parse_qs(url.query),scheme+'://'+host,assistant))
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
 def do_GET(self):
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
  if self.path=='/progress':
   with db() as c:
    work={row['id']:item for row in c.execute('SELECT id,status FROM repos') if (item:=snapshot(row))}
   return self.reply(json.dumps(work),mime='application/json')
  if self.path=='/progress.js':
   return self.reply(pathlib.Path(__file__).with_name('progress.js').read_text(),mime='application/javascript')
  if self.path!='/' and not self.path.startswith('/?'): return self.repository()
  query=parse_qs(urlsplit(self.path).query).get('q',[''])[0][:100]
  return self.library(query)
 def library(self,query='',error='',status=200):
  with db() as c:
   rows=search(c,query)
   estimated=c.execute('SELECT coalesce(sum(bytes_used),0) FROM repos').fetchone()[0]
  warning=''
  if (ROOT/"catalog.sqlite").stat().st_size+estimated>=BUDGET.maximum: warning='Vault storage limit reached'
  elif shutil.disk_usage(ROOT).free<=BUDGET.reserve: warning='Insufficient free space above the server reserve'
  self.reply(dashboard(((row,row['bytes_used'] or 0) for row in rows),TOKEN,HOURS,BUDGET,' '.join(filter(None,(error,warning))),query,
     storage_panel(SETTINGS,estimated+(ROOT/'catalog.sqlite').stat().st_size),
     SETTINGS.values['model'] if AI_URL else '',len(os.getenv('VAULT_READER_TOKEN',''))>=32),status)
 def download(self,repo_id):
  with db() as c:
   row=c.execute('SELECT * FROM repos WHERE id=?',(repo_id,)).fetchone()
  if not row: return self.reply('Unknown repository',404)
  if not row['last']: return self.reply('Wait for a successful sync, then refresh.',409)
  if not LOCK.acquire(blocking=False):
   return self.reply('Archive busy. Retry after the current sync or export.',409)
  try:
   self.send_package(repo_id,row)
  finally:
   LOCK.release()
 def send_package(self,repo_id,row):
  with tempfile.TemporaryDirectory(dir=ROOT) as temp:
   bundle=pathlib.Path(temp)/'archive.bundle'
   package=bundle.with_suffix('.zip')
   try:
    if self.path=='/packages':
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
   if not 0<n<=8192: raise ValueError
   data=parse_qs(self.rfile.read(n).decode()); get=lambda k:data[k][0]
   if not hmac.compare_digest(get('csrf'),TOKEN): return self.reply('Invalid CSRF token',403)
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
      added=c.execute("INSERT INTO repos(id,url,hours,due,status,automatic,job) VALUES(?,?,?,0,'Queued',?,'sync') ON CONFLICT(url) DO NOTHING",
                (uuid.uuid4().hex,url,hours,auto))
      if not added.rowcount:
       return self.library(error='This repository is already in your vault. Check its status below.',status=409)
     else:
      c.execute('UPDATE repos SET automatic=?,hours=?,due=? WHERE id=?',
                (auto,hours,time.time()+hours*3600,get('id')))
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
    elif self.path in ('/sync','/check'):
     job=self.path[1:]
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
  self.send_response(303); self.send_header('Location','/'); self.end_headers()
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
