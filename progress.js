// Only poll while work is active or when the next scheduled job becomes due.
(() => {
  const cards = () => Array.from(document.querySelectorAll('article[data-repo]'));
  const tools = document.querySelector('#repo-tools');
  function updateGroup(group) {
    const rows = [...group.querySelectorAll('article:not([hidden])')];
    group.hidden = !rows.length;
    const states = rows.map(row => row.querySelector('.repo-row').dataset.state);
    const labels = [rows.length + (rows.length === 1 ? ' repository' : ' repositories')];
    for (const [state, label] of [['attention','needing attention'],['update','with updates'],['busy','in progress']]) {
      const count = states.filter(value => value === state).length;
      if (count) labels.push(count+' '+label);
    }
    const progress = rows.find(row => row.querySelector('.transfer progress[value]'));
    if (progress) labels.push(progress.querySelector('.transfer span').textContent.split(' · ')[0]);
    const meta = group.querySelector('.owner-meta');
    meta.classList.toggle('warn',states.includes('attention') || states.includes('update'));
    const text = labels.join(' · ');
    if (meta.textContent !== text) meta.textContent = text;
  }

  function ownerGroup(namespace) {
    const group = document.createElement('details');
    group.className = 'owner-group';
    group.dataset.namespace = namespace.toLowerCase();
    const [host,...path] = namespace.split('/');
    const heading = document.createElement('summary');
    const name = document.createElement('strong');
    name.textContent = path.join('/');
    const meta = document.createElement('span');
    meta.className = 'owner-meta';
    heading.append(name,' · '+host,meta);
    group.append(heading);
    return group;
  }

  function arrange() {
    if (!tools) return;
    const list = document.querySelector('#repo-list');
    const query = tools.querySelector('#repo-filter').value.trim().toLowerCase();
    const state = tools.querySelector('#repo-state').value;
    const key = tools.querySelector('#repo-sort').value;
    const existing = new Map([...list.querySelectorAll('.owner-group')].map(g => [g.dataset.namespace,g]));
    const buckets = new Map();
    let visible = 0;
    for (const card of cards()) {
      const info = card.querySelector('.repo-row').dataset;
      const name = card.querySelector('.repo-name').textContent.toLowerCase();
      card.hidden = !name.includes(query) || !!(state && info.state !== state);
      if (!card.hidden) visible++;
      const namespace = card.dataset.namespace.toLowerCase();
      if (!buckets.has(namespace)) buckets.set(namespace,[]);
      buckets.get(namespace).push({card,info,name});
    }
    const compare = (a,b) => (key === 'size' ? b.info.size-a.info.size :
      key === 'last' ? b.info.last.localeCompare(a.info.last) : 0) || a.name.localeCompare(b.name);
    const entries = [];
    for (const [namespace,rows] of buckets) {
      rows.sort(compare);
      if (rows.length === 1) {
        entries.push(rows[0]);
        continue;
      }
      const group = existing.get(namespace) || ownerGroup(rows[0].card.dataset.namespace);
      existing.delete(namespace);
      if (!group.isConnected && rows.some(r => r.card.querySelector('.repo-row').open)) group.open = true;
      rows.forEach(({card},i) => {
        if (group.children[i+1] !== card) group.insertBefore(card,group.children[i+1] || null);
      });
      const filter = query || state ? JSON.stringify([query,state]) : '';
      if (filter && group.dataset.filter !== filter) {
        if (!group.dataset.filter) group.dataset.wasOpen = String(group.open);
        group.open = true;
      } else if (!filter && group.dataset.filter) {
        group.open = group.dataset.wasOpen === 'true';
      }
      group.dataset.filter = filter;
      updateGroup(group);
      const shown = rows.filter(r => !r.card.hidden);
      entries.push({card:group,name:namespace,info:{
        size:shown.reduce((sum,r) => sum+Number(r.info.size),0),
        last:shown.map(r => r.info.last).sort().pop() || ''
      }});
    }
    for (const obsolete of existing.values()) obsolete.remove();
    entries.sort(compare).forEach(({card},i) => {
      if (list.children[i] !== card) list.insertBefore(card,list.children[i] || null);
    });
    tools.querySelector('#repo-count').textContent = visible+' of '+cards().length;
  }
  if (tools) {
    tools.hidden = false;
    tools.addEventListener('input', arrange);
    arrange();
  }
  let timer, polling = false;
  function schedule(retry = false) {
    clearTimeout(timer);
    if (document.hidden) return;
    const times = cards().filter(c => c.dataset.due).map(c => Number(c.dataset.due)*1000);
    const active = document.querySelector('.transfer');
    if (!active && !times.length && !retry) return;
    const delay = retry ? 8000 : active ? 2000 : Math.max(3000, Math.min(...times)-Date.now()+1000);
    timer = setTimeout(poll, Math.min(delay, 2147483647));
  }
  async function poll(force = null) {
    if (polling || document.hidden) return;
    polling = true;
    let retry = false;
    try {
      const response = await fetch('/progress', {cache:'no-store'});
      if (!response.ok) throw new Error();
      const work = await response.json();
      const finished = [];
      for (const card of cards()) {
        const current = card.querySelector('.transfer');
        const item = work[card.dataset.repo];
        if (force === card.dataset.repo || force === '*') {
          finished.push(card);
          continue;
        }
        if (item) {
          if (!current) {
            finished.push(card); // Newly started automatic job needs its busy controls.
            continue;
          }
          const bar = current.querySelector('progress');
          const label = current.querySelector('b');
          if (label.textContent !== item.label) label.textContent = item.label;
          bar.setAttribute('aria-label',item.label);
          let details = '';
          if (item.total) {
            bar.max = item.total;
            bar.value = item.done;
            details = Math.floor(100*item.done/item.total)+'% · '+item.done.toLocaleString()+' of '+item.total.toLocaleString();
          } else bar.removeAttribute('value');
          current.querySelector('span').textContent = details;
        } else if (current || (card.dataset.due && Number(card.dataset.due)*1000 <= Date.now())) {
          finished.push(card);
        }
      }
      if (tools && !finished.length) {
        for (const group of document.querySelectorAll('.owner-group')) updateGroup(group);
      }
      if (finished.length) {
        const result = await fetch(location.href, {cache:'no-store'});
        if (!result.ok) throw new Error();
        const next = new DOMParser().parseFromString(await result.text(),'text/html');
        document.querySelector('#totals')?.replaceWith(next.querySelector('#totals'));
        for (const card of finished) {
          const fresh = next.querySelector('[data-repo="'+card.dataset.repo+'"]');
          if (!fresh) { card.remove(); continue; }
          // Keep user edits to the update schedule and sharing form.
          for (const section of card.querySelectorAll('details[open]')) {
            if (section.classList.contains('repo-row')) {
              fresh.querySelector('.repo-row').open = true;
              continue;
            }
            if (section.id) {
              const updated = fresh.querySelector('#'+CSS.escape(section.id));
              if (updated) updated.open = true;
            }
            if (section.classList.contains('index-panel') && !section.querySelector('input:disabled')) {
              const updated = fresh.querySelector('.index-panel');
              if (updated) updated.open = true;
              continue;
            }
            if (section.id === 'releases') continue;
            if (section.id === 'build-choices') {
              const replacement = fresh.querySelector('#build-choices');
              if (replacement && ['catalog','revision'].every(name =>
                replacement.querySelector('[name="'+name+'"]').value === section.querySelector('[name="'+name+'"]').value)) {
                section.querySelector('button:not([type])').disabled = replacement.querySelector('button:not([type])').disabled;
                replacement.replaceWith(section);
              }
              continue;
            }
            const form = section.querySelector('form');
            if (force === card.dataset.repo && form && form.matches('[action="/schedule"],[action="/share"]')) {
              const refreshed = fresh.querySelector('form[action="'+form.getAttribute('action')+'"]');
              if (refreshed) refreshed.closest('details').open = true;
              continue;
            }
            if (form) fresh.querySelector('form[action="'+form.getAttribute('action')+'"]')?.closest('details').replaceWith(section);
          }
          const search = card.querySelector('#asset-search');
          if (search && fresh.querySelector('#asset-search')) fresh.querySelector('#asset-search').value = search.value;
          card.replaceWith(fresh);
          filterAssets();
        }
        arrange();
      }
    } catch {
      retry = true;
      for (const label of document.querySelectorAll('.transfer b')) label.textContent='Reconnecting…';
    } finally {
      polling = false;
      schedule(retry);
    }
  }
  function filterAssets() {
    const search = document.querySelector('#asset-search');
    if (!search) return;
    const terms = search.value.toLowerCase().trim().split(/\s+/);
    let count = 0;
    for (const row of document.querySelectorAll('#releases .asset')) {
      const label = row.querySelector('b').textContent.toLowerCase();
      row.hidden = !terms.every(term => label.includes(term));
      if (!row.hidden) count++;
    }
    document.querySelector('#asset-count').textContent = count+' matching files';
  }
  document.addEventListener('input', event => {
    if (event.target.id === 'asset-search') filterAssets();
  });
  // Send each URL immediately. The server owns the queue even after navigation.
  const adding = new Set();
  const feedbackKeys = new WeakMap();
  const repoKey = url => url.toLowerCase().replace(/\/$/, '').replace(/\.git$/, '');
  async function addRepository(form) {
    const input = form.elements.url;
    const url = input.value.trim().replace(/\/$/, '');
    const key = repoKey(url);
    if (adding.has(key)) {
      input.value = '';
      input.focus();
      return;
    }
    const payload = new URLSearchParams(new FormData(form));
    const log = document.querySelector('#add-feedback');
    const message = document.createElement('p');
    for (const old of log.children) {
      if (feedbackKeys.get(old) === key) { old.remove(); break; }
    }
    feedbackKeys.set(message, key);
    log.prepend(message);
    adding.add(key);
    let timeout = 15000;
    const name = new URL(url).pathname.slice(1);
    message.textContent = name + ' · Adding…';
    input.value = '';
    input.focus();
    try {
      if ([...document.querySelectorAll('#repo-list form[data-name]')].some(row => repoKey(row.dataset.name) === key)) {
        message.textContent = name + ' · Already in Vault';
        timeout = 8000;
        return;
      }
      const response = await fetch(form.action, {method:'POST', body:payload});
      const html = await response.text();
      const next = new DOMParser().parseFromString(html,'text/html');
      if (response.status === 409) {
        message.textContent = name + ' · Already in Vault';
        timeout = 8000;
        return;
      }
      if (!response.ok) {
        message.textContent = name + ' · ' + (next.querySelector('#totals > strong.warn')?.textContent ||
          (response.status === 507 ? html : 'Unable to add. Check the address and retry.'));
        if (!input.value && response.status === 400) input.value = url;
        return;
      }
      if (!next.querySelector('#repo-list')) throw Error();
      timeout = 8000;
      message.textContent = name + ' · Added to Vault';
      if (new URL(location.href).searchParams.get('q')) {
        message.textContent += ' · Clear search to see all repositories';
        return;
      }
      const list = document.querySelector('#repo-list');
      for (const row of next.querySelectorAll('article[data-repo]')) {
        if (!list.querySelector('[data-repo="'+CSS.escape(row.dataset.repo)+'"]')) {
          list.querySelector('article:not([data-repo])')?.remove();
          list.append(row);
        }
      }
      if (adding.size === 1) {
        document.querySelector('#totals').replaceWith(next.querySelector('#totals'));
      }
      arrange();
      schedule();
    } catch {
      message.textContent = name + ' · Could not confirm. Refresh before retrying.';
    } finally {
      adding.delete(key);
      setTimeout(() => message.remove(), timeout);
      message.dataset.done = 'true';
      for (const old of [...log.querySelectorAll('[data-done]')].slice(5)) old.remove();
    }
  }
  document.addEventListener('submit', async event => {
    const form = event.target;
    if (form.matches('form[action="/add"]') && tools) {
      event.preventDefault();
      addRepository(form);
      return;
    }
    if (form.matches('form[action="/delete"]')) {
      const approved = window.confirm("Are you sure you want to delete " + form.dataset.name +
        " from Repository Vault?\\n\\nThis permanently removes the local archive, cached dependencies, release files, schedule and clone tokens. The original repository and your other copies are unaffected. If Vault is busy, deletion will be queued.");
      if (!approved) { event.preventDefault(); return; }
      form.elements.namedItem('confirm').value = approved ? form.elements.namedItem('id').value : '';
    }
    if (document.querySelector('#totals') &&
        ['/check','/sync','/schedule','/share','/recommend','/check-all','/delete'].includes(form.getAttribute('action'))) {
      event.preventDefault();
      if (form.dataset.saving) return;
      form.dataset.saving = 'yes';
      const payload = new URLSearchParams(new FormData(form));
      const id = payload.get('id') || '*';
      const button = event.submitter || form.querySelector('button');
      const message = form.querySelector('[role=status]') || document.createElement('small');
      message.setAttribute('role','status');
      form.append(message);
      message.textContent = 'Saving…';
      button.disabled = true;
      try {
        const response = await fetch(form.action,{method:'POST',body:payload,redirect:'manual'});
        if (response.type !== 'opaqueredirect' && !response.ok) {
          message.textContent = response.status === 409 ? await response.text() : 'Unable to save. Check status before retrying.';
          return;
        }
        message.textContent = 'Saved';
        while (polling) await new Promise(resolve => setTimeout(resolve,100));
        await poll(id);
      } catch {
        message.textContent = 'Unable to confirm. Check status before retrying.';
      } finally {
        delete form.dataset.saving;
        button.disabled = false;
      }
      return;
    }
    if (!form.matches('form[action="/dependencies"],form[action="/releases"]')) return;
    const card = form.closest('article');
    const status = card.querySelector('#checks');
    if (!status) return;
    event.preventDefault();
    if (card.querySelector('.transfer')) return;
    const buttons = form.querySelectorAll('button');
    buttons.forEach(button => button.disabled = true);
    // Hide guidance derived from the previous scan until the refreshed card arrives.
    const guide = card.querySelector('#offline-assistant');
    if (guide) guide.hidden = true;
    status.innerHTML = '<div class="transfer" role="status"><div class="line"><b>Submitting…</b><span></span></div><progress aria-label="Submitting"></progress></div>';
    try {
      const result = await fetch(form.action, {method:'POST', body:new URLSearchParams(new FormData(form))});
      if (!result.ok) throw new Error();
      status.querySelector('b').textContent = 'Queued';
      schedule();
    } catch {
      status.textContent = 'Could not confirm the check. Refresh to see whether it started.';
      buttons.forEach(button => button.disabled = false);
    }
  });
  document.addEventListener('visibilitychange', () => schedule());
  schedule();
})();

