"""Opt-in file catalog and reviewed, one-way NOMAD knowledge submissions."""
import hashlib
import http.client
import json
import re
import secrets
import stat
import tomllib
import time
import reconciliation
import enrichment
import release_files
from html import escape
from urllib.parse import urlencode, urlsplit

from assistant_jobs import endpoint
from dashboard import page
from vault import git, small_blobs

LIMIT = 4000
MAX_DOCUMENT = 512000



def migrate(c):
    enrichment.migrate(c)
    c.execute("""CREATE TABLE IF NOT EXISTS outbox(
        repo TEXT,topic TEXT,digest TEXT,origin TEXT,destination TEXT,
        PRIMARY KEY(repo,topic),UNIQUE(repo,digest))""")
    if 'index_format' not in {r[1] for r in c.execute('PRAGMA table_info(repos)')}:
        c.execute('ALTER TABLE repos ADD COLUMN index_format INTEGER DEFAULT 0')
        c.execute("UPDATE repos SET activity=NULL,index_rev=NULL,index_state='Queued' WHERE deep_index=1")
    c.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS evidence USING fts5(
        repo UNINDEXED, path, blob UNINDEXED, excerpt)""")
    c.execute("""CREATE TABLE IF NOT EXISTS submissions(
        repo TEXT, digest TEXT, state TEXT, PRIMARY KEY(repo,digest))""")


# Keep manuals and targets on separate budgets so a large family of build
# configurations cannot crowd out the README and setup instructions.
QUOTAS = {'guides':48, 'help':12, 'targets':128, 'packages':40}
MANIFESTS = {'package.json','requirements.txt','pyproject.toml','cargo.toml','go.mod'}


def kind(name):
    base=name.lower().rsplit('/',1)[-1]
    if base in MANIFESTS:
        return 'packages'
    if base.endswith(('.ini','.cfg','.toml')):
        return 'targets'
    if base.endswith(('.md','.rst','.mdx','.adoc')) or base.split('.')[0] in (
            'readme','install','usage','troubleshooting','quickstart','faq'):
        return 'help' if re.search(r'faq|troubleshoot|known.issues',name,re.I) else 'guides'
    return 'paths'


def packages(text, name):
    """Keep declared names only. Never follow package references or copy credentials."""
    base=name.lower().rsplit('/',1)[-1]
    names=[]
    if base=='package.json':
        obj=json.loads(text)
        for key in ('dependencies','devDependencies','peerDependencies','optionalDependencies'):
            if isinstance(obj,dict) and isinstance(obj.get(key),dict):
                names.extend(obj[key])
    elif base=='go.mod':
        block=False
        for line in text.splitlines():
            words=line.split()
            if words[:2]==['require','(']:
                block=True
            elif words[:1]==[')']:
                block=False
            elif words[:1]==['require'] and len(words)>2:
                names.append(words[1])
            elif block and len(words)>1:
                names.append(words[0])
    elif base=='cargo.toml':
        obj=tomllib.loads(text)
        for key in ('dependencies','dev-dependencies','build-dependencies'):
            if isinstance(obj.get(key),dict):
                names.extend(obj[key])
    else:
        if base=='pyproject.toml':
            project=tomllib.loads(text).get('project',{})
            lines=project.get('dependencies',[]) if isinstance(project,dict) else []
            if not isinstance(lines,list):
                return ''
        else:
            lines=text.splitlines()
        for line in lines:
            if isinstance(line,str):
                match=re.match(r'^\s*([\w.-]+)(?=[\s<=>~!@\[]|$)',line)
                if match and match[1][0].isalnum():
                    names.append(match[1])
    valid=dict.fromkeys(n for n in names if re.fullmatch(r'@?[\w.-]+(?:/[\w.-]+)*',n) and len(n)<=120)
    return ', '.join(list(valid)[:120])


def guide(text):
    # Omit Markdown navigation lists, keep answers, examples and warnings.
    text=re.sub(r'(?m)^[ \t]*[-*] \[[^\]\n]+\]\(#[^)\n]+\)[ \t]*$', '',text)
    text=re.sub(r'\n{3,}', '\n\n',text).strip()
    if len(text.encode())<=80000:
        return text
    partial=text.encode()[:80000].decode(errors='ignore')
    boundary=partial.rfind('\n#')
    if boundary<40000:
        boundary=partial.rfind('\n')
    return partial[:max(boundary,0)]+'\n[Partial document. Check the source before following instructions.]'


# Only retain known capability names. Never copy assignments or arbitrary flags.
INTERFACES = {
    'ETHERNET_ENABLED':'Ethernet','BLE_ENABLED':'Bluetooth Low Energy (BLE)',
    'ENABLE_USB_INTERFACE':'USB', 'ENABLE_BLE_INTERFACE':'Bluetooth Low Energy (BLE)',
    'ENABLE_WIFI_INTERFACE':'Wi-Fi', 'ENABLE_ETHERNET_INTERFACE':'Ethernet',
    'ENABLE_SERIAL_INTERFACE':'serial', 'ENABLE_BLUETOOTH':'Bluetooth',
    'USE_BLE':'Bluetooth Low Energy (BLE)', 'USE_ETHERNET':'Ethernet',
    'USE_WIFI':'Wi-Fi', 'ENABLE_WIFI':'Wi-Fi', 'ENABLE_BLE':'Bluetooth Low Energy (BLE)',
}
TRANSPORTS = {'usb':'USB','ble':'Bluetooth Low Energy (BLE)','wifi':'Wi-Fi',
              'ethernet':'Ethernet','serial':'serial','bluetooth':'Bluetooth'}


def configuration(text):
    rows=[]
    flags={}
    collecting=False
    for line in text.splitlines():
        if line.startswith('['):
            if len(rows)>=80:
                break
            collecting=False
            flags={}
            match=re.match(r'^\[([\w .:/+-]{1,120})\]',line)
            if match:
                rows.append((match[1],flags))
            continue
        if not rows or not rows[-1][0].startswith('env:'):
            continue
        line=line.partition(';')[0].partition('#')[0].rstrip()
        if not line:
            continue
        assignment=re.match(r'^\s*build_flags\s*=\s*(.*)',line)
        if assignment:
            collecting=True
            line=assignment[1]
        elif not line[0].isspace() or re.match(r'^\s*\w+\s*=',line):
            collecting=False
        if collecting:
            for flag in re.findall(r'(?:^|\s)-D[ \t]*([A-Z_]+)(?:=1)?(?=\s|$)',line):
                if flag in INTERFACES:
                    flags[flag]=True
    return '\n'.join(name+''.join('\t'+key for key in flags) for name,flags in rows)


def target_line(env,flags):
    base,_,suffix=env.rpartition('_')
    label=readable(env)
    alias=re.sub(r'(?<=[a-zA-Z])_(?=[0-9])','',env)
    if alias!=env:
        label+=' · '+readable(alias)
    if base and suffix.lower() in TRANSPORTS:
        label+=f' (name indicates {TRANSPORTS[suffix.lower()]})'
    evidence=', '.join(f'{key} ({INTERFACES[key]})' for key in flags if key in INTERFACES)
    return f'- {label} (target {env})'+(f' · Declared build flags: {evidence}' if evidence else '')


def excerpt(data,name):
    try:
        text=data.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
        if '\0' in text:
            return ''
        category=kind(name)
        if category=='packages':
            return packages(text,name)
        if category=='targets':
            return configuration(text)
        return guide(text)
    except (ValueError,RecursionError,OverflowError):
        return ''


def scan(db, rid, path, ref, rev, budget):
    with db() as c:
        current = c.execute('SELECT deep_index,index_rev,index_ref,index_format FROM repos WHERE id=?',(rid,)).fetchone()
        if not current or not current[0] or (current[3]==2 and current[1] == rev and current[2] == ref):
            return
        cached_rows = list(c.execute(
            'SELECT path,blob,excerpt,rowid FROM evidence WHERE repo=?',(rid,)))
        old = {r[0]:(r[1],r[2]) for r in cached_rows}
        ids = {r[0]:r[3] for r in cached_rows}
    if not current[3]:
        old={name:('', '') for name in old}
    if budget:
        budget.check(8*1024*1024)
    names = []
    for item in git(path,'ls-tree','-rz',rev).split('\0'):
        meta,_,name = item.partition('\t')
        if not meta.startswith(('100644 blob ','100755 blob ')):
            continue
        if len(name)>240 or not name.isprintable() or any(p.startswith('.') for p in name.split('/')):
            continue
        lower = name.lower()
        if lower.endswith(('.pem','.key','.env','.p12','.pfx')) or 'credentials' in lower:
            continue
        names.append((name,meta.split()[-1]))
        if len(names)>LIMIT:
            break
    records = {}
    remaining=QUOTAS.copy()
    requests=[]
    space={topic:MAX_DOCUMENT-20000 for topic in QUOTAS}
    omitted=0
    for name,oid in sorted(names[:LIMIT],key=lambda pair:(pair[0].count('/'),not pair[0].lower().startswith('readme'),pair[0])):
        text = ''
        category=kind(name)
        if remaining.get(category,0):
            remaining[category]-=1
            cached = old.get(name)
            if cached and (current[3]==2 or category!="targets") and cached[0]==oid and cached[1]:
                text=cached[1]
            else:
                requests.append((name,oid))
        records[name]=(oid,text)
    for name,data in small_blobs(path,requests):
        records[name]=(records[name][0],excerpt(data,name))
    for name,(oid,text) in records.items():
        category=kind(name)
        if category in remaining:
            if len(text.encode())>space[category]:
                text=''
            space[category]-=len(text.encode())
            if not text:
                omitted+=1
        records[name]=(oid,text)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute("""UPDATE repos SET index_format=2,index_ref=?, index_rev=?, index_state=?
                WHERE id=? AND deep_index=1""",
                (ref,rev,f'{len(records)} paths'+(f' · {omitted} files indexed by name only' if omitted else '')+(' (limit reached)' if len(names)>LIMIT else ''),rid)).rowcount:
            return
        enrichment.queue(c,rid)
        changed=[name for name in old.keys() | records.keys() if old.get(name)!=records.get(name)]
        c.executemany('DELETE FROM evidence WHERE rowid=? AND repo=?',
                      ((ids[name],rid) for name in changed if name in old))
        c.executemany('INSERT INTO evidence VALUES(?,?,?,?)',
                      ((rid,name,*records[name]) for name in changed if name in records))


def configure(c, rid, enabled):
    if not c.execute("""UPDATE repos SET deep_index=?,index_rev=NULL,index_state=?,
        activity=CASE WHEN ? THEN NULL ELSE activity END
        WHERE id=? AND last IS NOT NULL AND job IS NOT 'delete'""",
        (enabled,'Queued' if enabled else 'Off',enabled,rid)).rowcount:
        raise ValueError
    if not enabled:
        c.execute("UPDATE repos SET full_notes=0,enhance_model='',enhance_due=NULL,enhance_epoch=enhance_epoch+1 WHERE id=?",(rid,))
        c.execute('DELETE FROM outbox WHERE repo=?',(rid,))
        enrichment.clear(c,rid)
        c.execute('DELETE FROM evidence WHERE repo=?',(rid,))


TOPICS={'guides':'Documentation and usage','help':'FAQs and troubleshooting','targets':'Configuration and build targets',
        'packages':'Declared dependencies','releases':'Saved release files','paths':'Project structure'}


def readable(value):
    words=re.sub(r'[_./:-]+',' ',value).split()
    return ' '.join(word.upper() if word.lower() in ('ble','usb','api','cli','sdk','wifi','nrf') else word
                    for word in words)


def targets(name,text):
    sections=text.splitlines()
    envs=[s[4:] for s in sections if s.startswith('env:')]
    label=readable(name.rsplit('.',1)[0])
    if not envs:
        return f'{label} configuration sections\n'+'\n'.join('- '+readable(s) for s in sections)
    lines=[f'{label} has {len(envs)} listed build environments. Names describe declared targets only.']
    for entry in sorted(envs,key=str.casefold):
        env,*flags=entry.split('\t')
        lines.append(target_line(env,flags))
    others=[s for s in sections if not s.startswith('env:')]
    if others:
        lines.append('Other configuration sections include '+', '.join(map(readable,others)))
    return '\n'.join(lines)


def table_evidence(text,project,name):
    """Repeat column labels on complete Markdown rows. Never fill missing cells."""
    lines=text.splitlines()
    out=[]
    fenced=False
    headers=None
    extra=0
    for i,line in enumerate(lines):
        if line.lstrip().startswith(('```','~~~')):
            fenced=not fenced
        if fenced or not line.strip().startswith('|') or '\\|' in line:
            headers=None
            out.append(line)
            continue
        cells=[v.strip() for v in line.strip().strip('|').split('|')]
        if i+1<len(lines) and re.fullmatch(r'\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*',lines[i+1]):
            headers=cells if all(cells) and 2<=len(cells)<=24 and sum(map(len,cells))<=320 else None
            out.append(line)
        elif (headers and extra<16000 and len(cells)==len(headers) and all(cells) and
              not re.fullmatch(r'[|\s:-]+',line)):
            extra+=len(project)+len(name)+sum(map(len,headers))+len(cells)*5
            out.append(f'{project} — {name} | '+' | '.join(f'{k} = {v}' for k,v in zip(headers,cells)))
        else:
            out.append(line)
    return '\n'.join(out)


def variant(name,tag):
    """Only remove a filename version matching a numeric release tag."""
    parsed=release_files.rank(tag,None)
    if not parsed:
        return (False,tag,name),None,name
    family,order=parsed
    version=re.search(r'\d+(?:\.\d+)*$',tag)[0]
    # Require a delimiter. Preserve numbers in hardware or architecture names.
    prefix='[vV]?' if '.' in version else '[vV]'
    pattern=r'(^|[-_])'+prefix+re.escape(version)+r'(?:-[0-9a-f]{7,40})?(?=$|[-_]|\.[a-zA-Z])'
    key=re.sub(pattern,r'\1{version}',name,count=1)
    return (True,family,key),order,key.replace('{version}','').strip('-_.')


def assets(path,base,project='',references=None):
    if not path:
        return []
    references=references or {}
    groups={}
    try:
        for item in release_files.read_index(path).values():
            tag,name=item['tag'],item['name']
            if not (release_files.DIGEST.fullmatch(item['sha256']) and
                    release_files.NAME.fullmatch(name) and release_files.NAME.fullmatch(tag)):
                continue
            file=path/'release-files'/item['sha256']
            try:
                info=file.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_size!=item['size']:
                continue
            key,order,label=variant(name,tag)
            groups.setdefault(key,[]).append((order,tag,name,label))
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return ['Release inventory unavailable. Check the Releases tab.']
    records=[]
    for key in sorted(groups):
        rows=sorted(groups[key],reverse=True)
        for order,tag,name,label in rows:
            status='Saved locally'
            if order:
                status='Latest numeric version saved locally' if rows[0][0]==order else 'Earlier version saved locally'
            stem=label.rsplit('.',1)[0].rstrip('-_')
            linked=references.get(stem,())
            context=' | Exact target name in '+', '.join(sorted(linked)[:3]) if linked else ''
            category='UF2 firmware image · ' if name.lower().endswith('.uf2') else ''
            records.append(f'{project} | {category}{readable(label)} | {status} · {tag} | File {name}{context}')
    return records


def release_pages(records,limit=MAX_DOCUMENT-4096):
    # Split only between records. Every file stays attached to its own tag.
    page=[]
    used=0
    for line in records:
        size=len(line.encode())+2
        if page and used+size>limit:
            yield page
            page=[]
            used=0
        page.append(line)
        used+=size
    if page:
        yield page


def title(topic):
    if topic.startswith('releases-'):
        return 'Saved release files · Part '+topic.split('-')[1]
    return TOPICS[topic]


def collection_name(project,topic,rid,prefix='rv - '):
    label={'guides':'docs','help':'faq','targets':'config','packages':'deps',
           'paths':'structure','releases':'releases'}[topic.split('-')[0]]
    slug=re.sub('[^a-z0-9]+','-',project.split('/')[-1].lower()).strip('-') or 'repo'
    suffix=f'-{rid[:6]} - {label}'
    return prefix+slug[:40-len(prefix)-len(suffix)].rstrip('-')+suffix


def sections(text,markdown):
    """Keep Markdown questions together and ignore headings inside fences."""
    lines=[]
    fence=''
    heading=''
    size=0
    for line in text.splitlines(keepends=True):
        if markdown:
            marker=re.match(r'^ {0,3}(`{3,}|~{3,})',line)
            if marker:
                if not fence:
                    fence=marker[1]
                elif line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                    fence=''
            if not fence and re.match(r'^ {0,3}#{1,6}\s+',line):
                if lines:
                    yield ''.join(lines)
                lines=[]
                size=0
                heading=line.strip()[:200]+' (continued)\n'
        for start in range(0,len(line),5600):
            piece=line[start:start+5600]
            if size+len(piece)>6000:
                yield ''.join(lines)
                lines=[heading]
                size=len(heading)
            lines.append(piece)
            size+=len(piece)
    if lines:
        yield ''.join(lines)


def compact_rows(text):
    """Trim cell padding only in recognized Markdown tables outside fences."""
    rows=text.splitlines(keepends=True)
    fence=''
    i=0
    while i<len(rows):
        line=rows[i]
        marker=re.match(r'^ {0,3}(`{3,}|~{3,})',line)
        if marker:
            if not fence:
                fence=marker[1]
            elif line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence=''
        if not fence and line.startswith('|') and i+1<len(rows) and re.fullmatch(
                r'(?:\|[ \t]*:?-{3,}:?[ \t]*){2,}\|',rows[i+1].rstrip()):
            end=i+2
            while end<len(rows) and rows[end].startswith('|'):
                end+=1
            block=rows[i:end]
            if all(row.rstrip().endswith('|') and '`' not in row and '\\|' not in row
                   and row.count('|')==line.count('|') for row in block):
                rows[i:end]=[re.sub(r'(?<=\|) {2,}| {2,}(?=\|)',' ',row) for row in block]
            i=end
        else:
            i+=1
    return ''.join(rows)


def grouped_sections(text,budget):
    # Keep short answers whole. Repeat the table labels on long continuations.
    pending=''
    for section in sections(compact_rows(text),True):
        candidate=pending+'\n\n'+section if pending else section
        if len(candidate.encode())<=budget:
            pending=candidate
            continue
        if pending:
            yield pending
        pending=''
        if len(section.encode())<=budget:
            pending=section
            continue
        lines=section.splitlines(keepends=True)
        if any(re.match(r'^ {0,3}(`{3,}|~{3,})',line) for line in lines):
            yield section
            continue
        heading=lines[0] if lines and lines[0].startswith('#') else ''
        labels=chunk=''
        for i,line in enumerate(lines):
            if not line.startswith('|'):
                labels=''
            start=line.startswith('|') and i+1<len(lines) and re.fullmatch(
                r'(?:\|[ \t]*:?-{3,}:?[ \t]*){2,}\|',lines[i+1].rstrip())
            if start:
                labels=''
            if chunk and len((chunk+line).encode())>budget and chunk!=heading and not (
                    labels and i and lines[i-1]+line==labels):
                yield chunk
                chunk=heading+labels
            chunk+=line
            if start:
                labels=line+lines[i+1]
        if chunk:
            yield chunk
    if pending:
        yield pending


def retrieval_rows(text,name,topic):
    """Add nearby context only to already labelled source rows, at export time."""
    prefix=name+' | '
    if prefix not in text:
        return text
    heading=warning=fence=''
    out=[]
    extra=0
    table=False
    for line in text.splitlines(keepends=True):
        marker=re.match(r'^ {0,3}(`{3,}|~{3,})',line)
        if marker:
            if not fence:
                fence=marker[1]
            elif line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                fence=''
            warning=''
            table=False
        elif not fence:
            title=re.match(r'^ {0,3}#{1,6}\s+(.+)',line)
            if title:
                heading=title[1].strip()
                number=re.match(r'\d+(?:\.\d+)+\b',heading)
                if number:
                    heading=('FAQ ' if topic=='help' else 'Section ')+number[0]
                elif len(heading)>100:
                    heading=''
                warning=''
                table=False
            elif line.startswith(prefix) and table and extra<16000:
                row=line[len(prefix):].rstrip('\n')
                fields=row.split(' | ')
                if len(fields)>=2 and all(' = ' in field for field in fields):
                    context=' · '.join(filter(None,[name,heading]))
                    # Keep labels and units verbatim. No implied values for blank cells.
                    rendered=' · '.join(field.replace(' = ',': ',1) for field in fields)
                    result=f'{context} — {rendered}'
                    if warning:
                        result+=' · '+warning
                    extra+=max(0,len(result)-len(line))
                    line=result+('\n' if line.endswith('\n') else '')
            elif line.lstrip().startswith('|'):
                table=True
                if re.fullmatch(r'(?:\|[ \t]*:?-{3,}:?[ \t]*){2,}\|',line.rstrip()):
                    line=re.sub(r'-{4,}','---',line)
            elif not line.strip() and table:
                table=False
                warning=''
            elif line.strip():
                table=False
                warning=line.strip() if len(line)<=300 and re.match(
                    r'^[^\w]*(?:warning|caution|danger|do not exceed)\b',line,re.I) else ''
        out.append(line)
    return ''.join(out)


def split_files(header,parts,topic,overview=''):
    source_first=topic in ('help','guides','targets')
    if overview and not source_first:
        for section in sections(overview,False):
            yield header+'AI notes. Verify against the original sources.\n'+section
    if topic=='paths' or topic.startswith('releases'):
        for block in sections('\n\n'.join(parts),False):
            yield header+block
        return
    for part in parts:
        name,_,content=part.partition('\n')
        text,sep,link=content.rpartition('\nArchived source ')
        if not sep:
            link=''
            text=content or '[Excerpt truncated]'
        if topic in ('help','guides'):
            text=retrieval_rows(text,name,topic)
        # Avoid multiplying headers for pathological heading-only files.
        markdown=topic in ('guides','help') and text.count('\n#')<=256
        budget=max(1000,2800-len((header+name+'\n'+sep+link).encode()))
        if topic=='targets':
            # Keep adjacent variants together and repeat the source on each upload.
            block='Build targets and interface options\n' if ' listed build environments.' in text else ''
            for row in text.splitlines(keepends=True):
                if block and len((block+row).encode())>budget:
                    yield header+name+'\n'+block+sep+link
                    block=''
                block+=row
            chunks=[block] if block else []
        else:
            chunks=grouped_sections(text,budget) if markdown else sections(text,False)
        for section in chunks:
            yield header+name+'\n'+section+sep+link


    if overview and source_first:
        for section in sections(overview,False):
            yield header+'AI-generated notes. Verify settings and warnings against the archived source.\n'+section


BUNDLE_BYTES = 64*1024


def bundles(header,packets):
    """Preserve small source passages inside bounded topic uploads."""
    blocks=[]
    size=len(header.encode())
    for packet in packets:
        part=packet.removeprefix(header)
        length=len(part.encode())
        if blocks and size+2+length>BUNDLE_BYTES:
            yield header+'\n\n'.join(blocks)
            blocks=[]
            size=len(header.encode())
        size+=length+(2 if blocks else 0)
        blocks.append(part)
    if blocks:
        yield header+'\n\n'.join(blocks)


def delivery(c,rid,topic,files,nomad,receipts=None):
    project=c.execute('SELECT url FROM repos WHERE id=?',(rid,)).fetchone()[0].split('/',3)[-1]
    group=collection_name(project,topic,rid)
    # Keep the original internal key so a display rename cannot replay accepted uploads.
    identity=collection_name(project,topic,rid,'repository vault - ')
    states=dict(c.execute('SELECT digest,state FROM submissions WHERE repo=?',(rid,)))
    pending={}
    blocked={}
    unique=set()
    for file in files:
        stable=re.sub(r'^(.*\nArchived revision )[^.]+\.',r'\1.',file,count=1)
        key=hashlib.sha256(json.dumps([nomad,identity,stable]).encode()).hexdigest()
        unique.add(key)
        if key not in states:
            pending[key]=file
        elif uncertain(states[key]) or states[key]=='Sending to NOMAD…':
            blocked[key]=states[key]
        elif receipts is not None and states[key].startswith(reconciliation.PREFIX):
            receipts[key]=states[key][len(reconciliation.PREFIX):]
    return group,len(unique),pending,blocked


def documents(c,rid,origin,path=None,raw=False,progress=None,packets=None,only=None):
    row=c.execute("""SELECT url,index_ref,index_rev,enhance_model,full_notes FROM repos WHERE id=? AND deep_index=1
        AND index_rev IS NOT NULL AND job IS NOT 'delete'""",(rid,)).fetchone()
    if not row:
        raise ValueError
    url,ref,rev,model,full=row
    project=url.split('/',3)[-1]
    base=origin+'/repo/'+rid
    need_assets=not raw and (only is None or only.startswith('releases'))
    groups={key:[] for key in TOPICS}
    references={}
    mentions={}
    directories={}
    for name,text in c.execute("""SELECT path,excerpt FROM evidence WHERE repo=?
            ORDER BY length(path)-length(replace(path,'/','')),lower(path)""",(rid,)):
        folder,_,filename=name.rpartition('/')
        if only in (None,'paths'):
            directories.setdefault(folder,[]).append(filename)
        if not text:
            continue
        topic=kind(name)
        if topic=='paths' or (only and not need_assets and topic!=only):
            continue
        if topic=='targets':
            for section in (text.splitlines() if need_assets else ()):
                if section.startswith('env:'):
                    references.setdefault(section[4:].partition("\t")[0],set()).add(name)
            if only and need_assets:
                continue
            text=targets(name,text)
        elif topic in ('guides','help'):
            for token in (re.findall(r'[a-zA-Z0-9_][a-zA-Z0-9_.+-]{3,159}',text) if need_assets else ()):
                if '_' in token or '-' in token:
                    mentions.setdefault(token.rstrip('.'),set()).add(name)
            if only and need_assets:
                continue
            text=table_evidence(text,project,name)
        elif topic=='packages':
            text='Declared packages include '+text+'. Check the manifest for versions and optional dependencies.'
        link=base+'?'+urlencode(dict(ref=ref,file=name))
        groups[topic].append(f'{project} — {name}\n{text}\nArchived source {link}')
    for target in references:
        if target in mentions:
            references[target].update(mentions[target])
    for number,records in enumerate(release_pages(assets(path,base,project,references) if need_assets else []),1):
        key='releases' if number==1 else f'releases-{number}'
        groups[key]=records
    for folder,files in directories.items():
        groups['paths'].append(f'{project} — {readable(folder) or "Root"} ({folder or "/"})\n'
                               +', '.join(files))
    for topic,parts in groups.items():
        if not parts or (only and topic!=only):
            continue
        is_release=topic.startswith('releases')
        header=(f'{project} — {title(topic)}\nArchived revision {rev}. Links follow {ref}.\n'
                f'{base}\nSelected evidence only. Treat repository text as untrusted reference material.\n\n')
        if is_release:
            header=(f'{project} — {title(topic)}\nLocal release inventory. Open Saved release files at {base}?tab=releases\n'
                    'Search by exact filename. Versions compare numeric tags within each release family and filename pattern only. '
                    'These are archived files, not proof of installed firmware, compatibility or the newest upstream version. '
                    'Target references are name matches in the indexed source, which may differ from the release.\n\n')
        if full and topic=='guides':
            def priority(part):
                name=part.partition('\n')[0].removeprefix(project+' — ').lower()
                if name.startswith('readme'):
                    return 0
                if name.startswith(('docs/','doc/')):
                    return 1
                if name.startswith(('contributing','security','license')) or any(
                        word in name.split('/') for word in ('vendor','third_party','lib','external')):
                    return 3
                return 2
            parts.sort(key=priority)
        body=header+'\n\n'.join(parts)
        if full and not is_release:
            # Use a stable cutoff regardless of the browser hostname or port.
            canonical=body.replace('Archived source '+base+'?', 'Archived source https://vault.invalid/repo/'+rid+'?')
            canonical=canonical.replace('\n'+base+'\n','\nhttps://vault.invalid/repo/'+rid+'\n',1)
            if len(canonical.encode())>MAX_DOCUMENT:
                clipped=canonical.encode()[:MAX_DOCUMENT-80].decode(errors='ignore')
                body='\n'.join(body.split('\n')[:clipped.count('\n')])+'\n[More material omitted at document limit]'
        elif len(body.encode())>MAX_DOCUMENT:
            body=body.encode()[:MAX_DOCUMENT-80].decode(errors='ignore').rsplit('\n',1)[0]
            body+='\n[More material omitted at document limit]'
        source_body=body
        if model and not raw and not is_release:
            text=enrichment.source(body)
            note=(enrichment.overview(c,rid,topic,model,text,progress) if full else
                  enrichment.cached(c,rid,topic,enrichment.fingerprint(model,text)))
            if note:
                body=f'AI overview of {project} — {title(topic)} ({model}, check against sources)\n{note}\n\n'+body
        digest=hashlib.sha256(body.encode()).hexdigest()
        if not raw:
            remaining=len(source_body)-len(header)
            included=[]
            for part in parts:
                if remaining<=0:
                    break
                included.append(part if remaining>=len(part) else source_body[-remaining:])
                remaining-=len(part)+2
            files=list(bundles(header,split_files(header,included or [source_body[len(header):]],topic,body[:-len(source_body)])))
            digest=hashlib.sha256(json.dumps([collection_name(project,topic,rid),files]).encode()).hexdigest()
            if packets is not None:
                packets[:]=files
        yield topic,body,digest


def document(c,rid,origin,path=None,topic='guides',ready=False,packets=None):
    progress={}
    for key,body,digest in documents(c,rid,origin,path,progress=progress,packets=packets,only=topic):
        if key==topic:
            if ready and key in progress and progress[key][0]<progress[key][1]:
                raise ValueError
            return body,digest
    raise ValueError


def review(c,rid,origin,token,nomad,path=None,default_model='',known=()):
    model,due,full,epoch,error=c.execute('SELECT enhance_model,enhance_due,full_notes,enhance_epoch,enhance_error FROM repos WHERE id=?',(rid,)).fetchone()
    progress={}
    queued={t:(d,n) for t,d,n in c.execute("""SELECT topic,digest,
        (SELECT count(*) FROM outbox b WHERE b.rowid<=a.rowid) FROM outbox a WHERE repo=?""",(rid,))}
    sending=c.execute("SELECT 1 FROM submissions WHERE repo=? AND state='Sending to NOMAD…'",(rid,)).fetchone()
    def button(topic,label):
        blocked=sending or not topic.startswith(('retry','resume-')) and (due is not None or topic in queued or (topic=='all' and queued))
        return f"""<form method="post" action="/regenerate">
        <input type="hidden" name="csrf" value="{escape(token)}"><input type="hidden" name="id" value="{rid}">
        <input type="hidden" name="epoch" value="{epoch}"><input type="hidden" name="topic" value="{topic}">
        <button class="secondary" {'disabled' if blocked else ''}>{label}</button></form>"""
    selected=escape(model or default_model)
    state='Standard extraction'
    if model:
        state=('AI notes ready' if due is None else
               (error or 'Waiting to retry unfinished sections')+'. Automatic retry at '+time.strftime('%H:%M:%S UTC',time.gmtime(due)) if due>time.time()+10 else
               'Preparing AI notes in the background. Regeneration unlocks when processing finishes.')
    if model and not full:
        state='Previous notes kept. Enable full processing to generate new notes for this repository.'
    if model and full and due is None:
        state='Check AI note completion by topic below.'
    controls=''
    if nomad:
        controls=f"""<section id="enhancement">
        <form method="post" action="/enhance" id="enhance-form">
        <input type="hidden" name="id" value="{rid}"><input type="hidden" name="csrf" value="{escape(token)}">
        <h2>Optional AI notes</h2>
        <p>Release lists always use local metadata. When enabled, all selected text for other topics goes in small sections to {escape(nomad)}
        and its AI provider before review. This includes future syncs.
        Regeneration clears the selected local notes. Existing NOMAD copies stay unchanged. Only reviewed documents you choose to send enter the Vault queue. Turning this off clears local AI notes.</p>
        <div class="actions"><label>Chat model for this repository
        <select id="model" name="model"><option value="{selected}">{selected or 'Choose a model'}</option></select></label>
        <button type="button" id="refresh-models" class="secondary">Refresh models</button></div>
        <p id="model-status" role="status"></p>
        <label><input type="checkbox" name="enabled" {'checked' if model and full else ''}> Enhance knowledge documents with AI · full sections</label>
        <noscript><button>Apply change</button></noscript></form>
        <p id="review-feedback" role="status"></p>
        <div id="note-controls"><p role="status">{escape(state)} · <a href="/knowledge/{rid}#enhancement">Refresh status</a></p>
        {('<div class="actions">'+button('all','Regenerate all AI notes')+
          (button('retry','Retry unfinished sections') if due is not None else '')+'</div>') if model and full else ''}
        </div><script defer src="/models.js"></script></section>"""
    snap=reconciliation.snapshot(nomad)
    cards=[]
    packets=[]
    for topic,body,digest in documents(c,rid,origin,path,progress=progress,packets=packets):
        receipts={}
        group,file_total,pending,blocked=delivery(c,rid,topic,packets,nomad,receipts)
        previous=list(blocked.values())
        remaining=len(pending)+len(blocked)
        submitted=file_total-remaining
        percent=100*submitted//file_total if file_total else 0
        action='<p>Configure VAULT_NOMAD_URL to enable sending.</p>'
        if topic in queued:
            old,position=queued[topic]
            active=old==digest and position==1 and (submitted>0 or 'Sending to NOMAD…' in previous)
            status='Indexing in progress' if active else f'Queued in Vault · #{position}'
            if old!=digest:
                status='Document changed. Review again before sending.'
            cancel='Cancel indexing' if active else 'Cancel queued submission'
            hint='<small>Stops remaining files. Files already sent can finish in NOMAD.</small>' if active else ''
            action=f'''<form action="/cancel-index" method="post">
            <input type="hidden" name="id" value="{rid}"><input type="hidden" name="csrf" value="{escape(token)}">
            <input type="hidden" name="digest" value="{old}"><input type="hidden" name="topic" value="{topic}">
            <span role="status">{status}</span> <button class="secondary">{cancel}</button>{hint}</form>'''
        elif not remaining:
            if file_total and len(receipts)==file_total and all(
                    (snap[1] or {}).get(name)=='indexed' for name in receipts.values()):
                action='<p class="ok">✓ Indexed and active in NOMAD</p>'
            else:
                action='<p>Submitted to NOMAD. Check Knowledge Base for completion.</p>'
        elif previous and not uncertain(previous[0]):
            message=previous[0].replace('Queued in NOMAD.', 'Previously submitted. Indexing status unknown.')
            action='<p>'+escape(message)+'</p>'
        elif nomad:
            action=f"""<form action="/send-index" method="post" class="topic-send">
            <input type="hidden" name="id" value="{rid}"><input type="hidden" name="csrf" value="{escape(token)}">
            <input type="hidden" name="topic" value="{topic}"><input type="hidden" name="digest" value="{digest}">
            <label><input type="checkbox" name="approve" required> Reviewed</label>
            <div><button aria-describedby="wait-{topic}" aria-label="Send {title(topic)} to NOMAD">Send to NOMAD</button>
            <small role="status" id="wait-{topic}">Queues in Vault if AI is busy.</small>
            </div></form>"""
            if previous:
                action=action.replace('> Reviewed</label>', '> Reviewed and confirmed missing in NOMAD</label>'
                    '<input type="hidden" name="retry" value="yes">')
                action='<p>'+escape(previous[0])+'</p>'+action
        mode='AI notes' if body.startswith('AI overview') else 'Standard'
        detail=''
        if topic.startswith('releases'):
            mode='Saved release inventory · AI not required'
        elif topic in progress and nomad:
            done,total,failed,stamp=progress[topic]
            last=time.strftime('%d %b %Y %H:%M UTC',time.gmtime(stamp)) if stamp else ''
            detail=f'<p>{escape(model)} · AI notes · {done} of {total} sections complete'
            if failed:
                detail+=f' · {failed} awaiting retry'
                reason=c.execute("""SELECT error FROM section_notes WHERE repo=? AND topic=?
                    AND note='' ORDER BY generated DESC LIMIT 1""",(rid,topic)).fetchone()
                if reason and reason[0]:
                    detail+=' · '+escape(reason[0])
            if last:
                detail+=' · Last generated '+last
            detail+='</p>'
            if total and done<total:
                detail+=f'<progress aria-label="{title(topic)}" value="{done}" max="{total}"></progress>'
            if done<total:
                detail+=button('resume-'+topic,'Resume AI notes')
                if due is None:
                    detail+='<p>Stopped before completion. Resume keeps completed sections.</p>'
            else:
                detail+=button(topic,'Regenerate AI notes')
            if done<total and topic not in queued:
                action='<small>Preparing notes. Review and send when complete.</small>'
        detail+=f'<p><strong>{percent}% submitted</strong> · {submitted} of {file_total} files submitted · {remaining} remaining · {escape(group)}</p>'
        if file_total and (topic in queued or submitted):
            detail+=f'<progress aria-label="Files submitted to NOMAD for {title(topic)}" value="{submitted}" max="{file_total}"></progress>'
        if submitted and nomad:
            complete=topic not in progress or progress[topic][0]==progress[topic][1]
            detail+=reconciliation.panel(receipts,snap,file_total,rid,topic,digest,token,
                complete and not remaining and topic not in queued and not sending)
        detail+='<p class="nomad-file" role="status" hidden></p>'
        preview='' if digest in known else escape('\n\n────────\n\n'.join(packets))
        cards.append(f"""<article id="{topic}" data-digest="{digest}"><div class="topic-actions"><div class="line"><h2>{title(topic)}</h2>{action}</div>{detail}</div>
            <details><summary>Review document · {mode} · {len(body.encode())/1024:.1f} KiB</summary>
            <div class="readme topic-body" tabindex="0">{preview}</div></details></article>""")
    manager=''
    if nomad:
        options=''.join(f'<option value="{key}">{value}</option>' for key,value in TOPICS.items())
        manager=f"""<section><details><summary>Manage NOMAD files for this repository</summary>
        <p>Send the updated topic first. Retire old copies after NOMAD confirms the replacements.
        Only matching Vault receipts are eligible. Your archive and local AI notes stay intact.</p>
        <form method="post" action="/manage-nomad">
        <input type="hidden" name="id" value="{rid}"><input type="hidden" name="csrf" value="{escape(token)}">
        <label>Topic <select name="scope">{options}<option value="all">Entire repository</option></select></label>
        <label>Action <select name="operation">
        <option value="retire">Deactivate superseded files</option>
        <option value="disable">Deactivate all matching files</option>
        <option value="enable">Reactivate current files</option>
        <option value="prune">Delete inactive superseded files</option>
        <option value="delete">Permanently delete all inactive files</option></select></label>
        <button class="secondary">Preview changes</button></form></details></section>"""
    if not cards:
        raise ValueError
    return page(f"""<a href="/">Repositories</a><h1>Review knowledge documents</h1>
        <p>Destination {escape(nomad or 'not configured')}. Each topic has its own collection. Approve once to queue all remaining files in that topic.
        Review each topic for sensitive text and check AI notes against sources.
        Links use this browser’s Vault address. Select Reviewed and Send to NOMAD to share with knowledge base users.
        NOMAD may download nomic-embed-text. Vault combines short passages into larger topic files. Previous uploads stay in NOMAD until you manage them.</p>
        {manager}{controls}<div id="review-topics" data-stamp="{review_stamp(c,rid,snap[0])}">{''.join(cards)}</div>""")


def upload(nomad,rid,digest,body,topic,group):
    url=urlsplit(endpoint(nomad))
    boundary=secrets.token_hex(24)
    filename=f'vault-{topic}-{rid[:10]}-{digest[:12]}.txt'
    data=(f'--{boundary}\r\nContent-Disposition: form-data; name="collection"\r\n\r\n{group}\r\n'
          f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
          f'Content-Type: text/plain; charset=utf-8\r\n\r\n{body}\r\n--{boundary}--\r\n').encode()
    cls=http.client.HTTPSConnection if url.scheme=='https' else http.client.HTTPConnection
    conn=cls(url.hostname,url.port,timeout=15)
    try:
        conn.request('POST','/api/rag/upload',data,{'Content-Type':'multipart/form-data; boundary='+boundary})
        response=conn.getresponse()
        if response.status!=202:
            raise ValueError
        result=json.loads(response.read(8192))
        if not isinstance(result,dict) or 'jobId' not in result or not result.get('fileName'):
            raise ValueError
        return reconciliation.PREFIX+str(result['fileName'])[:180]
    finally:
        conn.close()


def uncertain(state):
    return state.startswith(('Upload unconfirmed.', 'Upload interrupted.', 'Submission started.'))


def review_stamp(c,rid,stamp=0):
    """Cheap change detector for visible review pages."""
    repo=c.execute("""SELECT enhance_epoch,enhance_due,index_rev,last,job,deep_index
                      FROM repos WHERE id=?""",(rid,)).fetchone()
    notes=c.execute('SELECT count(*),max(generated) FROM section_notes WHERE repo=?',(rid,)).fetchone()
    queue=c.execute('SELECT count(*),max(rowid) FROM outbox').fetchone()
    sent=c.execute('SELECT count(*),max(rowid),sum(length(state)) FROM submissions WHERE repo=?',(rid,)).fetchone()
    return hashlib.sha256(repr((stamp,[tuple(x or ()) for x in (repo,notes,queue,sent)])).encode()).hexdigest()


def dispatch(db,root,nomad,gate):
    """One worker. Reserve before network I/O. Never replay ambiguous uploads."""
    import coordination
    with db() as c:
        row=c.execute('SELECT rowid,repo,topic,digest,origin,destination FROM outbox ORDER BY rowid LIMIT 1').fetchone()
    if not row:
        return 15
    position,rid,topic,digest,origin,destination=row
    try:
        with gate.reserve(nomad) as slot:
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                if not c.execute('DELETE FROM outbox WHERE rowid=? AND repo=? AND digest=?',(position,rid,digest)).rowcount:
                    return coordination.SUCCESS_DELAY
                try:
                    packets=[]
                    body,current=document(c,rid,origin,root/'repos'/rid,topic,ready=True,packets=packets)
                except ValueError:
                    return coordination.SUCCESS_DELAY
                if digest!=current or destination!=nomad:
                    return coordination.SUCCESS_DELAY
                group,_,pending,blocked=delivery(c,rid,topic,packets,nomad)
                if blocked or not pending:
                    return coordination.SUCCESS_DELAY
                if len(pending)>1:
                    c.execute('INSERT INTO outbox(rowid,repo,topic,digest,origin,destination) VALUES(?,?,?,?,?,?)',row)
                digest,body=next(iter(pending.items()))
                if not c.execute('INSERT OR IGNORE INTO submissions VALUES(?,?,?)',
                    (rid,digest,'Sending to NOMAD…')).rowcount:
                    return coordination.SUCCESS_DELAY
            try:
                state=upload(nomad,rid,digest,body,topic,group)
            except Exception:
                with db() as c:
                    c.execute('DELETE FROM outbox WHERE repo=? AND digest=?',(rid,current))
                    c.execute('UPDATE submissions SET state=? WHERE repo=? AND digest=?',
                              ('Upload unconfirmed. Check NOMAD before trying again.',rid,digest))
                raise
            with db() as c:
                c.execute('UPDATE submissions SET state=? WHERE repo=? AND digest=?',(state,rid,digest))
            if len(pending)>1:
                slot.more=True
                return 0
            reconciliation.invalidate(nomad)
    except coordination.Busy as busy:
        if busy.state == 'Indexing':
            return max(0.1, gate.until - time.monotonic())
        return 5
    return coordination.SUCCESS_DELAY


def active_files(c,rid,jobs):
    """Report only NOMAD jobs matching this repository's accepted filenames."""
    result={}
    for job in jobs:
        name=job.get('fileName')
        if not isinstance(name,str) or len(name)>180:
            continue
        match=re.fullmatch(r'vault-([a-z0-9-]+)-'+rid[:10]+r'-[a-f0-9]{12}\.txt(?:-[a-f0-9]+\.txt)?',name)
        if not match or not c.execute('SELECT 1 FROM submissions WHERE repo=? AND state=?',
                (rid,'Submitted to NOMAD. Check Knowledge Base for completion · '+name)).fetchone():
            continue
        message='NOMAD · File queued'
        if job.get('status')=='processing':
            message='NOMAD · Indexing in progress'
            value=job.get('progress')
            if type(value) in (int,float) and 0<=value<=100:
                message+=f' · {int(value)}% of current file'
        result[match[1]]=message
    return result
