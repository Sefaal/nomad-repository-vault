"""Server-rendered dashboard. No browser scripts or external assets."""
import re
from pathlib import Path
from urllib.parse import urlencode
from datetime import datetime, timezone
from html import escape
from progress import readiness_html, coverage_html, render, scheduled_wait
from activity import suggestion


VERSION = Path(__file__).with_name('VERSION').read_text(encoding='ascii').strip()


def timestamp(value):
    if not value:
        return "No successful sync yet"
    return datetime.strptime(value[:16], "%Y%m%dT%H%M%SZ").strftime("%d %b %Y · %H:%M:%S UTC")


def recommendation(row, fields):
    result = suggestion(row)
    if result is None:
        return ''
    hours, days = result
    label = {12:'Every 12 hours',24:'Daily',72:'Every 3 days',168:'Weekly',0:'Manual only'}[hours]
    action = ''
    if (hours and row['hours'] != hours) or (not hours and row['automatic']):
        button = f'Use {hours} h interval' if hours else 'Turn off automatic updates'
        action = f"""<form method="post" action="/recommend">{fields}
        <button class="secondary" name="hours" value="{hours}">{button}</button></form>"""
    reminder = ' · Automatic updates stay off' if action and not row['automatic'] else ''
    return f"""<div class="line suggestion"><div><b>Suggested · {label}</b>
    <p>Archived branch activity · {days} of the last 90 days{reminder}</p></div>{action}</div>"""


