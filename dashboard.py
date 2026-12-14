"""Server-rendered dashboard. No browser scripts or external assets."""
from datetime import datetime, timezone
from html import escape
from progress import render
from activity import suggestion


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


def dashboard(rows, token, hours, budget, warning, query, panel, model, reader_enabled):
    csrf = f'<input type="hidden" name="csrf" value="{token}">'
    cards = []
    total = saved = 0
    for row, size in rows:
        total += size
        saved += bool(row["last"])
        fields = csrf + f'<input type="hidden" name="id" value="{escape(row["id"])}">'
        status = escape(row["status"])
        busy = status in ('Queued','Syncing','Checking')
        title = escape(row['url'].removeprefix('https://'))
        disabled = 'disabled' if busy else ''
        actions = ''
        result = ''
        if row['last']:
            title = f'<a href="/repo/{row["id"]}">{title}</a>'
            actions = f"""<form method="post" action="/check">{fields}
              <button class="secondary" {disabled}>Check for updates</button></form>
              <form method="post" action="/export">{fields}<button class="secondary">Download ZIP</button></form>"""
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
        if reader_enabled and row['last']:
            note += f"""<details><summary>Read-only API · {'Shared' if row['shared'] else 'Off'}</summary>
              <form method="post" action="/share">{fields}
              <label><input type="checkbox" name="shared" {'checked' if row['shared'] else ''}>
              Allow token holders to read files from all snapshots</label>
              <button>Save sharing</button></form><code>/api/v1/repos/{row['id']}</code></details>"""
        cards.append(f"""
        <article data-repo="{row['id']}" data-due="{row['due'] if row['automatic'] else ''}">
          <div class="line"><h2>{title}</h2>{result}</div>
          {render(row)}{note}<p>{status} · {size/1048576:,.2f} MiB</p>
          <p>{escape(row["packages"] or "")}</p>
          <p>Last successful sync · {timestamp(row['last'])}</p>
          <div class="actions">{actions}<form method="post" action="/sync">{fields}
          <button {disabled}>{"Update now" if row['last'] else "Download now"}</button></form></div>
          {recommendation(row,fields) if not busy else ''}
          <details><summary>{schedule}</summary>
          <form class="actions" method="post" action="/schedule">{fields}
          {options(row['hours'],row['automatic'])}<button>Save schedule</button></form></details>
        </article>""")
    return page(f"""
    <small>GIT ARCHIVE / PREVIEW</small><h1>Repository Vault</h1>
    <div id="totals"><p>{saved} of {len(cards)} repositories synced · {total/1048576:,.2f} MiB archived</p>
    {panel}
    <strong class="warn">{escape(warning)}</strong></div>
    <script defer src="/progress.js"></script>
    <section><h2>Add a public repository</h2>
    <form class="actions" method="post" action="/add">{csrf}
    <label>HTTPS URL<input type="url" name="url" required placeholder="https://github.com/owner/repo.git"></label>
    {options(hours,False)}
    <button>Add repository</button></form><p>GitHub, GitLab or Codeberg · Downloads once unless you enable automatic updates. Includes eligible npm dependencies from registry.npmjs.org.</p></section>
    <form class="actions" method="get" action="/">
    <label>Search repositories and READMEs<input name="q" maxlength="100" value="{escape(query)}" type="search"></label>
    <button>Search</button><a href="/">Clear</a></form>
    <div class="line"><h2>Repositories</h2><form method="post" action="/check-all">{csrf}<button class="secondary">Check all for updates</button></form><a href="/">Refresh status</a></div>
    {''.join(cards) or ('<article>No matches</article>' if query else '<article>Add a repository above to start your first archive.</article>')}
    <details><summary>What’s in a download?</summary><p>Each ZIP contains a Git bundle with current and historical refs,
    a checksum manifest and offline restore instructions. LFS files, submodule repositories and release assets are excluded.
    Keep a copy on a separate disk.</p></details>""")


def page(content):
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Repository Vault</title><style>
    .clone-button{display:inline-block;padding:10px 23px;border-radius:8px;background:#84e6c3;color:#102c27;font-weight:bold}
    #assistant section{margin:12px 0}#assistant h3{border-top:1px solid #304652;padding-top:16px;color:white}
    #assistant code,#command{display:block;padding:12px;background:#101a21;white-space:pre-wrap;overflow-wrap:anywhere}
    #assistant select{margin-top:10px}#assistant [role=status]{color:#ffce9a}
    #assistant .line{gap:6px;margin:10px 0}
    .suggestion{margin-top:16px;border-top:1px solid #304652;padding-top:14px;font-size:14px}
    .transfer{margin:14px 0;padding:12px;background:#101a21;border-radius:8px;color:#84e6c3}
    progress{width:100%;accent-color:#84e6c3;height:18px}
    *{box-sizing:border-box}body{margin:0;background:#101a21;color:#eff6f8;font:16px/1.55 system-ui}
    main{max-width:920px;padding:36px 5%;margin:auto}h1{font-size:clamp(30px,6vw,46px);letter-spacing:-.04em;margin:6px 0}
    h2{font-size:20px;margin:0}p,span,small{color:#b4c8d5}p{margin:6px 0}
    small{letter-spacing:.16em;font-weight:700}a,.ok,small{color:#84e6c3}.warn{color:#ffbe86}
    section,article{background:#182832;border:1px solid #304652;border-radius:14px;padding:20px;margin:14px 0}
    section{margin:28px 0}.line,.actions{display:flex;flex-wrap:wrap;align-items:center;gap:12px}
    .line{justify-content:space-between}.actions{margin-top:16px;align-items:end}
    b{overflow-wrap:anywhere}label{font-size:14px}label:first-of-type{flex:1 1 280px}
    button,input{border:1px solid #506b79;border-radius:8px;padding:11px;font:inherit;min-height:44px}
    input{display:block;width:100%;margin-top:5px;background:#101a21;color:white}
    button{cursor:pointer;background:#84e6c3;color:#102c27;font:bold 14px system-ui}
    .secondary{background:transparent;color:white}button:disabled{opacity:.55;cursor:default}
    button:hover:not(:disabled){border-color:white}details{margin-top:24px;color:#b4c8d5}summary{cursor:pointer}
    pre{overflow:auto;background:#101a21;padding:15px;border-radius:8px}
    a,code,summary{overflow-wrap:anywhere} select{background:#101a21;color:white;padding:10px;max-width:100%}
    input[type=checkbox]{display:inline;width:auto;min-height:0;accent-color:#84e6c3}
    .entry{display:block;padding:9px 0;border-bottom:1px solid #304652;text-decoration:none}
    .entry:hover{text-decoration:underline} .readme{white-space:pre-wrap;overflow-wrap:anywhere}
    .actions>*{min-width:0;max-width:100%}
    </style></head><body><main>
""" + content + "</main></body></html>"

def when(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%d %b %H:%M UTC") if value else "Queued"


def options(hours, automatic):
    return f"""<label><input type="checkbox" name="automatic" {'checked' if automatic else ''}> Automatic updates</label>
    <label>Interval (hours)<input type="number" name="hours" min="1" max="720" required value="{hours}"></label>"""
