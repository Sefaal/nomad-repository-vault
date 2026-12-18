"""One persistent queue. Only an explicit opt-in enables periodic work."""
import time
import shutil
import sqlite3
import hashlib
from urllib.error import HTTPError, URLError
from packages import capture
import offline
import cargo_cache
import release_files
import python_cache
from activity import branch_days
import logging
from progress import reporter
from storage import StorageFull, usage
import knowledge
import enrichment
from library import primary, tips
from build_inventory import system
import re
from vault import git, refs, sync, validate_url


def migrate(c):
    c.execute('CREATE TABLE IF NOT EXISTS repos(id TEXT PRIMARY KEY,url TEXT UNIQUE, hours INTEGER, due REAL, status TEXT, last TEXT)')
    columns = {r[1] for r in c.execute('PRAGMA table_info(repos)')}
    for name, kind in [('deep_index','INTEGER NOT NULL DEFAULT 0'),('index_rev','TEXT'),
                       ('index_ref','TEXT'),('index_state','TEXT'),('release_epoch','INTEGER NOT NULL DEFAULT 0'),('release_auto','INTEGER NOT NULL DEFAULT 1'),('retain_two','INTEGER NOT NULL DEFAULT 1'),
                       ('build_selection','TEXT'),('activity','TEXT'),('shared','INTEGER DEFAULT 0'),('summary','TEXT'),('category','TEXT'),
                       ('ai_hash','TEXT'),('readme_hash','TEXT'),('ai_model','TEXT'),
                       ('ai_retry','REAL DEFAULT 0'),('ai_error','INTEGER DEFAULT 0'),
                       ('automatic', 'INTEGER NOT NULL DEFAULT 0'), ('job','TEXT'),
                       ('packages','TEXT'), ('arduino','TEXT'), ('coverage','TEXT'), ('bytes_used','INTEGER'), ('comparison','TEXT'), ('checked','REAL')]:
        if name not in columns:
            c.execute(f'ALTER TABLE repos ADD COLUMN {name} {kind}')
    knowledge.migrate(c)
    c.execute('CREATE VIRTUAL TABLE IF NOT EXISTS library USING fts5(id UNINDEXED,url,readme)')
    if 'readme_hash' not in columns:
        c.execute('UPDATE repos SET bytes_used=NULL')
    if 'job' not in columns:
        c.execute("UPDATE repos SET job='sync' WHERE status='Queued'")
    c.execute("UPDATE repos SET status='Interrupted',job=NULL WHERE status IN ('Syncing','Checking')")


def index(db, row, path, budget=None):
    names = {}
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
        if c.execute('SELECT 1 FROM repos WHERE id=?',(row['id'],)).fetchone():
            c.execute('INSERT INTO library VALUES(?,?,?)',(row['id'],row['url'],text))


    try:
        if names:
            ref=primary(names)
            knowledge.scan(db,row['id'],path,ref,names[ref],budget)
        else:
            raise ValueError
    except Exception as error:
        logging.warning('File index unavailable: %s',type(error).__name__)
        with db() as c:
            c.execute("UPDATE repos SET index_rev=NULL,index_state='Incomplete · retry indexing' WHERE id=? AND deep_index=1",(row['id'],))


def search(c, query):
    words = re.findall(r'\w+',query)[:12]
    if not words:
        return c.execute('SELECT * FROM repos ORDER BY url').fetchall()
    expr = ' AND '.join('"'+word+'"*' for word in words)
    return c.execute("""WITH hits AS (SELECT repo,min(path) AS matched FROM evidence WHERE evidence MATCH ? GROUP BY repo)
       SELECT repos.*, hits.matched FROM repos LEFT JOIN hits ON hits.repo=repos.id WHERE instr(lower(url),lower(?))>0 OR
       (ai_hash=readme_hash AND instr(lower(category||' '||summary),lower(?))>0) OR
       id IN (SELECT id FROM library WHERE library MATCH ?) OR
       (deep_index=1 AND index_rev IS NOT NULL AND matched IS NOT NULL) ORDER BY url""",(expr,query,query,expr)).fetchall()


def changed(path, url, fixture=False):
    if not fixture:
        validate_url(url)
    remote = {}
    for line in git(path, 'ls-remote', '--refs', '--', url, local=fixture).splitlines():
        oid, ref = line.split('\t', 1)
        remote['refs/current/' + ref.removeprefix('refs/')] = oid
    return remote != refs(path, 'refs/current/')


