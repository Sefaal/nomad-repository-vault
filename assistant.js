'use strict';
const byId = id => document.getElementById(id);
const panel = byId('assistant');
const { id, csrf, name, hash, cert } = panel.dataset;
const platform = byId('platform');
const secret = byId('secret');
const feedback = byId('feedback');
const endpoint = '/git/' + id + '.git';
const url = 'https://vault@' + location.host + endpoint;
let current = '';
let loaded = false;

function command() {
  const windows = platform.selectedIndex === 2;
  const mac = platform.selectedIndex === 0;
  byId('shell').textContent = windows ? 'PowerShell' : 'Terminal';
  const args = 'git clone -c credential.helper= -c http.sslVerify=true ' +
    (windows ? '-c http.sslBackend=openssl ' : '') +
    '-c http.sslCAInfo="$saved" ' + url + ' ' + name;
  const fingerprint = mac ? 'shasum -a 256' : 'sha256sum';
  const text = windows ?
    `$saved = "$HOME/.repository-vault/${cert}"
if (!(Test-Path $saved)) {
  New-Item -ItemType Directory -Force "$HOME/.repository-vault" | Out-Null
  Copy-Item "$HOME/Downloads/${cert}" $saved -ErrorAction Stop
}
if ((Get-FileHash $saved -Algorithm SHA256).Hash -eq "${hash}") {
  ${args}
} else { Write-Error "Certificate mismatch. Verify the download." }` :
    `(
saved="$HOME/.repository-vault/${cert}"
mkdir -p "$HOME/.repository-vault" || exit 1
if [ ! -f "$saved" ]; then
  cp "$HOME/Downloads/${cert}" "$saved" || exit 1
fi
if [ "$(${fingerprint} < "$saved" | cut -d ' ' -f1)" = "${hash}" ]; then
  ${args}
else
  echo "Certificate mismatch. Verify the download."
fi
)`;
  byId('command').textContent = text;
  byId('copy-status').textContent = '';
}

async function copy(text, status) {
  try {
    await navigator.clipboard.writeText(text);
    status.textContent = 'Copied.';
  } catch {
    status.textContent = 'Clipboard unavailable. Select and copy manually.';
  }
}

function clearToken() {
  secret.value = '';
  secret.type = 'password';
  current = '';
  byId('issued').hidden = true;
  byId('reveal').textContent = 'Show';
  feedback.textContent = '';
}

async function manage(action, value = '') {
  const issue = byId('issue');
  if (issue.disabled) return;
  if (action === 'create' && current && !confirm('Replace the displayed token? Save it first. It will remain active until revoked or expired.')) return;
  issue.disabled = true;
  try {
    const response = await fetch('/clone-tokens', {
      method: 'POST', body: new URLSearchParams({ csrf, id, action, value })
    });
    if (!response.ok) throw Error();
    const data = await response.json();
    if (data.error) {
      feedback.textContent = data.error;
      return;
    }
    loaded = true;
    if (action === 'revoke' && value === current) clearToken();
    if (data.token) {
      clearToken();
      current = data.created;
      secret.value = data.token;
      byId('issued').hidden = false;
      feedback.textContent = 'Created token ' + current.slice(0, 8) + '. Save it before leaving this page.';
    }
    const list = byId('tokens');
    list.replaceChildren();
    if (!data.active.length) list.textContent = 'No active tokens.';
    for (const item of data.active) {
      const row = document.createElement('div');
      row.className = 'line';
      row.textContent = item.id.slice(0, 8) + ' · Expires ' + new Date(item.expires * 1000).toLocaleString();
      const revoke = document.createElement('button');
      revoke.className = 'secondary';
      revoke.textContent = 'Revoke';
      revoke.onclick = () => {
        if (confirm('Revoke this token for future Git requests?')) manage('revoke', item.id);
      };
      row.append(revoke);
      list.append(row);
    }
  } catch {
    feedback.textContent = 'Could not manage tokens. Refresh and check your administrator login.';
  } finally {
    issue.disabled = false;
  }
}

byId('test').onclick = async () => {
  const key = current;
  feedback.textContent = 'Checking Git access…';
  try {
    const response = await fetch(endpoint + '/info/refs?service=git-upload-pack', {
      credentials: 'omit', redirect: 'error', cache: 'no-store',
      headers: { Authorization: 'Basic ' + btoa('vault:' + secret.value) }
    });
    const ok = response.ok && response.headers.get('Content-Type') === 'application/x-git-upload-pack-advertisement'
      && (await response.text()).startsWith('001e# service=git-upload-pack');
    if (key === current) feedback.textContent = ok ? 'Connected. Git accepted this read-only token.' :
      response.status === 401 ? 'Token rejected. Check expiry or create a new token.' :
      'Git unavailable. Check the archive and retry.';
  } catch {
    if (key === current) feedback.textContent = 'Connection failed. Check the server address and certificate.';
  }
};

platform.selectedIndex = /Win/i.test(navigator.platform) ? 2 : /Mac/i.test(navigator.platform) ? 0 : 1;
platform.onchange = command;
byId('issue').onclick = () => manage('create', byId('days').value);
byId('copy-command').onclick = () => copy(byId('command').textContent, byId('copy-status'));
byId('copy-token').onclick = () => copy(secret.value, feedback);
byId('reveal').onclick = event => {
  secret.type = secret.type === 'password' ? 'text' : 'password';
  event.target.textContent = secret.type === 'password' ? 'Show' : 'Hide';
};
panel.ontoggle = () => { if (panel.open && !loaded) manage('list'); };
window.addEventListener('pagehide', clearToken);
command();
