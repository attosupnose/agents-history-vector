import json
import threading
import time
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import uuid4

from scripts.agents_hub.requests import SearchRequests, SearchCancelled
from scripts.agents_hub.web import Handler


class SearchControlTest(unittest.TestCase):
    def test_cancel_before_and_during_request(self):
        requests=SearchRequests()
        requests.cancel('early')
        with self.assertRaises(SearchCancelled): requests.start('early').check()
        control=requests.start('active');requests.cancel('active')
        with self.assertRaises(SearchCancelled):control.check()
        requests.finish('active');self.assertNotIn('active',requests.active)

    def test_http_cancellation_and_unexpected_error(self):
        started=threading.Event()
        def slow(*args,control=None,**kwargs):
            started.set()
            for _ in range(500):
                control.check();time.sleep(.01)
            raise AssertionError('Search did not cancel')
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,database='unused'))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base='http://127.0.0.1:'+str(server.server_port)
        result=[];key=str(uuid4())
        def request():
            try:urlopen(base+'/api/search?q=x&request_id='+key,timeout=5)
            except HTTPError as exc:result.append((exc.code,json.load(exc)))
        try:
            with patch('scripts.agents_hub.web.search',side_effect=slow):
                client=threading.Thread(target=request);client.start()
                self.assertTrue(started.wait(2))
                with urlopen(base+'/api/search/cancel?request_id='+key,timeout=2) as response:self.assertTrue(json.load(response)['cancelled'])
                client.join(2);self.assertFalse(client.is_alive())
            self.assertEqual(result[0][0],409)
            with patch('scripts.agents_hub.web.search',side_effect=Exception('unexpected')),patch('scripts.agents_hub.web.logging.exception') as logged:
                with self.assertRaises(HTTPError) as caught:urlopen(base+'/api/search?q=x',timeout=2)
                self.assertEqual(caught.exception.code,500)
                logged.assert_called_once()
        finally:
            server.shutdown();server.server_close();thread.join()
