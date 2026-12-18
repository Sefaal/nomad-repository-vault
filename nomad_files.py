"""Administrator-reviewed maintenance of receipted NOMAD uploads."""
from collections import Counter
import hashlib
import hmac
from html import escape
import http.client
import json
import re
import time
from urllib.parse import urlsplit

import coordination
import knowledge
import reconciliation
from assistant_jobs import endpoint
from dashboard import page

ACTIONS={'prune':'Delete inactive superseded files','retire':'Deactivate superseded files','disable':'Deactivate matching files',
         'enable':'Reactivate current files','delete':'Permanently delete inactive files'}


def select(rows,receipts,current,project,rid,scope,op):
    """Accept only exact server-generated names, original collections and upload paths."""
    counts=Counter(row.get('fileName') for row in rows)
    matched={}
    skipped=0
    for row in rows:
        name=row.get('fileName','')
        if not isinstance(name,str) or not name.startswith('vault-') or '-'+rid[:10]+'-' not in name:
            continue
        key=receipts.get(name,'')
        m=re.fullmatch(r'vault-([a-z]+(?:-[0-9]+)?)-'+rid[:10]+r'-([a-f0-9]{12})\.txt-[a-f0-9]{12}\.txt',name)
        topic=m[1].split('-')[0] if m else ''
        if scope!='all' and topic and topic!=scope:
            continue
        if (not m or topic not in knowledge.TOPICS or not key or key[:12]!=m[2]
            or counts[name]!=1 or row.get('isUserUpload') is not True
            or row.get('state')!='indexed' or type(row.get('active')) is not bool
            or not re.fullmatch(r'/(?:[\w-]+/)*storage/kb_uploads/'+re.escape(name),row.get('source',''))
            or row.get('collection') not in {knowledge.collection_name(project,topic,rid,p)
                                             for p in ('rv - ','repository vault - ')}):
            skipped+=1
            continue
        matched[key]=(topic,row['source'],row['active'])
    ready={topic for topic,keys in current.items() if keys and all(
        k in matched and matched[k][0]==topic and matched[k][2] for k in keys)}
    changes=[]
    for key,(topic,source,active) in matched.items():
        latest=key in current.get(topic,set())
        if ((op=='retire' and active and not latest and topic in ready)
            or (op=='prune' and not active and not latest and topic in ready)
            or (op=='enable' and not active and latest)
            or (op=='disable' and active) or (op=='delete' and not active)):
            changes.append((source,key,latest))
    return sorted(changes),skipped


def plan(db,path,origin,dest,rid,scope,op):
    if coordination.read_status(dest,'/api/rag/active-jobs')!=[]:
        raise ValueError
    rows=coordination.read_status(dest,'/api/rag/files',6*1024*1024)['files']
    if not isinstance(rows,list) or not rows or len(rows)>=10000:
        raise ValueError
    with db() as c:
        row=c.execute("SELECT url FROM repos WHERE id=? AND deep_index=1 AND job IS NULL AND enhance_due IS NULL",(rid,)).fetchone()
        if not row or c.execute('SELECT 1 FROM outbox WHERE repo=?',(rid,)).fetchone():
            raise ValueError
        project=row[0].split('/',3)[-1]
        receipts={s[len(reconciliation.PREFIX):]:k for k,s in c.execute(
            'SELECT digest,state FROM submissions WHERE repo=?',(rid,)) if s.startswith(reconciliation.PREFIX)}
        current={}
        packets=[]
        progress={}
        only=None if scope in ('all','releases') else scope
        for topic,_,_ in knowledge.documents(c,rid,origin,path,progress=progress,packets=packets,only=only):
            base=topic.split('-')[0]
            if scope not in ('all',base):
                continue
            saved={}
            _,_,pending,blocked=knowledge.delivery(c,rid,topic,packets,dest,saved)
            keys=current.setdefault(base,set())
            keys.update(saved)
            if pending or blocked or len(saved)!=len(set(packets)) or (
                topic in progress and progress[topic][0]!=progress[topic][1]):
                keys.add(None)  # incomplete replacement, never retire
    changes,skipped=select(rows,receipts,current,project,rid,scope,op)
    return project,changes,skipped