def dashboard(rows, token, hours, budget, warning, query, panel, model, reader_enabled, positions=None):
    csrf = f'<input type="hidden" name="csrf" value="{token}">'
    cards = []
    total = saved = 0
    for row, size in rows:
        total += size
        saved += bool(row["last"])
        fields = csrf + f'<input type="hidden" name="id" value="{escape(row["id"])}">'
        status = "Queued" if scheduled_wait(row) else escape(row["status"])
        busy = status in ('Queued','Syncing','Checking')
        namespace = escape(row['url'].removeprefix('https://').rsplit('/',1)[0])
        title = escape(row['url'].removeprefix('https://'))
        disabled = 'disabled' if busy else ''
        actions = ''
        result = ''
        if row['last']:
            title = f'<a href="/repo/{row["id"]}">{title}</a>'
            actions = f"""<form method="post" action="/check">{fields}
              <button class="secondary" {disabled}>Check for updates</button></form>
              <form method="post" action="/export">{fields}<button class="secondary">Download recovery ZIP</button></form>"""
            actions += f'<a class="button secondary" href="/repo/{row["id"]}?tab=build">Offline builds</a>'
            actions += f'<a class="button secondary" href="/repo/{row["id"]}?tab=releases">Releases</a>'
            if re.search(r'\b[1-9]\d* pending',row['coverage'] or ''):
                actions += f'<form method="post" action="/releases">{fields}<button class="secondary" {disabled}>Resume releases</button></form>'
            if row['packages'] and row['packages'].endswith('packages cached'):
                actions += f'<form method="post" action="/packages">{fields}<button class="secondary">npm package ZIP</button></form>'
            if row['comparison']:
                color = 'warn' if row['comparison']=='Update available' else 'ok'
                result = f'<b class="{color}">{escape(row["comparison"])} · {when(row["checked"])}</b>'
        schedule = f'Every {row["hours"]} h · Next update {when(row["due"])}' if row['automatic'] else 'Automatic updates off'
        note = ''
        if row['summary'] and row['ai_hash']==row['readme_hash']:
            note = f'<p><strong>{escape(row["category"])}</strong> · AI · {escape(row["summary"])}</p>'
        if model and row['readme_hash'] and (row['ai_model']!=model or row['ai_hash']!=row['readme_hash']):
            note += '<p>AI unavailable · retry scheduled</p>' if row['ai_error'] else '<p>AI summary queued</p>'
        if row['last']:
            if 'matched' in row.keys() and row['matched'] and row['index_rev']:
                params=urlencode(dict(ref=row['index_ref'],file=row['matched']))
                note+=f'<p>Matching file · <a href="/repo/{row["id"]}?{escape(params)}">{escape(row["matched"])}</a></p>'
            enabled=row['deep_index']
            state=escape(row['index_state'] or 'Off')
            review=f'<a href="/knowledge/{row["id"]}">Review for NOMAD</a>' if enabled and row['index_rev'] else ''
            note+=f"""<details class="index-panel"><summary>NOMAD AI indexing for knowledge base · <span>{state}</span></summary>
              <p>Search up to 4,000 paths locally. Review guides, configurations, dependencies and saved releases separately.
              Changes save automatically. Local search updates on sync. Sending to NOMAD requires separate review.
              Switching off clears the local file index. Remove shared copies separately in NOMAD.</p>
              <form method="post" action="/index-files">{fields}
              <label><input type="checkbox" name="enabled" {'checked' if enabled else ''}> Index files locally</label>
              <span role="status"></span><noscript><button class="secondary">Apply change</button></noscript></form>{review}</details>"""
        if reader_enabled and row['last']:
            note += f"""<details><summary>Read-only API · {'Shared' if row['shared'] else 'Off'}</summary>
              <form method="post" action="/share">{fields}
              <label><input type="checkbox" name="shared" {'checked' if row['shared'] else ''}>
              Allow token holders to read files from all snapshots</label>
              <button>Save sharing</button></form><code>/api/v1/repos/{row['id']}</code></details>"""
        transfer=render(row,(positions or {}).get(row["id"]))
        attention=bool(re.search('fail|paused|error|interrupted',status,re.I) or
                       re.search(r'\b[1-9]\d* pending',row['coverage'] or '') or row['ai_error'])
        update=row['comparison']=='Update available'
        state='busy' if transfer or busy else 'attention' if attention else 'update' if update else 'saved'
        badge={'attention':'Needs attention','update':'Update available','busy':'In progress',
               'saved':row['comparison'] or ('Saved' if row['last'] else status)}[state]
        cards.append(f"""
        <article data-repo="{row['id']}" data-namespace="{namespace}" data-due="{row['due'] if row['automatic'] else ''}">
          <details class="repo-row" data-state="{state}" data-size="{size}" data-last="{escape(str(row['last'] or ''))}">
          <summary><span class="repo-name">{title}</span>
          <span class="repo-meta">{size/1048576:,.2f} MiB · <b class="{'warn' if attention or update else 'ok'}">{escape(badge)}</b></span>
          {transfer}</summary>
          {result}{note}<p>{status} · {size/1048576:,.2f} MiB</p>
          {readiness_html(row) if row['last'] and not busy else ''}
          <p>{escape(row["packages"] or "")}</p>
          <p>{escape(row["arduino"] or "")}</p>
           {coverage_html(row['coverage']) if row['last'] else ''}
          <p>Last successful sync · {timestamp(row['last'])}</p>
          <div class="actions">{actions}<form method="post" action="/sync">{fields}
          <button {disabled}>{"Update now" if row['last'] else "Download now"}</button></form>
          <form method="post" action="/delete" data-name="{escape(row['url'])}">{fields}
          <input type="hidden" name="confirm" value="">
          <button class="danger" {disabled}>Delete repo</button></form></div>
          {recommendation(row,fields) if not busy else ''}
          <details><summary>{schedule}</summary>
          <form class="actions" method="post" action="/schedule">{fields}
          {options(row['hours'],row['automatic'])}<button>Save schedule</button></form></details>
        </details></article>""")
    return page(f"""
    <header class="brand hero"><img src="/rv.svg" alt="" width="76" height="76"><div><small>GIT ARCHIVE / PREVIEW</small><h1>Repository Vault</h1></div></header>
    <div id="totals"><p>{saved} of {len(cards)} repositories synced · {total/1048576:,.2f} MiB archived</p>
    {panel}
    <strong class="warn">{escape(warning)}</strong></div>
    <script defer src="/progress.js"></script>
    <section><h2>Add a public repository</h2>
    <form class="actions" method="post" action="/add">{csrf}
    <label>HTTPS URL<input type="url" name="url" required placeholder="https://github.com/owner/repo.git"></label>
    {options(hours,False)}
    <input type="hidden" name="release_options" value="1">
    <label><input type="checkbox" checked name="release_auto"> Download GitHub releases on sync</label>
    <label><input type="checkbox" checked name="retain_two"> Keep two versions per release family</label>
    <button>Add repository</button></form><div id="add-feedback" role="status"></div><p>GitHub, GitLab or Codeberg · Downloads once unless you enable automatic updates. Sync also checks supported npm and Arduino dependencies online.</p></section>
    <form class="actions" method="get" action="/">
    <label>Search repositories, READMEs and indexed files<input name="q" maxlength="100" value="{escape(query)}" type="search"></label>
    <button>Search</button><a href="/">Clear</a></form>
    <div class="line"><h2>Repositories</h2><form method="post" action="/check-all">{csrf}<button class="secondary">Check all for updates</button></form><a href="/">Refresh status</a></div>
    <div class="actions" id="repo-tools" hidden>
      <label>Filter by name<input type="search" id="repo-filter" placeholder="Repository name"></label>
      <label>Status<select id="repo-state"><option value="">All</option><option value="busy">In progress</option><option value="attention">Needs attention</option><option value="update">Update available</option><option value="saved">Saved</option></select></label>
      <label>Sort by<select id="repo-sort"><option value="name">Name A–Z</option><option value="size">Largest first</option><option value="last">Latest sync</option></select></label>
      <span role="status" id="repo-count"></span>
    </div><div id="repo-list">
    {''.join(cards) or ('<article>No matches</article>' if query else '<article>Add a repository above to start your first archive.</article>')}
    </div><details><summary>What’s in a download?</summary><p>Clone to work with Git and pull updates. Offline build packages include source and available dependencies. The recovery ZIP contains a Git bundle with current and historical refs,
    a checksum manifest and offline restore instructions. LFS files, submodule repositories and release assets are excluded.
    Keep a copy on a separate disk.</p></details>""",home=True)


