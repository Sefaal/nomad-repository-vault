import io
import struct
import unittest
import xml.etree.ElementTree as ET
import test_dashboard
from dashboard import page


class Branding(unittest.TestCase):
    def setUp(self):
        test_dashboard.DashboardTests.setUp(self)

    def get(self,path):
        h=self.app.Handler.__new__(self.app.Handler)
        h.path=path
        h.headers={}
        h.wfile=io.BytesIO()
        h.request_version='HTTP/1.1'
        h.log_request=lambda *args:None
        h.do_GET()
        return h.wfile.getvalue().split(b'\r\n\r\n',1)

    def test_icons_before_login(self):
        for path,size in [('/favicon.ico',32),('/favicon.png',32),('/apple-touch-icon.png',180)]:
            headers,data=self.get(path)
            self.assertIn(b'Content-Type: image/png',headers)
            self.assertEqual(struct.unpack('>II',data[16:24]),(size,size))
        self.assertEqual(ET.fromstring(self.get('/rv.svg')[1]).get('viewBox'),'0 0 128 128')
        self.assertIn(b'401',self.get('/private.svg')[0])
        self.assertIn(b'401',self.get('/')[0])
        self.assertIn('href="/apple-touch-icon.png"',page('test'))
