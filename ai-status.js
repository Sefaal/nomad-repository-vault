(() => {
  const badge = document.querySelector('#ai-state');
  if (!badge) return;
  const topics = document.querySelector('#review-topics');
  const enhance = document.querySelector('#enhance-form');
  const feedback = document.querySelector('#review-feedback');
  const endpoint = location.pathname;
  let pollTimer, controller, saving = false;

  let idleChecks = 0;
  function displayAvailability(state, reason, waiting = 0) {
    const label = 'AI · ' + state + (waiting ? ' · ' + waiting + ' in Vault queue' : '');
    if (badge.textContent !== label) badge.textContent = label;
    badge.dataset.state = state;
    badge.title = reason || 'NOMAD AI is available';
  }

  function stopPolling() {
    clearTimeout(pollTimer);
    controller?.abort();
    controller = null;
  }

  function patchReview(html, syncSettings) {
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const fresh = doc.querySelector('#review-topics');
    if (!fresh || !doc.querySelector('#note-controls')) throw new Error();
    const anchor = [...topics.children].find(el => el.getBoundingClientRect().bottom > 0);
    const top = anchor?.getBoundingClientRect().top;
    const toggle = enhance.elements.enabled;
    const picker = enhance.elements.model;
    const next = doc.querySelector('#enhance-form').elements;
    if (syncSettings || toggle.defaultChecked !== next.enabled.checked) {
      toggle.checked = toggle.defaultChecked = next.enabled.checked;
      if (next.enabled.checked) picker.value = next.model.value;
    }
    document.querySelector('#note-controls').replaceWith(doc.querySelector('#note-controls'));
    const ids = new Set();
    for (const card of [...fresh.children]) {
      ids.add(card.id);
      const old = document.getElementById(card.id);
      if (!old) {
        topics.append(card);
        continue;
      }
      const changed = old.dataset.digest !== card.dataset.digest;
      const checked = old.querySelector('[name=approve]')?.checked;
      const actions = old.querySelector('.topic-actions');
      const updated = card.querySelector('.topic-actions');
      if (changed || actions.innerHTML !== updated.innerHTML) {
        const previousSelection = actions.querySelector('[name=selection]')?.value;
        const nextSelection = updated.querySelector('[name=selection]')?.value;
        const issues = updated.querySelector('.index-issues');
        if (issues && actions.querySelector('.index-issues[open]')) issues.open = true;
        actions.replaceWith(updated);
        const approval = updated.querySelector('[name=approve]');
        if (approval) approval.checked = !changed && previousSelection === nextSelection && !!checked;
      }
      if (changed) {
        old.dataset.digest = card.dataset.digest;
        const details = old.querySelector(':scope > details');
        details.replaceChildren(...card.querySelector(':scope > details').childNodes);
        if (checked) feedback.textContent = 'Document changed. Please review the new text.';
      }
    }
    for (const old of [...topics.children]) if (!ids.has(old.id)) old.remove();
    topics.dataset.stamp = fresh.dataset.stamp;
    if (anchor?.isConnected && top < innerHeight) window.scrollBy(0, anchor.getBoundingClientRect().top - top);
  }

  async function refresh(signal) {
    const known = [...topics.children].map(el => el.dataset.digest).slice(0,60).join(',');
    const response = await fetch(endpoint, {signal, headers:{'X-Known-Documents':known}, cache:'no-store'});
    if (!response.ok) throw new Error();
    const html = await response.text();
    if (!signal.aborted) patchReview(html, false);
  }

  async function poll() {
    stopPolling();
    if (document.hidden || saving) return;
    const request = controller = new AbortController();
    const timeout = setTimeout(() => request.abort(), 15000);
    try {
      const headers = topics ? {'X-Review':enhance.elements.id.value} : {};
      const response = await fetch('/ai-status', {headers, signal:request.signal, cache:'no-store'});
      if (!response.ok) throw new Error();
      const state = await response.json();
      if (controller !== request) return;
      const unchanged = !topics || state.stamp === topics.dataset.stamp;
      idleChecks = state.state === 'Online' && !state.waiting && unchanged ? idleChecks + 1 : 0;
      displayAvailability(state.state, state.message, state.waiting);
      if (topics && state.stamp !== topics.dataset.stamp) await refresh(request.signal);
      if (topics && controller === request) {
        for (const card of topics.children) {
          const line = card.querySelector('.nomad-file');
          if (!line) continue;
          const message = state.indexing?.[card.id] || '';
          line.hidden = !message;
          if (line.textContent !== message) line.textContent = message;
        }
      }
    } catch {
      idleChecks = 0;
      if (controller === request) displayAvailability('Unavailable', 'Unable to check status. Retrying…');
    } finally {
      clearTimeout(timeout);
      if (controller === request) pollTimer = setTimeout(poll, idleChecks >= 3 ? (topics ? 15000 : 30000) : (topics ? 5000 : 10000));
    }
  }

  if (topics && enhance) {
    document.querySelector('#enhancement').addEventListener('click', event => {
      if (!event.target.closest('a[href$="#enhancement"]')) return;
      event.preventDefault();
      topics.dataset.stamp = '';
      poll();
    });
    document.addEventListener('submit', async event => {
      const form = event.target;
      if (!topics.contains(form) && !form.closest('#enhancement')) return;
      event.preventDefault();
      if (saving) return;
      const body = new URLSearchParams(new FormData(form));
      const path = form.getAttribute('action');
      if (path === '/regenerate' && body.get('topic') !== 'retry' && !body.get('topic').startsWith('resume-') &&
          !confirm('Clear the selected local AI notes and generate them again?')) return;
      saving = true;
      stopPolling();
      feedback.textContent = 'Saving…';
      const controls = [...document.querySelectorAll('#enhancement :enabled, #review-topics :enabled')];
      controls.forEach(el => el.disabled = true);
      const request = new AbortController();
      const timeout = setTimeout(() => request.abort(), 30000);
      try {
        const result = await fetch(form.action, {method:'POST',body,signal:request.signal,cache:'no-store'});
        const html = await result.text();
        if (!result.ok) {
          feedback.textContent = result.status === 409 ? html : 'Could not save. Check the current status.';
          if (form === enhance) enhance.elements.enabled.checked = enhance.elements.enabled.defaultChecked;
          topics.dataset.stamp = '';
        } else {
          feedback.textContent = (path === '/send-index' || path === '/retry-missing') ? 'Approved for delivery.' :
            path === '/cancel-index' ? 'Remaining files cancelled. Files already sent can finish in NOMAD.' : 'Saved.';
          patchReview(html, true);
        }
      } catch {
        feedback.textContent = 'Could not confirm the change. Check status before retrying.';
        topics.dataset.stamp = '';
      } finally {
        clearTimeout(timeout);
        controls.forEach(el => el.disabled = false);
        saving = false;
        poll();
      }
    });
  }
  window.addEventListener('pagehide', stopPolling);
  window.addEventListener('pageshow', poll);
  document.addEventListener('visibilitychange', poll);
})();