def page(content, *, home=False):
    if not home:
        content = '<a class="brand" href="/"><img src="/rv.svg" width="40" height="40" alt="">Repository Vault</a>'+content
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Repository Vault</title>
    <link rel="icon" type="image/png" sizes="32x32" href="/favicon.png">
    <link rel="icon" type="image/svg+xml" sizes="any" href="/rv.svg">
    <link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">
    <meta name="apple-mobile-web-app-title" content="Repository Vault">
    <style>
    .brand{display:flex;align-items:center;gap:12px;margin-bottom:18px;width:fit-content;font-weight:700;color:#eff6f8;text-decoration:none}
    .brand img{flex:none}.hero{gap:16px;margin-bottom:12px}.hero h1{line-height:1.1;margin:3px 0}
    @media(max-width:540px){.hero{gap:10px}.hero img{width:54px;height:54px}.hero h1{font-size:clamp(21px,6.6vw,30px)}.hero small{font-size:10px}}
    .clone-button{display:inline-block;padding:10px 23px;border-radius:8px;background:#84e6c3;color:#102c27;font-weight:bold}
    #assistant section{margin:12px 0}#assistant h3{border-top:1px solid #304652;padding-top:16px;color:white}
    #assistant code,#command{display:block;padding:12px;background:#101a21;white-space:pre-wrap;overflow-wrap:anywhere}
    #assistant select{margin-top:10px}#assistant [role=status]{color:#ffce9a}
    #assistant .line{gap:6px;margin:10px 0}
    .suggestion{margin-top:16px;border-top:1px solid #304652;padding-top:14px;font-size:14px}
    .transfer{margin:14px 0;padding:12px;background:#101a21;border-radius:8px;color:#84e6c3}
    progress{width:100%;accent-color:#84e6c3;height:18px}
    *{box-sizing:border-box}body{margin:0;background:#101a21;color:#eff6f8;font:16px/1.55 system-ui}
    body{display:flex;flex-direction:column;min-height:100vh;min-height:100dvh}
    main{width:100%;max-width:920px;padding:36px 5%;margin:0 auto;flex:1}
    #ai-state{margin-right:auto;font-weight:600;text-align:left}
    #ai-state[data-state=Online]{color:#84e4c5}
    #ai-state:is([data-state=Disconnected],[data-state=Unavailable]){color:#ffad79}
    #ai-state:is([data-state=Processing],[data-state=Indexing]){color:#95cfff}
    footer{display:flex;justify-content:flex-end;gap:4px 12px;flex-wrap:wrap;position:sticky;bottom:0;background:#101a21;border-top:1px solid #304652;color:#b4c8d5;
      text-align:right;font-size:13px;overflow-wrap:anywhere;max-width:100%;
      padding:8px calc(16px + env(safe-area-inset-right,0px)) calc(10px + env(safe-area-inset-bottom,0px)) calc(16px + env(safe-area-inset-left,0px))}
    @media(max-width:540px){
      footer{flex-direction:column;align-items:center;text-align:center;gap:2px}
      #ai-state{margin:0;text-align:center;max-width:100%}
    }
    html{scroll-padding-bottom:calc(6rem + env(safe-area-inset-bottom,0px))}
    h1,h2,h3,.entry span{overflow-wrap:anywhere}h1{font-size:clamp(30px,6vw,46px);letter-spacing:-.04em;margin:6px 0}
    h2{font-size:20px;margin:0}p,span,small{color:#b4c8d5}p{margin:6px 0}
    small{letter-spacing:.16em;font-weight:700}a,.ok,small{color:#84e6c3}.warn{color:#ffbe86}.missing{color:#ff979d}
    section,article{background:#182832;border:1px solid #304652;border-radius:14px;padding:20px;margin:14px 0}
    .asset[hidden]{display:none}.asset{padding:10px 0;border-bottom:1px solid #304652}.asset b{flex:1 1 260px}
    section{margin:28px 0}.line,.actions{display:flex;flex-wrap:wrap;align-items:center;gap:12px}
    .line{justify-content:space-between}.actions{margin-top:16px;align-items:end}
    b{overflow-wrap:anywhere}label{font-size:14px}label:first-of-type{flex:1 1 280px}
    button,input,.button,select{border:1px solid #506b79;border-radius:8px;padding:11px;font:inherit;min-height:44px}
    input{display:block;width:100%;margin-top:5px;background:#101a21;color:white}
    .button{display:inline-flex;align-items:center;text-decoration:none}button,.button{cursor:pointer;background:#84e6c3;color:#102c27;font:bold 14px system-ui}
    .danger{background:#b42332;color:white;border-color:#ff8994}
    .topic-send button:disabled{background:#455660;color:#e1e8ed;opacity:1;cursor:wait}
    .secondary{background:transparent;color:white}button:disabled{opacity:.55;cursor:default}
    .button:hover,button:hover:not(:disabled){border-color:white}details{margin-top:24px;color:#b4c8d5}summary{cursor:pointer}
    progress{width:100%;accent-color:#84e4c5;margin-bottom:12px}
    summary::marker{color:#ffad60}
    #repo-list article{padding:12px 16px;margin:8px 0}
    #repo-tools[hidden],#repo-list article[hidden]{display:none}
    .owner-group{margin:8px 0;border:1px solid #385361;border-radius:14px;background:#14232c}
    .owner-group>summary{padding:17px 16px;overflow-wrap:anywhere}
    .owner-group>summary::after{content:"";display:block;clear:both}
    .owner-group>summary strong{color:#edf6f8;font-size:1.08em}
    .owner-meta{float:right;font-size:.92em}
    #repo-list .owner-group article{margin:0 10px 9px}
    @media(max-width:700px){.owner-meta{float:none;display:block;margin:5px 0 0 18px}}
    .repo-row{margin:0}.repo-row summary{padding:5px 0}
    .repo-row[open]>summary{border-bottom:1px solid #304652;padding-bottom:12px;margin-bottom:14px}
    .repo-name{font-weight:700;overflow-wrap:anywhere}
    .repo-meta{float:right;font-size:.92em}
    .repo-row>summary::after{content:"";display:block;clear:both}
    @media(max-width:700px){.repo-meta{float:none;display:block;margin:5px 0 0 18px}}
    summary::-webkit-details-marker{color:#ffad60}
    pre{overflow:auto;background:#101a21;padding:15px;border-radius:8px}
    a,code,summary{overflow-wrap:anywhere} select{background:#101a21;color:white;padding:10px;max-width:100%}
    @media (forced-colors:none){
      select:not([multiple]):not([size]){
        appearance:none;padding-right:36px;
        background-image:linear-gradient(45deg,transparent 50%,#ffad60 50%),
                         linear-gradient(135deg,#ffad60 50%,transparent 50%);
        background-position:right 18px center,right 12px center;
        background-size:6px 6px;background-repeat:no-repeat}
    }
    input[type=checkbox]{display:inline;width:auto;min-height:0;accent-color:#84e6c3}
    .pick-list{max-height:300px;overflow:auto;margin:14px 0;border-block:1px solid #304652}
    .pick{display:block;padding:10px 4px;overflow-wrap:anywhere;cursor:pointer}.pick[hidden]{display:none}
    .pick:hover{background:#213742}
    .entry{display:block;padding:9px 0;border-bottom:1px solid #304652;text-decoration:none}
    .topic-body{max-height:48vh;overflow:auto;padding:10px;background:#101a21}
    .index-issues ul{overflow-wrap:anywhere;max-height:12rem;overflow:auto;padding-left:1.25rem}
    .topic-actions form[action="/retry-missing"]{display:grid;gap:8px;justify-items:start;margin-top:12px}
    .topic-actions>.line{display:grid;grid-template-columns:minmax(0,1fr) 19rem;align-items:start;margin-bottom:12px}
    .topic-actions>.line form{display:grid;gap:6px;justify-items:start}
    .topic-actions>.line small:not([hidden]){display:block;letter-spacing:normal;font-weight:400;color:#b4c8d5;max-width:none;margin-top:4px}
    .topic-actions>.line button{min-width:10rem}
    @media(max-width:720px){.topic-actions>.line{grid-template-columns:minmax(0,1fr)}}
    a.entry:hover{text-decoration:underline} .readme{white-space:pre-wrap;overflow-wrap:anywhere}
    .actions>*{min-width:0;max-width:100%}
    </style></head><body><main>
""" + content + f"</main><footer>Repository Vault v{escape(VERSION)}</footer></body></html>"

def when(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%d %b %H:%M UTC") if value else "Queued"


def options(hours, automatic):
    return f"""<label><input type="checkbox" name="automatic" {'checked' if automatic else ''}> Automatic updates</label>
    <label>Interval (hours)<input type="number" name="hours" min="1" max="720" required value="{hours}"></label>"""
