import io
import json
import os
import sys
import unittest
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import repository_content


class GitHubMetadataTests(unittest.TestCase):
    def test_configured_token_authenticates_metadata_request(self):
        def respond(request, timeout):
            self.assertEqual(request.full_url, 'https://api.github.com/repos/example/public')
            self.assertEqual(request.get_header('Authorization'), 'Bearer test-token')
            self.assertEqual(timeout, 30)
            return io.BytesIO(b'{"private": false, "visibility": "public"}')

        with patch.dict(os.environ, {'GITHUB_TOKEN': 'test-token'}, clear=True):
            with patch.object(repository_content, 'urlopen', side_effect=respond):
                self.assertEqual(repository_content.github_json('repos/example/public'),
                                 {'private': False, 'visibility': 'public'})


    def test_rate_limit_response_has_actionable_diagnostic(self):
        for code, headers in [(403, {'X-RateLimit-Remaining': '0'}),
                              (403, {'Retry-After': '60'}), (429, {})]:
            with self.subTest(code=code, headers=headers):
                response_headers = Message()
                for name, value in headers.items():
                    response_headers[name] = value
                error = HTTPError('https://api.github.com/repos/example/public',
                                  code, 'Forbidden', response_headers, io.BytesIO())
                self.addCleanup(error.close)
                with patch.object(repository_content, 'urlopen', side_effect=error):
                    with self.assertRaisesRegex(RuntimeError, 'GitHub API rate limit exceeded.*GITHUB_TOKEN'):
                        repository_content.github_json('repos/example/public')
    def test_missing_or_blank_token_keeps_anonymous_requests_available(self):
        for environment in [{}, {'GITHUB_TOKEN': ''}, {'GITHUB_TOKEN': '   '}]:
            with self.subTest(environment=environment):
                def respond(request, timeout):
                    self.assertIsNone(request.get_header('Authorization'))
                    return io.BytesIO(b'{}')
                with patch.dict(os.environ, environment, clear=True):
                    with patch.object(repository_content, 'urlopen', side_effect=respond):
                        self.assertEqual(repository_content.github_json('repos/example/public'), {})

    def test_unrelated_http_errors_are_not_relabelled_as_rate_limits(self):
        for code in [401, 403, 404, 500]:
            with self.subTest(code=code):
                error = HTTPError('https://api.github.com/repos/example/public',
                                  code, 'Request failed', Message(), io.BytesIO())
                self.addCleanup(error.close)
                with patch.object(repository_content, 'urlopen', side_effect=error):
                    with self.assertRaises(HTTPError) as raised:
                        repository_content.github_json('repos/example/public')
                    self.assertIs(raised.exception, error)

    def test_authenticated_metadata_still_rejects_non_public_sources_before_clone(self):
        for metadata in [{'private': True, 'visibility': 'private'},
                         {'private': False, 'visibility': 'internal'},
                         {'private': False}, {'visibility': 'public'}, {}]:
            with self.subTest(metadata=metadata):
                with patch.dict(os.environ, {'GITHUB_TOKEN': 'test-token'}, clear=True):
                    with patch.object(repository_content, 'urlopen',
                                      return_value=io.BytesIO(json.dumps(metadata).encode())):
                        with patch.object(repository_content.subprocess, 'run') as clone:
                            with self.assertRaisesRegex(ValueError, 'Refusing non-public source'):
                                repository_content.snapshot({'repository': 'example/private'})
                            clone.assert_not_called()

    def test_workflow_passes_automatic_token_to_build_step(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/publish.yml').read_text()
        build_step = workflow.split('- name: Snapshot approved public sources and build\n', 1)[1].split('\n      - ', 1)[0]
        self.assertIn('GITHUB_TOKEN: ${{ github.token }}', build_step)


if __name__ == '__main__':
    unittest.main()
