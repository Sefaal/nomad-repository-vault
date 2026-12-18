"""Revision-bound choices. Only discovered identifiers can enter an export."""
import hashlib
import json
import re
from html import escape
from prepare_projects import RECIPES
import offline
from vault import git


def choices(names, plan):
    options=[]
    if 'platformio.ini' in names:
        for name in (plan or {}).get('targets',[]):
            if re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}',name):
                options.append(('PlatformIO',name))
    if 'go.mod' in names:
        options.append(('Go','go.mod'))
    for path in sorted(names):
        base=path.rsplit('/',1)[-1]
        if base in RECIPES and all(re.fullmatch('[a-zA-Z0-9_.+-]+',part) and part not in ('.','..')
                                   for part in path.split('/')):
            options.append(({'Cargo.lock':'Rust','requirements.txt':'Python','package-lock.json':'npm'}[base],path))
    return list(dict.fromkeys(options))


def signature(options):
    return hashlib.sha256(json.dumps(options).encode()).hexdigest()


def save(path,oid,data):
    names=set(git(path,'ls-tree','-rz','--name-only',oid).split('\0'))
    options=choices(names,offline.load(path,oid))
    if data.get('catalog')!=[signature(options)] or data.get('revision')!=[oid]:
        raise ValueError
    ids=data.get('pick',[])
    if len(ids)!=len(set(ids)) or any(not i.isascii() or not i.isdecimal() or
                                      len(i)>6 or str(int(i))!=i or int(i)>=len(options) for i in ids):
        raise ValueError
    return json.dumps(dict(revision=oid,targets=[options[int(i)] for i in ids]))


def panel(row,oid,names,plan,fields,busy):
    options=choices(names,plan)
    previous=json.loads(row['build_selection'] or '{}')
    saved={tuple(item) for item in previous.get('targets',[])}
    if not options and not saved:
        return ""
    selected=saved.intersection(options)
    changed=saved and (previous.get('revision')!=oid or saved!=selected)
    message=''
    if changed:
        message=f'<p class="warn">Build choices changed or the source was updated. Review and save again. {len(saved-selected)} previous choices are unavailable.</p>'
    elif selected:
        message='<p class="ok">Saved for this revision. The build package includes your selection.</p>'
    rows=''.join(f'<label class="pick"><input type="checkbox" name="pick" value="{i}" {"checked" if pair in selected else ""}> <b>{escape(pair[0])}</b> · {escape(pair[1])}</label>' for i,pair in enumerate(options))
    return f"""<details id="build-choices" {'open' if saved else ''}>
    <summary>Choose offline builds · {len(options)} detected</summary>
    <p>Optional. Save the targets to prepare on a separate computer. This does not start a build.
    The ZIP still includes shared source and cached dependencies. Allow several GB per environment.</p>
    {message}
    <form action="/build-choices" method="post">{fields}
    <input type="hidden" name="revision" value="{oid}">
    <input type="hidden" name="catalog" value="{signature(options)}">
    <label>Search targets or projects<input type="search" id="filter-builds" placeholder="Filter by name or path"></label>
    <div class="actions"><button type="button" class="secondary" id="pick-visible">Select visible</button>
    <button type="button" class="secondary" id="pick-none">Clear all</button>
    <span id="pick-count" role="status">{len(selected)} of {len(options)} selected</span></div>
    <div class="pick-list">{rows}</div>
    <button {'disabled' if busy else ''}>Save build choices</button></form></details>"""
