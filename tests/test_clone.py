import gzip
import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from clone import MAX_REQUEST, read_request


class CloneRequests(unittest.TestCase):
    def decode(self, data, encoding, status=None):
        request = SimpleNamespace(
            headers={'Content-Type': 'application/x-git-upload-pack-request',
                     'Content-Length': str(len(data)), 'Content-Encoding': encoding},
            rfile=io.BytesIO(data), reply=Mock(return_value=None))
        result = read_request(request)
        if status:
            self.assertIsNone(result)
            self.assertEqual(request.reply.call_args.args[1], status)
        else:
            request.reply.assert_not_called()
        return result

    def test_git_encodings(self):
        body = b'0032want ' + b'a' * 40 + b'\n00000009done\n'
        self.assertEqual(self.decode(body, 'identity'), body)
        for encoding in ('gzip', 'X-Gzip'):
            self.assertEqual(self.decode(gzip.compress(body), encoding), body)

    def test_bad_requests(self):
        valid = gzip.compress(b'0000')
        for body in (b'bad', valid[:-1], valid + valid):
            self.decode(body, 'gzip', 400)
        self.decode(valid, 'br', 415)
        self.decode(gzip.compress(b'x' * (MAX_REQUEST + 1)), 'gzip', 413)
