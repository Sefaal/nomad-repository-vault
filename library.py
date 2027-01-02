"""Read committed Git objects only. Never unpack, import or execute project files."""
from html import escape
from urllib.parse import urlencode
from dashboard import page
from clone_panel import panel
import build_package
import release_files
from vault import git, refs

from build_inventory import discover, build_warnings


def warning_panel(warnings):
    if not warnings:
        return ''
    items=''.join(f'<li><code>{escape(w["path"])}</code> · {escape(w["message"])}</li>'
                  for w in warnings[:20])
    more='<p>Showing the first 20. See inventory.json for all warnings.</p>' if len(warnings)>20 else ''
    return (f'<details class="warn"><summary>Build warnings · {len(warnings)}</summary>'
            '<p>Checks cover all detected projects, including unselected ones. No build was run.</p>'
            f'<ul>{items}</ul>{more}</details>')


def tips(path):
    return {r.removeprefix('refs/current/'):oid for r,oid in refs(path,'refs/current/').items()
            if r.startswith(('refs/current/heads/', 'refs/current/tags/'))}


def primary(names):
    for name in ('heads/main','heads/master'):
        if name in names:
            return name
    return next(iter(names), None)


def preview(path, oid, readme=False):
    if int(git(path,'cat-file','-s',oid)) > 256*1024:
        return '<p>Over 256 KiB. Clone the repository to inspect this file.</p>'
    try:
        body = git(path,'cat-file','blob',oid)
        if '\0' in body:
            return '<p>Binary file</p>'
    except UnicodeDecodeError:
        return '<p>Binary or non-UTF-8 file</p>'
    if not readme:
        return f'<pre>{escape(body)}</pre>'
    lines = []
    for line in body.splitlines():
        prefix, _, title = line.partition(' ')
        lines.append(f'<h2>{escape(title)}</h2>' if prefix in ('#','##','###') else escape(line))
    return '<div class="readme">'+'\n'.join(lines)+'</div>'


def browse(path, row, params, origin, assistant=None, csrf=None):
    names = tips(path)
    name = params.get('ref',[primary(names)])[0]
    if not names:
        return page('<a href="/">Repositories</a><p>No branches or tags archived.</p>')
    if name not in names:
        raise ValueError
    base = '/repo/'+row['id']
    def link(file='', tab='files'):
        return base+'?'+escape(urlencode(dict(ref=name,file=file,tab=tab)))
    options = ''.join(f'<option {"selected" if ref==name else ""}>{escape(ref)}</option>' for ref in names)
    clone = escape(origin+'/git/'+row['id']+'.git')
    title = escape(row['url'].split('/',3)[-1])
    tab = params.get('tab',['files'])[0]
    nav = '<nav class="actions" aria-label="Repository">' + ''.join(
        f'<a class="button{"" if tab==key else " secondary"}" href="{link(tab=key)}">{label}</a>'
        for key,label in (("files","Files"),("history","Commits"),("releases","Releases"),("build","Offline builds"))) + '</nav>'
    header = f"""<a href="/">← Repositories</a><h1>{title}</h1>
    <form class="actions" action="{base}"><select name="ref" aria-label="Branch or tag">{options}</select>
    <button>Switch</button></form>{nav}
    {panel(row, assistant)}
    <details><summary>Clone from this Vault · administrator URL</summary>
    <input aria-label="Clone URL" readonly value="{clone}">
    <pre>git clone {clone}</pre>
    <p>Read only · Use your Vault credentials. Check the server address before signing in.</p></details>"""
    oid = names[name]
    header += f"""<form class="actions" method="get" action="{base}">
    <input type="hidden" name="ref" value="{escape(name)}">
    <input type="hidden" name="tab" value="find">
    <label>Find a file in this revision<input type="search" name="q" maxlength="100" required></label>
    <button>Find files</button></form>"""
    if tab == 'find':
        term = params.get('q',[''])[0][:100].casefold()
        results = []
        if term:
            for filename in git(path,'ls-tree','-rz','--name-only',oid).split('\0'):
                if term in filename.casefold():
                    results.append(f'<a class="entry" href="{link(filename)}">{escape(filename)}</a>')
                    if len(results)==100:
                        break
        return page(header+'<article><h2>File matches · up to 100</h2>'+(''.join(results) or 'No matches')+'</article>')
    if tab == 'history':
        history = git(path,'log','-50','--format=%h  %as  %an  %s',oid,'--')
        return page(header+'<article><h2>Latest 50 commits</h2><pre>'+escape(history)+'</pre></article>')
    if tab == 'releases':
        content=release_files.page_content(path,row,csrf) if csrf else ''
        return page(f'<a href="/">← Repositories</a><h1>{title}</h1>{nav}<script defer src="/progress.js"></script>'
                    f'<article data-repo="{row["id"]}"><h2>Releases</h2>{content}</article>')
    if tab == 'build':
        files = git(path,'ls-tree','-rz','--name-only',oid).split('\0')
        projects=list(discover(sorted(files)))
        found = ''.join(f'<a class="entry" href="{link(item["path"])}">{item["system"]} · {escape(item["path"])} · {item["handling"]}</a>'
                        for item in projects[:200])
        if len(projects)>200:
            found+='<p>Showing 200 entries. See inventory.json in the ZIP for the full list.</p>'
        details = build_package.panel(row,oid,name,primary(names),path,csrf,set(files)) if csrf else ''
        header = f'<a href="/">← Repositories</a><h1>{title}</h1>{nav}<script defer src="/progress.js"></script>'
        return page(header+f'<article data-repo="{row["id"]}"><h2>Offline build</h2>'+warning_panel(build_warnings(files))+details+
                    '<details id="manifests"><summary>Build files</summary>'+(found or '<p>No recognized build files.</p>')+'</details></article>', build=True)
    file = params.get('file',[''])[0]
    if file and any(part in ('','.','..') for part in file.split('/')):
        raise ValueError
    target = oid+':'+file if file else oid+'^{tree}'
    obj = git(path,'rev-parse','--verify',target).strip()
    parent = file.rpartition('/')[0]
    content = f'<a href="{link(parent)}">↑ Parent</a> · {escape(file)}' if file else 'Repository root'
    if git(path,'cat-file','-t',obj).strip() == 'blob':
        return page(header+'<article>'+content+preview(path,obj)+'</article>')
    readme = ''
    for record in git(path,'ls-tree','-z',obj).split('\0'):
        if not record:
            continue
        meta, filename = record.split('\t',1)
        mode, kind, child = meta.split()
        if kind == 'commit':
            content += f'<p>Submodule · {escape(filename)} @ {child[:10]}</p>'
            continue
        dest = link((file+'/' if file else '')+filename)
        content += f'<a class="entry" href="{dest}">{escape(filename)}{"/" if kind=="tree" else ""}</a>'
        if kind == 'blob' and filename.lower() in ('readme','readme.md','readme.txt'):
            readme = '<article>'+preview(path,child,True)+'</article>'
    return page(header+'<article>'+content+'</article>'+readme)
