import json
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from codex_parser import Monitor
from main import make_server


class ServerTests(unittest.TestCase):
    def test_dashboard_api_and_local_restrictions(self):
        with tempfile.TemporaryDirectory() as td:
            monitor=Monitor([td]);monitor.refresh()
            server=make_server(monitor,0)
            worker=threading.Thread(target=server.serve_forever);worker.start()
            base=f'http://127.0.0.1:{server.server_port}'
            try:
                for route in ('/','/app.js','/style.css'):
                    with urllib.request.urlopen(base+route) as response:
                        self.assertEqual(response.status,200)
                        self.assertIn("default-src 'self'",response.headers['Content-Security-Policy'])
                with urllib.request.urlopen(base+'/api/overview') as response:
                    data=json.load(response)
                self.assertEqual(data['conversation_count'],0)
                for route in ('/../main.py','/api/conversations/missing'):
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(base+route)
                    self.assertEqual(error.exception.code,404)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(urllib.request.Request(base,headers={'Host':'example.com'}))
                self.assertEqual(error.exception.code,403)
            finally:
                server.shutdown();server.server_close();worker.join()
