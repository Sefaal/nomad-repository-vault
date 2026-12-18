import unittest
from unittest.mock import patch

import coordination


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        self.gate = coordination.Gate()
        self.origin = 'http://192.168.0.3:8080'

    def test_status_labels(self):
        for reason, label in [('', 'Online'), (coordination.INDEXING, 'Indexing'),
                              (coordination.REMOTE_DOWN, 'Disconnected'),
                              (coordination.LOCAL_DOWN, 'Unavailable')]:
            with patch('coordination.check', return_value=reason):
                self.assertEqual(coordination.Gate().status(self.origin)['state'], label)
        with patch('coordination.check', return_value=''):
            with self.gate.reserve(self.origin):
                self.assertEqual(self.gate.status(self.origin)['state'], 'Processing')
            self.assertEqual(self.gate.status(self.origin)['state'], 'Cooldown')

    def test_local(self):
        local = {'configured': False, 'connected': False}
        with patch('coordination.read_status', side_effect=[[], local, [], local, [1]]), \
                patch('assistant_jobs.call', side_effect=[[{'name':'example'}], []]) as call:
            self.assertTrue(self.gate.status(self.origin)['ready'])
            with self.assertRaisesRegex(coordination.Busy, 'local AI'):
                with self.gate.reserve(self.origin):
                    self.fail()
            self.assertIn('indexing', coordination.check(self.origin))
            self.assertEqual(call.call_count, 2)

    def test_remote_and_indexing(self):
        remote = {'configured': True, 'connected': True}
        with patch('coordination.read_status', side_effect=[[], remote, [{}], [],
                   dict(remote, connected=False)]):
            self.assertTrue(self.gate.status(self.origin)['ready'])
            with self.assertRaisesRegex(coordination.Busy, 'indexing'):
                with self.gate.reserve(self.origin):
                    self.fail()
            self.assertIn('disconnected', coordination.check(self.origin))

    def test_backoff_and_recovery(self):
        with patch('coordination.time.monotonic') as clock, patch('coordination.check',side_effect=[TimeoutError, '', '', '']):
            clock.return_value = 1
            self.assertFalse(self.gate.status(self.origin)['ready'])
            clock.return_value = 32
            with self.gate.reserve(self.origin):
                self.assertIn('Waiting', self.gate.status(self.origin)['message'])
                with self.assertRaises(coordination.Busy):
                    with self.gate.reserve(self.origin):
                        self.fail()
            self.assertFalse(self.gate.status(self.origin)['ready'])
            clock.return_value = 48
            with self.assertRaises(TimeoutError):
                with self.gate.reserve(self.origin):
                    raise TimeoutError
            clock.return_value = 130
            self.assertFalse(self.gate.status(self.origin)['ready'])
            clock.return_value = 139
            self.assertTrue(self.gate.status(self.origin)['ready'])

    def test_adaptive_pacing(self):
        with patch('coordination.time.monotonic',return_value=100) as clock, patch('coordination.check',return_value=''):
            for delay in (90,180,300,300):
                with self.assertRaises(TimeoutError):
                    with self.gate.reserve(self.origin):
                        raise TimeoutError
                clock.return_value+=delay-1
                self.assertEqual(self.gate.status(self.origin)['state'],'Paused')
                clock.return_value+=1
            with self.gate.reserve(self.origin):
                pass
            clock.return_value+=1
            self.assertFalse(self.gate.status(self.origin)['ready'])
            clock.return_value+=1
            with self.assertRaises(TimeoutError):
                with self.gate.reserve(self.origin):
                    raise TimeoutError
            self.assertEqual(self.gate.until-clock.return_value,90)

    def test_upload_rechecks_back_off_and_reset(self):
        import knowledge
        from unittest.mock import MagicMock
        db=MagicMock()
        db.return_value.__enter__.return_value.execute.return_value.fetchone.return_value=(
            1,'repo','targets','digest','origin',self.origin)
        with patch('coordination.time.monotonic',return_value=0) as clock, \
                patch('coordination.read_status',return_value=[{}]) as read:
            for delay in (2,3,5,10,10):
                self.assertEqual(knowledge.dispatch(db,None,self.origin,self.gate),delay)
                self.assertEqual(self.gate.status(self.origin)['state'],'Indexing')
                clock.return_value+=delay
            self.assertEqual(read.call_count,5)
            self.assertTrue(all(c.args[1]=='/api/rag/active-jobs' for c in read.call_args_list))
            read.side_effect=[[],dict(configured=True,connected=True),[{}]]
            self.assertTrue(self.gate.status(self.origin)['ready'])
            self.assertEqual(knowledge.dispatch(db,None,self.origin,self.gate),2)
