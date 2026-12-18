"""Persist operator choices independently from the immutable container."""
import base64
import hashlib
import hmac
import ipaddress
import os
import secrets
import shutil
import subprocess
import threading
import time
from html import escape

from dashboard import page
from assistant_jobs import ModelCatalog
from storage import Budget, GB, usage

AUTH_LIMIT = threading.BoundedSemaphore(2)


def verifier(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac('sha256', password, bytes.fromhex(salt), 600000)
    return salt + ':' + key.hex()


class Settings:
    def __init__(self, db, budget, interval):
        self.db = db
        self._auth_key = secrets.token_bytes(32)
        self._verified = (0, b'')
        self.catalog = ModelCatalog()
        self.defaults = budget
        self.legacy = os.getenv('VAULT_PASSWORD','').encode()
        self.code = os.getenv('VAULT_SETUP_CODE','').encode()
        self.lock = threading.Lock()
        with db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS settings(
                id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT, maximum INTEGER,
                reserve INTEGER, hours INTEGER, warning INTEGER, model TEXT, credential TEXT)""")
            c.execute("INSERT OR IGNORE INTO settings VALUES(1,'shared',?,?,?,80,'','')",
                      (budget.maximum, budget.reserve, interval))
            self.values = dict(c.execute('SELECT * FROM settings').fetchone())
            self.values['maximum'] = min(self.values['maximum'],budget.maximum)
            self.values['reserve'] = max(self.values['reserve'],budget.reserve)

    @property
    def setup(self):
        return not self.values['credential'] and bool(self.code)

    @property
    def budget(self):
        v = self.values
        return Budget(self.defaults.root,v['maximum'],v['reserve'])

    def authorized(self, header):
        if len(header)>1024 or not header.startswith('Basic '):
            return False
        try:
            name, password = base64.b64decode(header[6:],validate=True).split(b':',1)
        except ValueError:
            return False
        if name!=b'admin' or len(password)<16:
            return False
        stored = self.values['credential']
        if not stored:
            return hmac.compare_digest(password,self.code or self.legacy)
        # Only reuse an exact successful match against the current credential.
        # Keep no password or Authorization header. Hits never extend the lifetime.
        tag = hmac.digest(self._auth_key, stored.encode()+b'\0'+password, 'sha256')
        expires, verified = self._verified
        if time.monotonic() < expires and hmac.compare_digest(tag, verified):
            return True
        with AUTH_LIMIT:
            expires, verified = self._verified
            if time.monotonic() < expires and hmac.compare_digest(tag, verified):
                return True
            if not hmac.compare_digest(stored,verifier(password,stored.split(':')[0])):
                return False
            if self.values['credential'] != stored:
                return False
            self._verified = (time.monotonic()+60, tag)
            return True

    def save(self, form, first, ai_available):
        with self.lock:
            if first != self.setup:
                raise ValueError
            v = self.values.copy()
            mode = form['mode'][0]
            if mode not in ('shared','dedicated','automatic'):
                raise ValueError
            v['mode'] = mode
            for field, low, high in [('hours',1,720),('warning',50,99),
                                      ('maximum',1,1000000),('reserve',1,1000000)]:
                n = int(form[field][0])
                if not low <= n <= high:
                    raise ValueError
                v[field] = n * GB if field in ('maximum','reserve') else n
            if mode=='automatic':
                free = shutil.disk_usage(self.defaults.root).free
                # Leave at least two thirds of the available headroom to other apps.
                available = max(0,free-v['reserve'])
                v['maximum'] = max(GB, (usage(self.defaults.root)+available//3)//GB*GB)
            if v['maximum'] > self.defaults.maximum or v['reserve'] < self.defaults.reserve:
                if mode!='automatic' or v['reserve'] < self.defaults.reserve:
                    raise ValueError
                v['maximum'] = self.defaults.maximum
            v['model'] = form.get('model',[''])[0] if form.get('ai')==['on'] else ''
            if form.get('ai')==['on'] and (not ai_available or not 1<=len(v['model'])<=100):
                raise ValueError
            if first:
                password = form['password'][0].encode()
                if not password.isascii() or not password.decode().isprintable() or not 16<=len(password)<=128 or password==self.code or password!=form['confirm'][0].encode():
                    raise ValueError
                v['credential'] = verifier(password)
            with self.db() as c:
                c.execute("""UPDATE settings SET mode=:mode, maximum=:maximum,
                    reserve=:reserve, hours=:hours, warning=:warning, model=:model,
                    credential=:credential WHERE id=1""",v)
                if v['model'] != self.values['model']:
                    c.execute("UPDATE repos SET ai_retry=0,ai_error=0")
            self.values = v


def storage_panel(settings, used):
    v = settings.values
    total, _, free = shutil.disk_usage(settings.defaults.root)
    pct = used*100/v['maximum']
    remaining = max(0,min(v['maximum']-used, free-v['reserve']))
    state = 'Writes paused · storage limit or free-space reserve reached' if not remaining else (
        'Approaching storage allowance' if pct>=v['warning'] else '')
    return f"""<section><div class="line"><h2>{v['mode'].title()} storage</h2>
    <a href="/settings">Settings</a></div>
    <p>{used/GB:.3f} GB estimated of {v['maximum']//GB} GB · {pct:.1f}%</p>
    <progress aria-label="Vault allowance used" max="100" value="{min(100,pct)}"></progress>
    <p>{free/GB:.1f} GB free on {total/GB:.1f} GB drive · {remaining/GB:.1f} GB estimated headroom</p>
    <strong class="warn">{state}</strong></section>"""


def form_page(settings, token, ai_url, error=''):
    v = settings.values
    first = settings.setup
    heading = 'Set up Repository Vault' if first else 'Vault settings'
    back = '' if first else '<a href="/">← Library</a>'
    credentials = '' if not first else """
        <section><h2>1. Secure your account</h2>
        <p>For better security, use a unique password with 16–128 printable ASCII characters (letters, numbers, spaces or symbols). Choose a password different from your setup code.</p>
        <label>New password<input type="password" name="password" autocomplete="new-password" minlength="16" maxlength="128" pattern="[ -~]{16,128}" required></label>
        <label>Repeat password<input type="password" name="confirm" autocomplete="new-password" required></label></section>"""
    options = ''.join(f'<option value="{mode}" {"selected" if mode==v["mode"] else ""}>{label}</option>'
                      for mode,label in [('shared','Shared drive'),('dedicated','Dedicated drive'),('automatic','Automatic allowance')])
    maximum = settings.defaults.maximum//GB
    reserve = settings.defaults.reserve//GB
    disk = shutil.disk_usage(settings.defaults.root)
    selected = escape(v['model'])
    choice = f'<option value="{selected}">{selected}</option>' if selected else '<option value="">Choose a model</option>'
    ai = f"""<label><input type="checkbox" name="ai" {'checked' if v['model'] else ''}> Generate categories and summaries</label>
    <p>Send up to 6,000 README characters per project to {escape(ai_url)} and its configured AI provider.
    Existing projects are included. Check the provider and network before enabling.</p>
    <div class="actions"><label>Installed chat model <select name="model" id="model">{choice}</select></label>
    <button id="refresh-models" type="button" class="secondary">Refresh models</button></div>
    <p>To enhance knowledge documents for one repository, open its Review for NOMAD page. Global README summaries are optional.</p>
    <p id="model-status" role="status">Enable JavaScript to discover installed models.</p>
    <script defer src="/models.js"></script>""" if ai_url else '<p>Disabled. Set VAULT_NOMAD_URL in the container to offer local AI.</p>'
    return page(f"""{back}<h1>{heading}</h1><strong class="warn">{escape(error)}</strong>
    <form method="post" action="{'/setup' if first else '/settings'}">
    <input type="hidden" name="csrf" value="{token}">{credentials}
    <section><h2>{'2. ' if first else ''}Storage</h2>
    <p>{disk.free/GB:.1f} GB free of {disk.total/GB:.1f} GB on the mounted filesystem.</p>
    <label>Drive use <select name="mode">{options}</select></label>
    <p>Shared and dedicated use your manual limits. Automatic calculates a budget when saved using one third of free space above the reserve.
    This does not move data or partition the drive.</p>
    <div class="actions"><label>Vault limit (GB)<input name="maximum" type="number" min="1" max="{maximum}" value="{v['maximum']//GB}" required></label>
    <label>Keep free (GB)<input name="reserve" type="number" min="{reserve}" max="1000000" value="{v['reserve']//GB}" required></label>
    <label>Warn at (%)<input name="warning" type="number" min="50" max="99" value="{v['warning']}" required></label></div>
    <p>Administrator ceiling {maximum} GB · minimum reserve {reserve} GB. Lowering limits pauses writes without deleting files.</p></section>
    <section><h2>{'3. ' if first else ''}Updates and AI</h2>
    <label>Default interval in hours<input name="hours" value="{v['hours']}" type="number" min="1" max="720" required></label>
    <p>Automatic updates start off. Enable them per repository.</p>{ai}</section>
    <button>{'Finish setup' if first else 'Save settings'}</button></form>""")


def provision_tls(root):
    address = os.environ.get('VAULT_TLS_IP')
    cert, key = root/'tls.crt', root/'tls.key'
    if not address or cert.exists() or key.exists():
        return
    ip = ipaddress.ip_address(address)
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','365',
                    '-subj','/CN=Repository Vault','-addext',f'subjectAltName=IP:{ip}',
                    '-addext','basicConstraints=critical,CA:FALSE',
                    '-out',str(cert),'-keyout',str(key)], check=True, timeout=30,
                   stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
