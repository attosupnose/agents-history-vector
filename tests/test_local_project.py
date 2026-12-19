import json
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.agents_hub.config import ROOT
from scripts.agents_hub.web import Handler


class LocalProjectTest(unittest.TestCase):
    def test_fixed_folder_opens_only_on_local_empty_post(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,database='unused.db'))
        thread=threading.Thread(target=server.serve_forever);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        def post(payload,**headers):
            return urlopen(Request(base+'/api/project/open',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json',**headers}),timeout=5)
        try:
            with patch('scripts.agents_hub.local_project.os.startfile',create=True) as opener:
                with urlopen(base+'/api/project') as r:
                    self.assertEqual(json.load(r),dict(path=str(ROOT),uri=ROOT.as_uri()))
                opener.assert_not_called()
                for payload,headers,code in [({'path':'C:/Windows'},{},400),({},dict(Origin='https://elsewhere.test'),403),({}, {'Sec-Fetch-Site':'cross-site'},403)]:
                    with self.assertRaises(HTTPError) as error:post(payload,**headers)
                    self.assertEqual(error.exception.code,code)
                opener.assert_not_called()
                with post({}) as r:self.assertTrue(json.load(r)['opened'])
                opener.assert_called_once_with(str(ROOT))
        finally:
            server.shutdown();server.server_close();thread.join(timeout=5)