def change(dest,source,op):
    url=urlsplit(endpoint(dest))
    cls=http.client.HTTPSConnection if url.scheme=='https' else http.client.HTTPConnection
    conn=cls(url.hostname,url.port,timeout=15)
    payload={'source':source}
    method,path='DELETE','/api/rag/files'
    if op not in ('delete','prune'):
        method,path='POST','/api/rag/files/active'
        payload['active']=op=='enable'
    try:
        conn.request(method,path,json.dumps(payload),{'Content-Type':'application/json'})
        response=conn.getresponse()
        if response.status!=200 or not json.loads(response.read(8192)).get('message'):
            raise ValueError
    finally:
        conn.close()


def manage(db,root,origin,dest,token,data,gate,report=None):
    rid,scope,op=(data[k][0] for k in ('id','scope','operation'))
    if not dest or not re.fullmatch('[a-f0-9]{32}',rid) or scope not in (*knowledge.TOPICS,'all') or op not in ACTIONS:
        raise ValueError
    done=total=0
    def finish(prefix,message):
        if report:
            report(done,total,message)
        return page(prefix+'<p>'+message+'</p>')
    back=f'<a href="/knowledge/{rid}">Back to knowledge documents</a>'
    if not gate.lock.acquire(False):
        return finish(back,'Vault is busy. Try again after current work finishes.')
    try:
        project,changes,skipped=plan(db,root/'repos'/rid,origin,dest,rid,scope,op)
        label=knowledge.TOPICS.get(scope,'Entire repository')
        header=f'{back}<h1>{ACTIONS[op]}</h1><section><h2>{escape(project)} · {label}</h2><p>{escape(dest)}</p>'
        signature=hmac.new(token.encode(),json.dumps([rid,dest,scope,op,changes]).encode(),hashlib.sha256).hexdigest()
        if 'confirm' not in data:
            names=''.join(f'<li>{escape(s.split("/")[-1])} · {"current" if latest else "older"}</li>' for s,_,latest in changes)
            form=''
            if changes:
                inputs=''.join(f'<input type="hidden" name="{k}" value="{escape(v)}">' for k,v in
                    dict(id=rid,scope=scope,operation=op,csrf=token,confirm=signature).items())
                warning=('Permanent removal includes any current files you have disabled. You must resend them to restore access.'
                         if op=='delete' else 'Permanent removal cannot be undone.' if op=='prune' else 'This changes search visibility for all NOMAD users.')
                form=f"""<details><summary>Review filenames</summary><ul>{names}</ul></details>
                <form method="post" action="/manage-nomad" id="batch-confirm">{inputs}
                <p>{warning}</p><label><input required type="checkbox" name="approve"> I confirm these {len(changes)} changes</label>
                <button>{ACTIONS[op]}</button></form>
                <div id="batch-progress" hidden><p role="status"></p>
                <progress aria-label="File changes acknowledged by NOMAD" max="{len(changes)}" value="0"></progress>
                <p class="muted"></p></div>"""
            return page(header+f'<p>{len(changes)} eligible · {skipped} unverified files skipped.</p>'
                        '<p>Retirement requires all current files for that topic to be indexed and active. Deletion only affects inactive files.</p>'+form+'</section>')
        if not changes or data.get('approve')!=['on'] or not hmac.compare_digest(signature,data['confirm'][0]):
            return finish(back,'Selection changed or unconfirmed. Preview again.')
        total=len(changes)
        start=last=time.monotonic()
        if report:
            report(0,total,'')
        for source,key,_ in changes:
            if done and done%10==0 and (time.monotonic()-start>90 or coordination.read_status(dest,'/api/rag/active-jobs')!=[]):
                break
            change(dest,source,op)
            if op in ('delete','prune'):
                with db() as c:
                    c.execute('DELETE FROM submissions WHERE repo=? AND digest=? AND state=?',
                        (rid,key,reconciliation.PREFIX+source.split('/')[-1]))
            done+=1
            if report and done<total and time.monotonic()-last>=0.25:
                report(done,total,'')
                last=time.monotonic()
        message='Preview again for the remainder.' if done<len(changes) else 'Check NOMAD to verify the result.'
        return finish(header+'</section>',f'NOMAD acknowledged {done} of {total} changes. {message}')
    except (ValueError,KeyError,TypeError,AttributeError,OSError,http.client.HTTPException):
        return finish(back,f'Stopped after {done} confirmed changes. Check NOMAD availability and wait for jobs to finish, then preview again.')
    finally:
        gate.lock.release()
        if 'confirm' in data:
            reconciliation.invalidate(dest)
