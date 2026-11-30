"""wcie-nvcf-guard unit tests against strict fake NVCF and GitLab APIs."""
from datetime import datetime
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / 'dot_agents/skills/wcie-nvcf/scripts/executable_wcie-nvcf-guard'
FN = '123e4567-e89b-42d3-a456-426614174000'
VER = '123e4567-e89b-42d3-a456-426614174001'
NGC_SECRET = 'SENTINEL-NGC-not-a-real-secret'
GL_SECRET = 'SENTINEL-GITLAB-not-a-real-secret'


class FakeAPI:
    def __init__(self, root):
        self.root = Path(root)
        self.transition = self.root / 'ngc-transition'
        self.function_exists = True
        self.function_name = 'qa-smoke'
        self.initial_status = 'ACTIVE'
        self.delete_status = 202
        self.mr_exists = True
        self.mr_state = 'opened'
        self.mr_draft = True
        self.mr_branch = 'qa/smoke'
        self.branch_exists = True
        self.bad_auth = []
        self.unmodelled = []
        self.deleted_branches = []
        self.deployment_gets = []
        self.lock = threading.Lock()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def serve(self, method):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length).decode() if length else ''
                parsed = urllib.parse.urlparse(self.path)
                with fake.lock:
                    status, payload = fake.handle(method, parsed.path, urllib.parse.parse_qs(parsed.query), body,
                                                  self.headers)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.serve('GET')

            def do_PUT(self):
                self.serve('PUT')

            def do_DELETE(self):
                self.serve('DELETE')

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def status(self):
        return 'INACTIVE' if self.transition.exists() else self.initial_status

    def handle(self, method, path, query, body, headers):
        nvcf_fn = f'/v2/nvcf/functions/{FN}/versions/{VER}'
        nvcf_deploy = f'/v2/nvcf/deployments/functions/{FN}/versions/{VER}'
        if path.startswith('/v2/nvcf/'):
            if headers.get('Authorization') != f'Bearer {NGC_SECRET}':
                self.bad_auth.append((method, path, 'nvcf'))
                return 401, {'error': 'bad auth'}
        if path.startswith('/api/v4/'):
            if headers.get('PRIVATE-TOKEN') != GL_SECRET:
                self.bad_auth.append((method, path, 'gitlab'))
                return 401, {'error': 'bad auth'}

        if method == 'GET' and path == nvcf_fn:
            if not self.function_exists:
                return 404, {'error': 'not found'}
            status = self.status()
            active_instances = [{'id': 'instance-1'}] if status == 'ACTIVE' else []
            return 200, {'function': {'name': self.function_name, 'status': status,
                                      'activeInstances': active_instances},
                         'name': self.function_name, 'status': status}
        if method == 'GET' and path == nvcf_deploy:
            self.deployment_gets.append(path)
            return 418, {'error': 'deployment inspection must not be called'}
        if method == 'DELETE' and path == nvcf_deploy:
            if self.delete_status == 404:
                return 404, {'error': 'not found'}
            if self.delete_status == 403:
                return 403, {'error': 'forbidden'}
            self.transition.touch()
            return 202, {}

        mr = '/api/v4/projects/593813/merge_requests/7'
        if method == 'GET' and path == mr:
            if not self.mr_exists:
                return 404, {'error': 'not found'}
            return 200, {'state': self.mr_state, 'draft': self.mr_draft, 'source_branch': self.mr_branch}
        if method == 'PUT' and path == mr:
            if json.loads(body or '{}').get('state_event') != 'close':
                return 400, {'error': 'unexpected mutation'}
            self.mr_state = 'closed'
            return 200, {'state': 'closed', 'draft': self.mr_draft, 'source_branch': self.mr_branch}
        branch = '/api/v4/projects/593813/repository/branches/qa%2Fsmoke'
        if method == 'DELETE' and path == branch:
            self.deleted_branches.append('qa/smoke')
            if not self.branch_exists:
                return 404, {'error': 'not found'}
            self.branch_exists = False
            return 204, {}

        self.unmodelled.append((method, path))
        return 418, {'error': 'unmodelled'}


class WcieNvcfGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.api = FakeAPI(self.root)
        self.addCleanup(self.api.close)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.argv_log = self.root / 'ngc-argv'
        self.mode = self.root / 'ngc-mode'
        self.set_ngc_mode('remove-ok')
        fleet = self.root / 'fleet'
        fleet.write_text(f'''#!/bin/bash
if [ "$1 $2" = "secret get" ]; then
  case "$3" in
    *"NGC WCIE API Token"*) printf '%s\\n' '{NGC_SECRET}' ; exit 0 ;;
    *"NV Gitlab PAT"*) printf '%s\\n' '{GL_SECRET}' ; exit 0 ;;
  esac
fi
exit 1
''')
        fleet.chmod(0o755)
        ngc = self.root / 'ngc'
        ngc.write_text(f'''#!/bin/bash
printf '%s\\n' "$*" >> "{self.argv_log}"
if [ "$1" = "--version" ]; then echo 'NGC CLI 5.1.10'; exit 0; fi
mode="$(cat "{self.mode}")"
case "$mode" in
  remove-ok) touch "{self.api.transition}" ; exit 0 ;;
  remove-noop) exit 0 ;;
  forbidden) echo '403 Forbidden' >&2 ; exit 7 ;;
  fail) echo 'transport failed' >&2 ; exit 2 ;;
esac
exit 0
''')
        ngc.chmod(0o755)
        bb = self.root / 'bb'
        bb.write_text('#!/bin/bash\nexit 0\n')
        bb.chmod(0o755)
        self.fleet = fleet
        self.ngc = ngc
        self.bb = bb

    def set_ngc_mode(self, mode):
        self.mode.write_text(mode)

    def run_guard(self, *args):
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(self.home),
               'WCIE_NVCF_API_BASE': self.api.url + '/v2/nvcf',
               'WCIE_GITLAB_API_BASE': self.api.url + '/api/v4',
               'WCIE_FLEET_CMD': str(self.fleet), 'WCIE_NGC_CMD': str(self.ngc),
               'WCIE_BB_CMD': str(self.bb), 'BB_THREAD_STORAGE': str(self.root / 'thread')}
        result = subprocess.run([str(GUARD), *args], capture_output=True, text=True, env=env, timeout=20)
        argv = self.argv_log.read_text() if self.argv_log.exists() else ''
        self.assertNotIn(NGC_SECRET, result.stdout + result.stderr + argv)
        self.assertNotIn(GL_SECRET, result.stdout + result.stderr + argv)
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            self.fail(f'non-JSON output: {result.stdout!r} stderr={result.stderr!r}')
        return result, payload, argv

    def ids(self):
        return ['--function-id', FN, '--version-id', VER]

    def test_inspect_active_with_mr(self):
        result, out, _ = self.run_guard('inspect', *self.ids(), '--mr-iid', '7')
        self.assertEqual(result.returncode, 0, out)
        self.assertEqual(out['status'], 'ACTIVE')
        self.assertEqual(out['deployment_status'], 'ACTIVE')
        self.assertEqual(out['active_instances'], 1)
        self.assertEqual(out['name'], 'qa-smoke')
        self.assertEqual(out['mr_state'], 'opened')
        self.assertTrue(out['mr_draft'])
        self.assertEqual(self.api.deployment_gets, [])

    def test_inspect_inactive_and_not_found(self):
        self.api.transition.touch()
        result, out, _ = self.run_guard('inspect', *self.ids())
        self.assertEqual(result.returncode, 0, out)
        self.assertEqual(out['status'], 'INACTIVE')
        self.assertEqual(out['active_instances'], 0)
        self.assertIsNone(out['mr_state'])

        self.api.function_exists = False
        result, out, _ = self.run_guard('inspect', *self.ids(), '--mr-iid', '7')
        self.assertEqual(result.returncode, 0, out)
        self.assertEqual(out['status'], 'NOT_FOUND')
        self.assertIsNone(out['name'])
        self.assertEqual(out['active_instances'], 0)
        self.assertEqual(out['mr_state'], 'opened')
        self.assertEqual(self.api.deployment_gets, [])

    def test_down_happy_path_undeploys_closes_draft_and_deletes_branch(self):
        result, out, argv = self.run_guard('down', *self.ids(), '--mr-iid', '7', '--branch', 'qa/smoke')
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue(out['complete'])
        self.assertEqual(out['status'], 'INACTIVE')
        self.assertEqual(out['mr_state'], 'closed')
        self.assertIn(f'cf function deploy remove {FN}:{VER} --graceful --org 1029856856099100 --team wcie-dev', argv)
        self.assertFalse(self.api.branch_exists)
        self.assertEqual(self.api.deleted_branches, ['qa/smoke'])

    def test_down_while_nvcf_is_still_draining_is_incomplete(self):
        self.set_ngc_mode('remove-noop')
        result, out, _ = self.run_guard('down', *self.ids())
        self.assertEqual(result.returncode, 0, out)
        self.assertFalse(out['complete'])
        self.assertEqual(out['status'], 'ACTIVE')

    def test_down_refuses_a_non_qa_function(self):
        self.api.function_name = 'internal-production'
        result, out, argv = self.run_guard('down', *self.ids())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(out['code'], 'not_qa_function')
        self.assertIn('internal-production', out['error'])
        self.assertNotIn('deploy remove', argv)


    def test_down_already_inactive_does_not_require_a_qa_name(self):
        self.api.transition.touch()
        self.api.function_name = 'internal-production'
        result, out, argv = self.run_guard('down', *self.ids())
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue(out['complete'])
        self.assertEqual(out['status'], 'INACTIVE')
        self.assertEqual(argv, '')

    def test_down_refuses_a_nameless_active_function(self):
        self.api.function_name = None
        result, out, argv = self.run_guard('down', *self.ids())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(out['code'], 'not_qa_function')
        self.assertIn('None', out['error'])
        self.assertNotIn('deploy remove', argv)

    def test_down_refuses_to_close_a_non_draft_mr(self):
        self.api.mr_draft = False
        result, out, _ = self.run_guard('down', *self.ids(), '--mr-iid', '7')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(out['code'], 'mr_not_draft')
        self.assertIn('!7', out['error'])

    def test_down_403_refuses_forbidden_with_function_ids(self):
        self.set_ngc_mode('forbidden')
        result, out, _ = self.run_guard('down', *self.ids())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(out['code'], 'undeploy_forbidden')
        self.assertIn(FN, out['error'])
        self.assertIn(VER, out['error'])

    def test_down_pending_only_closes_draft_mr(self):
        result, out, argv = self.run_guard('down', '--mr-iid', '7', '--branch', 'qa/smoke')
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue(out['complete'])
        self.assertEqual(out['mr_state'], 'closed')
        self.assertIsNone(out['function_id'])
        self.assertEqual(argv, '')
        self.assertFalse(self.api.branch_exists)


    def test_probe_resolves_tools_from_local_bin_with_restricted_path(self):
        local = self.home / '.local/bin'
        local.mkdir(parents=True)
        for name, tool in [('fleet', self.fleet), ('ngc', self.ngc), ('bb', self.bb)]:
            os.symlink(tool, local / name)
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(self.home),
               'WCIE_NVCF_API_BASE': self.api.url + '/v2/nvcf',
               'WCIE_GITLAB_API_BASE': self.api.url + '/api/v4'}
        result = subprocess.run([str(GUARD), 'probe'], capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)['secrets_ok'])

    def test_probe_and_ledger_append(self):
        result, out, _ = self.run_guard('probe')
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue(out['secrets_ok'])
        self.assertIn('5.1.10', out['ngc_version'])

        result, out, _ = self.run_guard('ledger-append', '--action', 'up', '--deployment-id', 'dep-1',
                                        '--cluster', 'nvcf-dgxc-k8s-oci-jbp-prd19', '--name', 'smoke',
                                        '--gpus', '1', '--function-id', FN, '--version-id', VER, '--mr-iid', '7')
        self.assertEqual(result.returncode, 0, out)
        ledger = self.root / 'thread/nvcf-ledger.jsonl'
        written = json.loads(ledger.read_text().strip())
        self.assertEqual(written['deployment_id'], 'dep-1')
        datetime.fromisoformat(written['at'])
        datetime.fromisoformat(out['at'])

    def test_down_falls_back_to_api_delete_after_ordinary_ngc_failure(self):
        self.set_ngc_mode('fail')
        result, out, _ = self.run_guard('down', *self.ids())
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue(out['complete'])
        self.assertEqual(out['status'], 'INACTIVE')

    def test_invalid_ids_are_refused(self):
        result, out, _ = self.run_guard('inspect', '--function-id', 'not-a-uuid', '--version-id', VER)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(out['code'], 'invalid_input')


if __name__ == '__main__':
    unittest.main()