// Stream the existing confirmation response. Never replay a mutation on failure.
(() => {
  const form = document.querySelector('#batch-confirm');
  if (!form || !window.TextDecoder || !window.Response || !('body' in Response.prototype)) return;
  const panel = document.querySelector('#batch-progress');
  const bar = panel.querySelector('progress');
  const status = panel.querySelector('[role=status]');
  const hint = panel.querySelector('.muted');
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (form.hidden) return;
    const body = new URLSearchParams(new FormData(form));
    form.hidden = true;
    panel.hidden = false;
    status.textContent = 'Verifying the selection with NOMAD…';
    hint.textContent = 'Keep this page open until the batch finishes.';
    let complete = false;
    try {
      const response = await fetch(form.action, {method:'POST', body, headers:{Accept:'application/x-ndjson'}});
      if (!response.ok || !response.headers.get('Content-Type')?.startsWith('application/x-ndjson')) throw Error();
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (!complete) {
        const result = await reader.read();
        if (result.done) throw Error();
        buffer += decoder.decode(result.value, {stream:true});
        const lines = buffer.split('\n');
        buffer = lines.pop();
        for (const line of lines) {
          const [done,total,message] = JSON.parse(line);
          bar.hidden = !total;
          if (total) {
            bar.max = total;
            bar.value = done;
            status.textContent = Math.floor(done * 100 / total) + '% · ' + done + ' of ' + total +
              ' files confirmed · ' + (total - done) + ' remaining';
          } else status.textContent = '';
          if (message) {
            hint.textContent = message;
            complete = true;
          }
        }
      }
    } catch {
      hint.textContent = 'Connection interrupted. The batch may still be running. Check NOMAD before previewing again.';
    }
  });
})();
