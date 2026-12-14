import io
import tempfile
import unittest
from pathlib import Path

from progress import drain, render, reporter, snapshot
from vault import git, sync


class DownloadProgress(unittest.TestCase):
    def test_partial_lines_and_untrusted_messages(self):
        class Fragments(io.BytesIO):
            def read1(self, size):
                return self.read(5)
        events = []
        drain(Fragments(b'remote: Counting objects:  50% (2/4)\r'
                        b'Receiving objects:  75% (3/4), 1 MiB\r'
                        b'private message\nReceiving objects: 200% (7/2)\n'),
              lambda *event: events.append(event))
        self.assertEqual(events,[('Counting objects',2,4),('Downloading Git objects',3,4)])

    def test_isolated_and_cleared(self):
        row = dict(id='active',status='Syncing')
        report = reporter(row['id'])
        try:
            report('Downloading Git objects',3,10)
            self.assertIn('30%',render(row))
            self.assertNotIn('30%',render(dict(id='other',status='Queued')))
            report('Saving snapshot')
            self.assertNotIn('value=',render(row))
        finally:
            report(None)
        self.assertIsNone(snapshot(dict(id='active',status='Sync failed')))

    def test_real_git_transfer(self):
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp)/'src'
            src.mkdir()
            git(src,'init','-b','main')
            for i in range(130):
                (src/str(i)).write_text(str(i))
            git(src,'add','.')
            git(src,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','fixture')
            events = []
            sync(Path(temp)/'archive',str(src),fixture=True,report=lambda *event: events.append(event))
            self.assertEqual(events[0],('Connecting to repository',))
            self.assertTrue(any(len(e)==3 and e[0]=='Downloading Git objects' for e in events),events[-4:])
            self.assertEqual(events[-1],('Saving snapshot',))
