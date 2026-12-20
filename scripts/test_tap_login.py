"""Run with python scripts/test_tap_login.py. Only local HTTP, no real credentials."""
from pathlib import Path
import json
import os
import sys
import threading
from http.client import HTTPConnection
from unittest import TestCase, main
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'analytics'))
import server
import tap_auth


class LoginTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.origin = 'https://preview.example.invalid'
        with patch.dict(os.environ, TAP_MINI_APP_ID='demo', TAP_MINI_APP_SECRET='test-only',
                        TAP_H5_ORIGINS=cls.origin):
            cls.srv = server.AnalyticsServer(('127.0.0.1', 0), None, admin_user='', admin_password='',
                                             static_root=ROOT, serve_static=False)
        cls.worker = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.worker.join()

    def setUp(self):
        self.srv.tap.access = ''
        self.provider = patch.object(tap_auth, "gateway").start()
        self.addCleanup(patch.stopall)
        self.provider.return_value = dict(errcode=0, openid='private-user', session_key='private-key')

    def call(self, method='POST', endpoint='login', payload=None, origin=None, token=None):
        h = {'Origin': origin or self.origin, 'Content-Type': 'application/json'}
        if token:
            h['Authorization'] = 'Bearer ' + token
        c = HTTPConnection(*self.srv.server_address, timeout=3)
        try:
            c.request(method, '/qiuzhao-30/analytics/tap/' + endpoint, json.dumps(payload or {}), h)
            response = c.getresponse()
            raw = response.read()
            self.assertNotIn(b'private-', raw)
            self.assertNotIn(b'test-only', raw)
            if h['Origin'] == self.origin:
                self.assertEqual(response.getheader('Access-Control-Allow-Origin'), self.origin)
            else:
                self.assertIsNone(response.getheader('Access-Control-Allow-Origin'))
            return response.status, json.loads(raw or b'{}')
        finally:
            c.close()

    def login(self):
        status, session = self.call(payload={'code': 'temporary'})
        self.assertEqual(status, 200)
        self.assertEqual(set(session), {'slot','token','expiresIn'})
        self.assertEqual(len(session['slot']), 64)
        self.assertEqual(self.provider.call_args.args[1]['js_code'], 'temporary')
        return session

    def test_validation_and_cors(self):
        self.assertEqual(self.call('OPTIONS')[0], 204)
        self.assertEqual(self.call(origin='https://not-allowed.invalid')[0], 403)
        self.assertEqual(self.call()[0], 400)
        self.assertEqual(self.call(endpoint='check', token='unknown')[0], 401)
        with patch.object(self.srv.tap, 'secret', ''):
            self.assertEqual(self.call(payload={'code':'any'})[0], 503)
        self.provider.assert_not_called()

    def test_exchange_errors(self):
        for response, expected in [({'errcode':1040029},401), ({'errcode':-1},502), ({'errcode':0},502)]:
            self.provider.return_value = response
            self.assertEqual(self.call(payload={'code':'temporary'})[0],expected)

    def test_slots_and_expiry(self):
        first, second = self.login(), self.login()
        self.assertEqual(first['slot'], second['slot'])
        self.assertNotEqual(first['token'], second['token'])
        self.assertEqual(self.call(endpoint='check', token=first['token'])[0],401)
        self.provider.return_value['openid'] = 'private-other'
        self.assertNotEqual(second['slot'], self.login()['slot'])
        with patch.object(tap_auth.time, 'monotonic', return_value=1e15):
            self.assertEqual(self.call(endpoint='check',token=second['token'])[0],401)

    def test_check_and_revoke(self):
        token = self.login()['token']
        self.provider.side_effect = [
            dict(errcode=0, access_token='private-access', expires_in=7200),
            dict(errcode=0), dict(errcode=1087009)]
        self.assertEqual(self.call(endpoint='check', token=token),(200,{'valid':True}))
        self.assertEqual(self.call(endpoint='check', token=token)[0],401)
        self.assertEqual(self.call(endpoint='check', token=token)[0],401)
        self.assertEqual(self.provider.call_count,4)


if __name__ == '__main__':
    main()
