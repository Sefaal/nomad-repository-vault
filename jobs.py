"""One persistent queue. Only an explicit opt-in enables periodic work."""
import time
import hashlib
from packages import capture
from activity import branch_days
import logging
from progress import reporter
from storage import StorageFull, usage
from library import primary, tips
import re
from vault import git, refs, sync, validate_url


def migrate(c):
    c.execute('CREATE TABLE IF NOT EXISTS repos(id TEXT PRIMARY KEY,url TEXT UNIQUE, hours INTEGER, due REAL, status TEXT, last TEXT)')
    columns = {r[1] for r in c.execute('PRAGMA table_info(repos)')}
    for name, kind in [('activity','TEXT'),('shared','INTEGER DEFAULT 0'),('summary','TEXT'),('category','TEXT'),
                       ('ai_hash','TEXT'),('readme_hash','TEXT'),('ai_model','TEXT'),
                       ('ai_retry','REAL DEFAULT 0'),('ai_error','INTEGER DEFAULT 0'),
                       ('automatic', 'INTEGER NOT NULL DEFAULT 0'), ('job','TEXT'),
                       ('packages','TEXT'), ('bytes_used','INTEGER'), ('comparison','TEXT'), ('checked','REAL')]:
        if name not in columns:
            c.execute(f'ALTER TABLE repos ADD COLUMN {name} {kind}')
    c.execute('CREATE VIRTUAL TABLE IF NOT EXISTS library USING fts5(id UNINDEXED,url,readme)')
    if 'readme_hash' not in columns:
        c.execute('UPDATE repos SET bytes_used=NULL')
    if 'job' not in columns:
        c.execute("UPDATE repos SET job='sync' WHERE status='Queued'")
    c.execute("UPDATE repos SET status='Interrupted',job=NULL WHERE status IN ('Syncing','Checking')")


def index(db, row, path):
    activity = branch_days(path)
    size = usage(path)
    text = ''
    try:
        names = tips(path)
        if names:
            rev = names[primary(names)]
            for entry in git(path,'ls-tree','-z',rev).split('\0'):
                if not entry:
                    continue
                meta, filename = entry.split('\t',1)
                _, kind, oid = meta.split()
                if kind == 'blob' and filename.lower() in ('readme','readme.md','readme.txt'):
                    if int(git(path,'cat-file','-s',oid)) <= 256*1024:
                        text = git(path,'cat-file','blob',oid)[:65536]
                    break
    except Exception:
        logging.warning('README unavailable for %s',row['id'])
    with db() as c:
        digest = hashlib.sha256(text[:6000].encode()).hexdigest() if text else None
        c.execute('UPDATE repos SET bytes_used=?,readme_hash=?,activity=? WHERE id=?',(size,digest,activity,row['id']))
        c.execute('DELETE FROM library WHERE id=?',(row['id'],))
        c.execute('INSERT INTO library VALUES(?,?,?)',(row['id'],row['url'],text))


def search(c, query):
    words = re.findall(r'\w+',query)[:12]
    if not words:
        return c.execute('SELECT * FROM repos ORDER BY url').fetchall()
    expr = ' AND '.join('"'+word+'"*' for word in words)
    return c.execute("""SELECT * FROM repos WHERE instr(lower(url),lower(?))>0 OR
       (ai_hash=readme_hash AND instr(lower(category||' '||summary),lower(?))>0) OR
       id IN (SELECT id FROM library WHERE library MATCH ?) ORDER BY url""",(query,query,expr)).fetchall()


def changed(path, url, fixture=False):
    if not fixture:
        validate_url(url)
    remote = {}
    for line in git(path, 'ls-remote', '--refs', '--', url, local=fixture).splitlines():
        oid, ref = line.split('\t', 1)
        remote['refs/current/' + ref.removeprefix('refs/')] = oid
    return remote != refs(path, 'refs/current/')


def run_one(db, root, budget, lock):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('''SELECT * FROM repos WHERE job IS NOT NULL OR
            (automatic=1 AND due<=?) ORDER BY job IS NULL,due LIMIT 1''', (time.time(),)).fetchone()
        if not row:
            pending = c.execute('SELECT * FROM repos WHERE last IS NOT NULL AND (bytes_used IS NULL OR activity IS NULL) LIMIT 1').fetchone()
            c.commit()
            if pending:
                index(db,pending,root/'repos'/pending['id'])
            return
        job = row['job'] or 'auto'
        c.execute('UPDATE repos SET job=NULL,status=?,due=? WHERE id=?',
                  ('Checking' if job == 'check' else 'Syncing',
                   row['due'] if job == 'check' else time.time()+row['hours']*3600, row['id']))
    report = reporter(row['id'])
    try:
        finish_job(db, row, job, root/'repos'/row['id'], budget, lock, report)
    finally:
        report(None)


def finish_job(db, row, job, path, budget, lock, report):
    last, comparison, checked = row['last'], row['comparison'], row['checked']
    packages = row['packages']
    try:
        with lock:
            if job == 'check' or (last and job == 'auto'):
                report('Checking for updates')
                comparison = 'Update available' if changed(path, row['url']) else 'Up to date'
                checked = time.time()
                status = 'Checked'
            if job == 'sync' or (job == 'auto' and (not last or comparison == 'Update available')):
                last, count = sync(path, row['url'], check=budget.check,report=report)
                report('Checking dependencies')
                packages = capture(path,budget.check,report)
                status = f'Archived {count} refs'
                comparison, checked = 'Up to date', time.time()
    except StorageFull as exc:
        status = f'Sync paused · {exc}'
    except Exception as exc:
        logging.warning('Job failed for %s: %s',row['id'],type(exc).__name__)
        status = 'Check failed · status unknown' if job == 'check' else 'Sync failed · check public URL and connectivity'
        comparison = None
    with db() as c:
        if last != row['last']:
            c.execute('UPDATE repos SET activity=NULL WHERE id=?',(row['id'],))
        c.execute('UPDATE repos SET status=?,last=?,comparison=?,checked=?,packages=? WHERE id=?',
                  (status,last,comparison,checked,packages,row['id']))

    if last != row['last']:
        report('Indexing repository')
        index(db,row,path)
