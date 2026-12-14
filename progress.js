// Only poll while work is active or when the next scheduled job becomes due.
(() => {
  const cards = () => Array.from(document.querySelectorAll('article[data-repo]'));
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
  async function poll() {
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
      if (finished.length) {
        const result = await fetch(location.href, {cache:'no-store'});
        if (!result.ok) throw new Error();
        const next = new DOMParser().parseFromString(await result.text(),'text/html');
        document.querySelector('#totals').replaceWith(next.querySelector('#totals'));
        for (const card of finished) {
          const fresh = next.querySelector('[data-repo="'+card.dataset.repo+'"]');
          if (!fresh) { card.remove(); continue; }
          // Keep user edits to the update schedule and sharing form.
          for (const section of card.querySelectorAll('details[open]')) {
            const form = section.querySelector('form');
            if (form) fresh.querySelector('form[action="'+form.getAttribute('action')+'"]')?.closest('details').replaceWith(section);
          }
          card.replaceWith(fresh);
        }
      }
    } catch {
      retry = true;
      for (const label of document.querySelectorAll('.transfer b')) label.textContent='Reconnecting…';
    } finally {
      polling = false;
      schedule(retry);
    }
  }
  document.addEventListener('visibilitychange', () => schedule());
  schedule();
})();
