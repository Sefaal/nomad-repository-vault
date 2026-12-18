// Update only the select, leaving the rest of the setup form untouched.
const model = document.querySelector('#model');
const message = document.querySelector('#model-status');
const refresh = document.querySelector('#refresh-models');
let timer;
async function discover(force = false) {
  clearTimeout(timer);
  refresh.disabled = true;
  message.textContent = 'Checking installed models…';
  let delay = 60000;
  try {
    const response = await fetch(force ? '/models?refresh=1' : '/models', {cache:'no-store'});
    if (!response.ok) throw new Error();
    const {names, offline, interval} = await response.json();
    const chosen = model.value;
    const options = names.map(name => new Option(name, name));
    if (chosen && !names.includes(chosen)) {
      options.unshift(new Option(chosen + (offline ? ' (unverified)' : ' (unavailable)'), chosen));
    }
    model.replaceChildren(new Option('Choose a model', ''), ...options);
    model.value = chosen || (names.includes('llama3.1:8b') ? 'llama3.1:8b' : names[0] || '');
    message.textContent = offline ? 'N.O.M.A.D. unavailable. Keeping previous choices and retrying in a minute.'
      : !names.length ? 'No compatible chat models found.'
      : chosen && !names.includes(chosen) ? 'Selected model unavailable. Choose another or wait for it to return.'
      : 'Installed models checked. Refreshes every 15 minutes.';
    delay = interval * 1000;
  } catch {
    message.textContent = 'Could not refresh models. Retrying in a minute.';
  } finally {
    refresh.disabled = false;
    timer = setTimeout(discover, delay);
  }
}
refresh.addEventListener('click', () => discover(true));
discover();

const enhance = document.querySelector('#enhance-form');
if (enhance) {
  const toggle = enhance.elements.namedItem('enabled');
  enhance.addEventListener('change', event => {
    if (event.target === model && !toggle.checked) return;
    if (toggle.checked && !model.value) {
      toggle.checked = false;
      message.textContent = 'Choose an installed model first.';
      return;
    }
    enhance.requestSubmit();
  });
}
