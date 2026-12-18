"""Single-process admission control for Vault model calls and reviewed uploads."""
import http.client
import json
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit


SUCCESS_DELAY = 2
INDEX_RECHECK = (2, 3, 5, 10)

class Busy(Exception):
    def __init__(self, message, state='Checking'):
        super().__init__(message)
        self.state = state


def read_status(origin, path, limit=65536):
    from assistant_jobs import endpoint
    url = urlsplit(endpoint(origin))
    client = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
    conn = client(url.hostname, url.port, timeout=4)
    try:
        conn.request('GET', path)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError
        data = response.read(limit+1)
        if len(data) > limit:
            raise ValueError
        return json.loads(data)
    finally:
        conn.close()


REMOTE_DOWN = 'NOMAD’s remote AI is disconnected.'
LOCAL_DOWN = 'No local AI models available in NOMAD.'
INDEXING = 'NOMAD is indexing documents.'


def check(origin, gate=None):
    jobs = read_status(origin, '/api/rag/active-jobs')
    if not isinstance(jobs, list):
        raise ValueError
    if gate is not None:
        gate.jobs = tuple(job for job in jobs if isinstance(job, dict))
    if jobs:
        return INDEXING
    remote = read_status(origin, '/api/ollama/remote-status')
    if remote.get('configured') is True:
        if remote.get('connected') is not True:
            return REMOTE_DOWN
    elif remote.get('configured') is not False:
        raise ValueError
    if not remote['configured']:
        from assistant_jobs import call
        models = call(origin, 'installed-models')
        if not isinstance(models, list) or not any(isinstance(m, dict) and m.get('name') for m in models):
            return LOCAL_DOWN
    return ''


class Gate:
    def __init__(self):
        self.lock = threading.Lock()
        self.until = self.checked = 0
        self.failure_delay = 90
        self.index_attempt = 0
        self.jobs = ()
        self.reason = ''
        self.processing = False
        self.state = 'Checking'

    def pause(self, seconds, reason, state):
        self.state = state
        self.until = time.monotonic() + seconds
        self.checked = 0
        self.reason = reason

    @contextmanager
    def reserve(self, origin, operation=True):
        if not self.lock.acquire(False):
            if self.processing:
                raise Busy('Waiting for the AI model to be free before starting the job.', 'Processing')
            raise Busy('Checking AI availability…')
        try:
            if time.monotonic() < self.until:
                raise Busy(self.reason, self.state)
            if operation or time.monotonic() >= self.checked:
                try:
                    self.jobs = ()
                    reason = check(origin, self)
                except Exception:
                    self.pause(30, 'Unable to check NOMAD. Retrying automatically.', 'Unavailable')
                    raise Busy(self.reason, self.state) from None
                delay = 10
                if reason == INDEXING:
                    delay = INDEX_RECHECK[self.index_attempt]
                    self.index_attempt = min(self.index_attempt + 1, len(INDEX_RECHECK) - 1)
                else:
                    self.index_attempt = 0
                if reason:
                    state = {INDEXING: 'Indexing', REMOTE_DOWN: 'Disconnected'}.get(reason, 'Unavailable')
                    self.pause(delay, reason, state)
                    raise Busy(reason, state)
                self.checked = time.monotonic() + 14
            self.processing = operation
            try:
                self.more = False
                yield self
            except Exception:
                self.pause(self.failure_delay, 'AI request failed. Waiting before trying again.', 'Paused')
                self.failure_delay = min(300, self.failure_delay * 2)
                raise
            else:
                if operation:
                    self.failure_delay = 90
                    if not self.more:
                        self.pause(SUCCESS_DELAY, 'Short break between topics.', 'Cooldown')
        finally:
            self.processing = False
            self.lock.release()

    def status(self, origin):
        try:
            with self.reserve(origin, operation=False):
                return {'state': 'Online', 'ready': True, 'message': ''}
        except Busy as exc:
            return {'state': exc.state, 'ready': False, 'message': str(exc)}
