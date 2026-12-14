"""Admin controls rendered only on HTTPS repository pages."""
import re
from html import escape


def panel(row, assistant):
    if not assistant:
        return ''
    csrf, fingerprint, checksum = assistant
    name = row['url'].split('/')[-1].removesuffix('.git')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', name):
        name = 'vault-copy'
    display = fingerprint
    return f"""
    <details id="assistant" data-id="{escape(row['id'])}" data-csrf="{csrf}"
      data-name="{name}" data-hash="{checksum}" data-cert="vault-{fingerprint[:12]}.pem">
      <summary class="clone-button">Clone</summary>
      <section>
        <div class="line"><h2>Clone Assistant</h2><small>HTTPS · READ ONLY</small></div>
        <p>Get all branches and tags for this repository. Git checks out the default branch.</p>
        <label>Computer <select id="platform"><option>macOS</option><option>Linux</option>
        <option>Windows PowerShell</option></select></label>
        <h3>1 · Verify this Vault once</h3>
        <p>Compare this SHA-256 fingerprint with the one from your administrator or the
        Vault startup log in Supply Depot → Manage → Logs. Use a trusted connection to check it.
        Stop if they differ.</p>
        <code>{display}</code>
        <p><a href="/vault.crt" download>Download public certificate</a> to Downloads.
        Returning to this Vault on the same computer? Skip this download if the verified certificate is already saved. Keep the original filename. The command checks the file and saves a copy for future pulls.</p>
        <h3>2 · Get read-only access</h3>
        <p>Use a saved token for this repository or create one. Anyone with the token can read
        its archived branches and tags until it expires or you revoke it.</p>
        <div class="actions"><label>Expires in <select id="days"><option value="1">1 day</option>
        <option value="7">7 days</option><option selected value="30">30 days</option>
        <option value="90">90 days</option></select></label>
        <button id="issue">Create token</button></div>
        <div id="issued" hidden>
        <p>Save this token in a password manager before copying the command. It’s shown only once.</p>
        <input id="secret" type="password" readonly autocomplete="off" aria-label="New token">
        <div class="actions"><button id="copy-token">Copy token</button>
        <button class="secondary" id="reveal">Show</button>
        <button class="secondary" id="test">Test connection</button></div></div>
        <p role="status" id="feedback"></p>
        <details><summary>Manage active tokens</summary><div id="tokens"></div>
        <p>Revocation blocks future requests. Existing local copies remain.</p></details>
        <h3>3 · Clone to your computer</h3>
        <p>Run in <b id="shell"></b> from the parent folder you want. Paste your saved token at
        the password prompt. The token stays out of the command. Use the same token for git pull.</p>
        <pre id="command" tabindex="0"></pre>
        <button id="copy-command">Copy clone command</button>
        <p role="status" id="copy-status"></p>
        <details><summary>Need help?</summary>
        <p>Install Git first. On Windows use Git for Windows. If the certificate check fails,
        verify the fingerprint and download the file again. If sign-in fails, check the token’s
        expiry and repository. If the destination already exists, choose another parent folder.</p>
        <p>The connection test checks browser access to Git with your new token.
        It cannot check your computer’s Git or certificate settings.</p></details>
      </section>
    </details><script defer src="/assistant.js"></script>"""
