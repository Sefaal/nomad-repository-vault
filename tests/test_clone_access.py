import base64
import sqlite3
import unittest
from unittest.mock import patch

import clone_access as access


class Credentials(unittest.TestCase):
    def setUp(self):
        c = self.c = sqlite3.connect(':memory:')
        self.addCleanup(c.close)
        c.row_factory = sqlite3.Row
        c.execute('CREATE TABLE repos(id TEXT, last TEXT)')
        c.executemany('INSERT INTO repos VALUES(?,?)', [('a','saved'),('b','saved'),('c',None)])
        access.migrate(c)
        access.migrate(c)

    def test_scope_expiration_and_revocation(self):
        with patch('clone_access.time.time',return_value=1000):
            result = access.manage(self.c,'a','create','1')
            token = result['token']
            header = 'Basic ' + base64.b64encode(('vault:'+token).encode()).decode()
            self.assertNotIn(token, str(access.manage(self.c,'a','list','')))
            self.assertNotIn(token, ''.join(self.c.iterdump()))
            self.assertFalse(access.authorized(self.c,header,'b'))
            self.assertFalse(access.authorized(self.c,'Basic !!!','a'))
            access.manage(self.c,'b','revoke',result['created'])
            self.assertTrue(access.authorized(self.c,header,'a'))
        with patch('clone_access.time.time',return_value=87400):
            self.assertFalse(access.authorized(self.c,header,'a'))
        with patch('clone_access.time.time',return_value=1001):
            access.manage(self.c,'a','revoke',result['created'])
            self.assertFalse(access.authorized(self.c,header,'a'))

    def test_limits(self):
        for repo, days in [('a','0'), ('b','999'), ('c','1'), ('missing','7')]:
            with self.assertRaises(ValueError):
                access.manage(self.c,repo,'create',days)
        for _ in range(20):
            access.manage(self.c,'a','create','7')
        self.assertIn('error',access.manage(self.c,'a','create','7'))
