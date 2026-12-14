"""Repository-scoped credentials for the HTTPS Git transport."""
import base64
import hashlib
import re
import secrets
import ssl
import time


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS clone_tokens(
        id TEXT PRIMARY KEY, repo TEXT NOT NULL, digest TEXT NOT NULL UNIQUE,
        expires INTEGER NOT NULL)""")


def authorized(c, header, repo):
    if not header.startswith('Basic ') or len(header) > 256:
        return False
    try:
        raw = base64.b64decode(header[6:], validate=True)
    except ValueError:
        return False
    if not re.fullmatch(rb'vault:rv_[A-Za-z0-9_-]{43}', raw):
        return False
    digest = hashlib.sha256(raw[6:]).hexdigest()
    return c.execute('SELECT 1 FROM clone_tokens WHERE repo=? AND digest=? AND expires>?',
                     (repo, digest, int(time.time()))).fetchone() is not None


def manage(c, repo, action, value):
    now = int(time.time())
    if not c.execute('SELECT 1 FROM repos WHERE id=? AND last IS NOT NULL', (repo,)).fetchone():
        raise ValueError
    result = {}
    if action == 'create':
        if value not in ('1', '7', '30', '90'):
            raise ValueError
        c.execute('DELETE FROM clone_tokens WHERE expires<=?', (now,))
        if c.execute('SELECT count(*) FROM clone_tokens WHERE repo=?', (repo,)).fetchone()[0] >= 20:
            return {'error': 'Revoke an unused token before creating another.'}
        token = 'rv_' + secrets.token_urlsafe(32)
        key = secrets.token_hex(8)
        c.execute('INSERT INTO clone_tokens VALUES(?,?,?,?)',
                  (key, repo, hashlib.sha256(token.encode()).hexdigest(), now + int(value)*86400))
        result.update(token=token, created=key)
    elif action == 'revoke':
        c.execute('DELETE FROM clone_tokens WHERE repo=? AND id=?', (repo, value))
    elif action != 'list':
        raise ValueError
    result['active'] = [dict(row) for row in c.execute(
        'SELECT id,expires FROM clone_tokens WHERE repo=? AND expires>? ORDER BY expires', (repo, now))]
    return result


def certificate(root):
    # Re-encode just the public leaf, even if the configured PEM contains a key.
    pem = (root/'tls.crt').read_text()
    leaf = re.search(r'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', pem, re.S)[0]
    der = ssl.PEM_cert_to_DER_cert(leaf)
    return ssl.DER_cert_to_PEM_cert(der), hashlib.sha256(der).hexdigest()