# The persisted due time is the queue entry for automatic work. A repository
# with a pending manual job has only one row and cannot be selected twice.
QUEUE_ORDER = """WHERE (job IS NOT NULL OR (automatic=1 AND due<=?))
    AND status NOT IN ('Syncing','Checking') ORDER BY
    CASE WHEN job LIKE 'release:%' THEN 2 WHEN job IS NULL THEN 1 ELSE 0 END,
    CASE WHEN job LIKE 'release:%' THEN job END, due, rowid"""


def waiting(c):
    return {row[0]:n for n,row in enumerate(
        c.execute('SELECT id FROM repos '+QUEUE_ORDER,(time.time(),)),1)}


def remove_archive(c,root,rid):
    """Caller holds the vault lock and an immediate database transaction."""
    if not re.fullmatch('[a-f0-9]{32}',rid):
        raise OSError('Invalid repository ID')
    parent=root/'repos'
    source=parent/rid
    if parent.is_symlink() or source.is_symlink():
        raise OSError('Unsafe archive path')
    staged=parent/('.deleting-'+rid)
    if staged.exists() or staged.is_symlink():
        raise OSError('Previous deletion needs attention')
    c.execute('DELETE FROM clone_tokens WHERE repo=?',(rid,))
    c.execute('DELETE FROM library WHERE id=?',(rid,))
    c.execute('DELETE FROM evidence WHERE repo=?',(rid,))
    enrichment.clear(c,rid)
    c.execute('DELETE FROM outbox WHERE repo=?',(rid,))
    c.execute('DELETE FROM submissions WHERE repo=?',(rid,))
    c.execute('DELETE FROM repos WHERE id=?',(rid,))
    try:
        source.rename(staged)
        moved=True
    except FileNotFoundError:
        moved=False
    try:
        c.commit()
    except sqlite3.Error:
        if moved: staged.rename(source)
        raise
    if moved:
        try: shutil.rmtree(staged)
        except OSError:
            logging.error('Storage cleanup incomplete for %s',rid)
            return False
    return True


def run_one(db, root, budget, lock):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT * FROM repos '+QUEUE_ORDER+' LIMIT 1',(time.time(),)).fetchone()
        if not row:
            pending = c.execute('SELECT * FROM repos WHERE last IS NOT NULL AND (bytes_used IS NULL OR activity IS NULL) LIMIT 1').fetchone()
            c.commit()
            if pending:
                index(db,pending,root/'repos'/pending['id'],budget)
            return
        job = row['job'] or 'auto'
        if job=='delete':
            # Release the database before waiting for an export to finish.
            c.commit()
            with lock:
                c.execute('BEGIN IMMEDIATE')
                if c.execute("SELECT 1 FROM repos WHERE id=? AND job='delete'",(row['id'],)).fetchone():
                    try:
                        remove_archive(c,root,row['id'])
                    except (OSError,sqlite3.Error):
                        c.rollback()
                        c.execute("UPDATE repos SET job=NULL,status='Deletion failed · check storage' WHERE id=? AND job='delete'",(row['id'],))
            return
        c.execute('UPDATE repos SET job=NULL,status=?,due=? WHERE id=?',
                  ('Checking' if job == 'check' else 'Syncing',
                   row['due'] if job in ('check','dependencies') or job.startswith('release:') else time.time()+row['hours']*3600, row['id']))
    report = reporter(row['id'])
    try:
        finish_job(db, row, job, root/'repos'/row['id'], budget, lock, report)
    except Exception:
        # Never leave an unclaimed busy row after a worker failure.
        with db() as c:
            c.execute("UPDATE repos SET status='Interrupted · retry' WHERE id=? AND job IS NULL AND status IN ('Syncing','Checking')",(row['id'],))
        raise
    finally:
        report(None)


