"""Offline update checks, including the local-only HTTP boundary."""

import http.client
import json
import threading
import unittest
from unittest.mock import patch

import bench
import updates


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.https = self.enterContext(patch('updates.http.client.HTTPSConnection'))
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200

    def release(self, **fields):
        self.response.read.return_value = json.dumps(fields).encode()
        return updates.check_update()

    def test_explicit_check_uses_only_a_public_github_request(self):
        installed = updates.version_info()
        self.https.assert_not_called()
        result = self.release(tag_name='v99.0.0', html_url='https://untrusted.invalid/')
        self.assertEqual(result['status'], 'available')
        self.assertEqual(result['latest'], 'v99.0.0')
        self.assertEqual(result['url'], f'https://github.com/{updates.REPOSITORY}/releases')
        self.assertEqual(result['url'], installed['url'])
        self.https.assert_called_once_with('api.github.com', timeout=5)
        self.conn.request.assert_called_once()
        request = self.conn.request.call_args
        self.assertEqual(request.args, ('GET', f'/repos/{updates.REPOSITORY}/releases/latest'))
        self.assertEqual(set(request.kwargs), {'headers'})
        self.assertEqual(set(request.kwargs['headers']), {'Accept', 'User-Agent', 'X-GitHub-Api-Version'})
        self.conn.close.assert_called_once()

    @patch.object(updates, 'VERSION', '1.9.2')
    def test_stable_numeric_comparison(self):
        for tag in ('v1.9.2', '1.9.2', '1.8.100', '0.99.0'):
            self.assertEqual(self.release(tag_name=tag)['status'], 'current')
        for tag in ('1.9.3', 'v1.10.0', 'v2.0.0'):
            self.assertEqual(self.release(tag_name=tag)['status'], 'available')
        for flag in ('draft', 'prerelease'):
            self.assertEqual(self.release(tag_name='v2.0.0', **{flag: True})['status'], 'unpublished')

    def test_untrusted_or_malformed_metadata(self):
        for tag in (None, 2, [], 'v1', 'v2.0.0-rc.1', '01.2.3', '2.0.0\n',
                    '2.0.0/../../file', '<a href="javascript:bad">', '９.８.７'):
            with self.subTest(tag=tag):
                info = self.release(tag_name=tag)
                self.assertEqual(info['status'], 'error')
                self.assertNotIn('latest', info)
        for data in (b'{}', b'[]', b'not json', b' ' * updates._MAX_RESPONSE + b'{}'):
            self.response.read.return_value = data
            self.assertEqual(updates.check_update()['status'], 'error')

    def test_http_errors_are_not_reported_as_up_to_date(self):
        for code in (301, 403, 404, 429, 503):
            self.response.status = code
            status = 'unpublished' if code == 404 else 'error'
            self.assertEqual(updates.check_update()['status'], status)
        self.response.read.assert_not_called()
        for exc in (TimeoutError(), OSError('internal detail'), http.client.IncompleteRead(b'')):
            self.conn.getresponse.side_effect = exc
            result = updates.check_update()
            self.assertEqual(result['status'], 'error')
            self.assertNotIn('internal detail', result['message'])

    def test_check_requires_local_post_and_does_not_lock_instruments(self):
        server = self.enterContext(bench.LocalServer(('127.0.0.1', 0), bench.Handler))
        # No instruments, files, threads or write lock on this Bench instance.
        server.app = bench.Bench.__new__(bench.Bench)
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.shutdown)
        origin = f'http://127.0.0.1:{server.server_port}'

        def request(method, path, code, **headers):
            conn = http.client.HTTPConnection(*server.server_address, timeout=2)
            try:
                conn.request(method, path, body='{}' if method == 'POST' else None, headers=headers)
                response = conn.getresponse()
                self.assertEqual(response.status, code)
                return json.loads(response.read())
            finally:
                conn.close()

        self.assertEqual(request('GET', '/api/version', 200), updates.version_info())
        request('GET', '/api/update/check', 404)
        request('POST', '/api/update/check', 403)
        self.https.assert_not_called()
        self.response.read.return_value = json.dumps({'tag_name': updates.VERSION}).encode()
        headers = {'Origin': origin, 'Content-Type': 'application/json', 'X-BenchView': '1'}
        self.assertEqual(request('POST', '/api/update/check', 200, **headers)['status'], 'current')
        self.https.assert_called_once()