// Local reports are user-provided evidence, never a server-side readiness flag.
document.addEventListener('change', async event => {
  const input = event.target;
  if (input.id !== 'build-report') return;
  const output = document.querySelector('#report-result');
  const file = input.files[0];
  output.replaceChildren();
  if (!file) return;
  try {
    if (file.size > 8 * 1024 * 1024) throw Error();
    const report = JSON.parse(await file.text());
    if (file !== input.files[0]) return;
    const projects = typeof report.revision === 'string';
    const entries = Object.entries(projects ? report.projects : report);
    if (!entries.length || entries.length > 25000) throw Error();
    const rows = [];
    let passed = 0;
    for (const [name, item] of entries) {
      if ((projects ? report.revision : item.revision) !== input.dataset.revision) {
        output.textContent = 'Revision missing or different. Choose a report for this commit.';
        return;
      }
      const valid = projects ? ['Passed','Failed','Pending'] :
        ['Offline build passed','Built without firmware files','Failed','Pending'];
      if (!valid.includes(item.status) || (projects && typeof item.check !== 'string')) throw Error();
      const ok = item.status === valid[0];
      if (ok && (!/^sha256:[a-f0-9]{64}$/.test(item.image) || !item.platform)) throw Error();
      if (ok && !projects && (!item.sha256 || !Object.values(item.sha256).length ||
          !Object.values(item.sha256).every(hash => /^[a-f0-9]{64}$/.test(hash)))) throw Error();
      if (ok) passed++;
      rows.push({ok, text:[name, projects ? item.check : 'PlatformIO', item.platform, item.status].filter(Boolean).join(' · ')});
    }
    output.textContent = 'Local report · '+passed+' of '+rows.length+' checks passed';
    for (const row of rows.sort((a,b)=>Number(a.ok)-Number(b.ok)).slice(0,2048)) {
      const line = document.createElement('p');
      line.className = row.ok ? 'ok' : 'warn';
      line.textContent = row.text;
      output.append(line);
    }
    if (rows.length > 2048) output.append('Showing the first 2,048 results.');
  } catch {
    if (file === input.files[0]) output.textContent = 'Choose a valid Vault report.json of 8 MiB or less.';
  }
});