def finish_job(db, row, job, path, budget, lock, report):
    last, comparison, checked = row['last'], row['comparison'], row['checked']
    packages = row['packages']
    arduino = row['arduino']
    coverage = row['coverage']
    next_job=None
    continuing=job.startswith('release:')
    if continuing:
        status='Release check finished'
        coverage=(coverage or '').split(' · GitHub · ')[0]
    try:
        with lock:
            if job == 'check' or (last and job == 'auto'):
                report('Checking for updates')
                comparison = 'Update available' if changed(path, row['url']) else 'Up to date'
                checked = time.time()
                status = 'Checked'
            if job == 'sync' or (job == 'auto' and (not last or comparison == 'Update available')):
                last, count = sync(path, row['url'], check=budget.check,report=report)
                status = f'Archived {count} refs'
                comparison, checked = 'Up to date', time.time()
            if last != row['last'] or job == 'dependencies':
                if job=='dependencies':
                    status='Dependencies checked'
                report('Checking dependencies')
                coverage='Dependency scan incomplete'
                packages = capture(path,budget.check,report)
                try:
                    names = tips(path)
                    arduino = offline.capture(path,names[primary(names)],budget.check,report,manual=job=="dependencies")
                except Exception as exc:
                    logging.warning('Arduino library check failed: %s',type(exc).__name__)
                    arduino = 'Arduino check incomplete · retry from Offline build'
                try:
                    names=tips(path)
                    oid=names[primary(names)]
                    tree=git(path,'ls-tree','-rz',oid).split('\0')
                    files=(line.partition('\t')[2] for line in tree)
                    systems=sorted({kind for f in files if (kind:=system(f))})
                    coverage='Detected '+', '.join(systems) if systems else 'No recognized build manifest'
                    rust=cargo_cache.capture(path,oid,budget.check,report,tree)
                    if rust:
                        coverage+=' · '+rust
                    try:
                        python_status=python_cache.capture(path,oid,budget.check,report,tree)
                    except Exception:
                        python_status='Python cache incomplete · check uv.lock and storage'
                    if python_status:
                        coverage+=' · '+python_status
                except Exception as exc:
                    coverage='Dependency scan incomplete · review build files'
                    logging.warning('Dependency inventory failed: %s',type(exc).__name__)
            if job=='dependencies' and ' · GitHub · ' in (row['coverage'] or ''):
                coverage+=' · GitHub · '+row['coverage'].split(' · GitHub · ',1)[1]
            if continuing or (last != row['last'] and row['release_auto']):
                attempt=int(job.split(':')[1]) if continuing else 1
                try:
                    def policy():
                        with db() as conn:
                            current=conn.execute('SELECT release_epoch,retain_two FROM repos WHERE id=?',(row['id'],)).fetchone()
                        return current['release_epoch']==row['release_epoch'],current['retain_two']
                    if policy()[0]:
                        assets,resume=release_files.capture_batch(path,row['url'],budget.release_check(),report,attempt,row['retain_two'],policy)
                    else:
                        assets,resume='GitHub · Release downloads paused',False
                    if assets:
                        coverage+=' · '+assets
                    if resume and attempt<release_files.MAX_PASSES:
                        next_job=f'release:{attempt+1:02d}'
                        status='Queued'
                    elif resume:
                        coverage+=' · Batch limit reached. Choose Resume releases.'
                except HTTPError as exc:
                    if exc.code in (403,429):
                        coverage+=' · GitHub · Access or rate limit. Wait before retrying.'
                    else:
                        coverage+=f' · GitHub · Release metadata unavailable (HTTP {exc.code}).'
                except (TimeoutError,URLError,ConnectionError):
                    if attempt<3:
                        next_job=f'release:{attempt+1:02d}'
                        status='Queued'
                        coverage+=' · GitHub · Connection interrupted. Retry queued.'
                    else:
                        coverage+=' · GitHub · Connection interrupted. Choose Resume releases.'
                except StorageFull:
                    coverage+=' · GitHub · Storage limit reached. Free space and recheck.'
                except Exception as exc:
                    coverage+=' · GitHub · Release check incomplete. Recheck to retry.'
                    logging.warning('Release check failed: %s',type(exc).__name__)
    except StorageFull as exc:
        status = f'Sync paused · {exc}'
    except Exception as exc:
        logging.warning('Job failed for %s: %s',row['id'],type(exc).__name__)
        status = 'Check failed · status unknown' if job == 'check' else 'Sync failed · check public URL and connectivity'
        comparison = None
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if next_job and c.execute('SELECT release_epoch FROM repos WHERE id=?',(row['id'],)).fetchone()[0]!=row['release_epoch']:
            next_job=None
            status='Release downloads paused'
        if not next_job and (continuing or last != row['last']):
            enrichment.queue(c,row['id'])
        if last != row['last']:
            c.execute('UPDATE repos SET activity=NULL WHERE id=?',(row['id'],))
        c.execute('UPDATE repos SET job=?,status=?,last=?,comparison=?,checked=?,packages=?,arduino=?,coverage=? WHERE id=?',
                  (next_job,status,last,comparison,checked,packages,arduino,coverage,row['id']))

    if continuing:
        with db() as c:
            c.execute('UPDATE repos SET bytes_used=? WHERE id=?',(usage(path),row['id']))
    elif last != row['last'] or job=='dependencies':
        report('Indexing repository')
        index(db,row,path,budget)