function updateBuildChoices(action) {
  const panel = document.querySelector('#build-choices');
  if (!panel) return;
  const query = panel.querySelector('#filter-builds').value.toLowerCase().trim().split(/\s+/);
  const rows = panel.querySelectorAll('.pick');
  let selected = 0, visible = 0;
  for (const row of rows) {
    const label = row.textContent.toLowerCase();
    row.hidden = !query.every(word => label.includes(word));
    const box = row.querySelector('input');
    if (!row.hidden) visible++;
    if (action === 'pick-visible' && !row.hidden) box.checked = true;
    if (action === 'pick-none') box.checked = false;
    if (box.checked) selected++;
  }
  panel.querySelector('#pick-count').textContent = selected+' of '+rows.length+' selected · '+visible+' visible';
}
document.addEventListener('input', event => {
  if (event.target.closest('#build-choices')) updateBuildChoices();
});
document.addEventListener('click', event => {
  if (['pick-visible','pick-none'].includes(event.target.id)) updateBuildChoices(event.target.id);
});

document.addEventListener('change', async event => {
  const box = event.target;
  if (!box.matches('form[action="/index-files"] input[name="enabled"]')) return;
  const form = box.form;
  const panel = form.closest('details');
  const status = form.querySelector('[role="status"]');
  const enabled = box.checked;
  const body = new URLSearchParams(new FormData(form));
  box.disabled = true;
  status.textContent = 'Saving…';
  try {
    const response = await fetch(form.action, {
      method: 'POST', body, headers: {Accept: 'application/json'}, redirect: 'error'
    });
    if (!response.ok || (await response.json()).enabled !== enabled) throw new Error();
    panel.querySelector('summary span').textContent = enabled ? 'Queued' : 'Off';
    panel.querySelector('a')?.remove();
    status.textContent = enabled ? 'Saved. Refresh after indexing to review for NOMAD.' : 'Saved.';
  } catch {
    box.checked = !enabled;
    status.textContent = 'Save unconfirmed. Refresh to check the setting.';
  } finally {
    box.disabled = false;
  }
});
