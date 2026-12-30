import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'dot_local/bin/executable_fleet'
USER_CA = 'ecdsa-sha2-nistp256 AAAAUSERCA'
HOST_CA = 'ecdsa-sha2-nistp256 AAAAHOSTCA'
TOKEN = 'eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.c2ln'

def clean_env(**values):
    # Never all of os.environ: an inherited FLEET_AGENT_SOCK, FLEET_SECRETS_SOCK, SSH_AUTH_SOCK, or
    # XDG_RUNTIME_DIR points fleet at the host's live sockets, and some tests remove "their" socket.
    env = {k: v for k, v in os.environ.items() if k in ('PATH', 'LANG', 'TMPDIR', 'USER', 'LOGNAME') or k.startswith('LC_')}
    env.update(values)
    return env


STEP_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
with open(os.environ['STEP_LOG'], 'a') as f:
    f.write(json.dumps(a) + '\n')
def opt(name):
    return a[a.index(name) + 1] if name in a else None
if a[:2] == ['ca', 'root']:
    Path(a[2]).write_text('ROOT\n')
elif a[:2] == ['ca', 'certificate']:
    if opt('--token') != os.environ['EXPECT_TOKEN']:
        sys.exit('bad token')
    Path(a[3]).write_text('CERT ' + a[2] + '\n')
    Path(a[4]).write_text('KEY\n')
elif a[:2] == ['certificate', 'needs-renewal']:
    sys.exit(int(os.environ.get('NEEDS_X509', '1')) if Path(a[2]).exists() else 2)
elif a[:2] in (['ca', 'renew'], ['ca', 'revoke']):
    pass
elif a[:2] == ['ssh', 'needs-renewal']:
    sys.exit(int(os.environ.get('NEEDS_SSH', '1')))
elif a[:2] == ['ssh', 'certificate']:
    pub = Path(a[3])
    pub.with_name(pub.name[:-4] + '-cert.pub').write_text('CERT\n')
elif a[:2] == ['ssh', 'config']:
    print(os.environ['HOST_CA'] if '--host' in a else os.environ['USER_CA'])
elif a[:2] == ['ca', 'token']:
    seen = {'key': Path(opt('--key')).read_text(), 'password': Path(opt('--password-file')).read_text(),
            'key_path': opt('--key'), 'sans': [a[i + 1] for i, x in enumerate(a) if x == '--san']}
    Path(os.environ['STEP_LOG']).with_name('token-seen.json').write_text(json.dumps(seen))
    print(os.environ['EXPECT_TOKEN'])
else:
    sys.exit('unexpected ' + ' '.join(a))
'''

OP_STUB = r'''#!/bin/sh
[ "$1" = read ] || exit 1
case "$2" in
  "op://Vault/Enroll/jwk_encrypted") printf 'JWE-KEY' ;;
  "op://Vault/Enroll/password") printf 'PASSWORD' ;;
  "op://Vault/Admin/jwk_encrypted") printf 'ADMIN-KEY' ;;
  "op://Vault/Admin/password") printf 'ADMIN-PASSWORD' ;;
  "op://Personal/Fleet config/ca_url") printf 'https://ca.example' ;;
  "op://Personal/Fleet config/fingerprint") printf 'abababababababababababababababababababababababababababababababab' ;;
  "op://Personal/Fleet config/broker_url") printf 'https://ca.example:8443' ;;
  "op://Personal/Fleet config/enroll_item") printf 'op://Vault/Enroll' ;;
  "op://Personal/Fleet config/admin_item") printf 'op://Vault/Admin' ;;
  *) exit 2 ;;
esac
'''


class FleetBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        bin_dir = self.home / 'bin'
        bin_dir.mkdir()
        recorder = '#!/bin/sh\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$HOME/scheduler.log"\n'
        for name, body in [('step', STEP_STUB), ('op', OP_STUB), ('launchctl', recorder), ('systemctl', recorder),
                           ('loginctl', recorder), ('crontab', recorder), ('journalctl', recorder)]:
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o700)
        self.log = self.home / 'step.log'
        # On Linux, fleet puts the agent and secrets sockets under XDG_RUNTIME_DIR, and falls back to
        # FLEET_RUNTIME_BASE/UID (/run/user/UID) without it. Both are the test's, or a test that removes
        # its socket would remove the host's live one.
        runtime = self.home / 'run'
        runtime.mkdir(mode=0o700)
        (self.home / 'run-user').mkdir(mode=0o755)
        self.env = clean_env(HOME=str(self.home), PATH=f'{bin_dir}:{os.environ["PATH"]}',
                        XDG_RUNTIME_DIR=str(runtime), FLEET_RUNTIME_BASE=str(self.home / 'run-user'),
                        STEP_LOG=str(self.log), EXPECT_TOKEN=TOKEN, USER_CA=USER_CA, HOST_CA=HOST_CA,
                        XDG_CONFIG_HOME=str(self.home / '.config'), XDG_STATE_HOME=str(self.home / '.local/state'),
                        FLEET_PYLON=str(self.home / 'no-pylon'), FLEET_TAILSCALE=str(self.home / 'no-tailscale'))
        self.state = self.home / '.local/state/fleet'

    def fleet(self, *args, stdin=None, **env):
        return subprocess.run(['bash', str(SCRIPT), *args], input=stdin, capture_output=True, text=True,
                              env=dict(self.env, **env))

    def enroll(self, *extra):
        result = self.fleet('enroll', 'node-1.fleet', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                            *extra, stdin=TOKEN + '\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def mode(self, path):
        return stat.S_IMODE(path.stat().st_mode)


class Fleet(FleetBase):
    def test_enroll_writes_identity_with_private_modes(self):
        self.enroll()
        self.assertEqual(self.mode(self.state), 0o700)
        for name in ['node.key', 'id_fleet']:
            self.assertEqual(self.mode(self.state / name), 0o600)
        self.assertTrue((self.state / 'id_fleet-cert.pub').exists())
        self.assertIn('CERT node-1.fleet', (self.state / 'node.crt').read_text())
        ssh_sign = [c for c in self.calls() if c[:2] == ['ssh', 'certificate']]
        self.assertEqual(len(ssh_sign), 1)
        self.assertIn('--sign', ssh_sign[0])
        self.assertEqual(ssh_sign[0][ssh_sign[0].index('--provisioner') + 1], 'fleet')
        self.assertNotIn(TOKEN, json.dumps([c for c in self.calls() if c[:2] != ['ca', 'certificate']]))

    def test_enroll_ssh_config_is_usable(self):
        self.enroll()
        fragment = self.home / '.ssh/fleet/config'
        result = subprocess.run(['ssh', '-G', '-F', str(fragment), 'example.com'], capture_output=True, text=True,
                                check=True, env=self.env)
        self.assertIn(f'certificatefile {self.state}/id_fleet-cert.pub\n', result.stdout)
        self.assertIn(f'identityfile {self.state}/id_fleet\n', result.stdout)
        self.assertNotIn('/.ssh/id_', result.stdout)
        self.assertIn(f'{self.home}/.ssh/fleet/known_hosts', result.stdout)
        self.assertEqual((self.home / '.ssh/fleet/known_hosts').read_text(), f'@cert-authority * {HOST_CA}\n')

    def test_existing_default_keys_stay_usable(self):
        ssh = self.home / '.ssh'
        ssh.mkdir(mode=0o700)
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(ssh / 'id_ed25519')], check=True)
        self.enroll()
        fragment = (ssh / 'fleet/config').read_text()
        self.assertIn(f'IdentityFile {ssh}/id_ed25519\n', fragment)
        self.assertNotIn('id_rsa', fragment)

    def test_renew_picks_up_a_new_default_key(self):
        self.enroll()
        ssh = self.home / '.ssh'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(ssh / 'id_ed25519')], check=True)
        self.assertEqual(self.fleet('renew').returncode, 0)
        self.assertIn(f'IdentityFile {ssh}/id_ed25519\n', (ssh / 'fleet/config').read_text())

    def test_trust_preserves_existing_keys_and_is_idempotent(self):
        ssh = self.home / '.ssh'
        ssh.mkdir(mode=0o700)
        keys = ssh / 'authorized_keys'
        keys.write_text('ssh-ed25519 AAAAEXISTING laptop\n')
        keys.chmod(0o600)
        self.enroll()
        self.enroll()
        text = keys.read_text()
        self.assertTrue(text.startswith('ssh-ed25519 AAAAEXISTING laptop\n'))
        self.assertEqual(text.count('# BEGIN fleet'), 1)
        self.assertIn(f'cert-authority,principals="ryan" {USER_CA}\n', text)
        self.assertEqual(self.mode(keys), 0o600)
        self.assertEqual(self.fleet('untrust').returncode, 0)
        self.assertEqual(keys.read_text(), 'ssh-ed25519 AAAAEXISTING laptop\n')

    def test_no_trust_leaves_authorized_keys_alone(self):
        self.enroll('--no-trust')
        self.assertFalse((self.home / '.ssh/authorized_keys').exists())

    def test_principal_is_configurable(self):
        self.enroll('--principal', 'rolson')
        self.assertIn('cert-authority,principals="rolson"', (self.home / '.ssh/authorized_keys').read_text())

    def test_renew_does_nothing_while_certificates_are_fresh(self):
        self.enroll()
        self.log.unlink()
        result = self.fleet('renew')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse([c for c in self.calls() if c[:2] in (['ca', 'renew'], ['ssh', 'certificate'])])

    def test_renew_refreshes_expiring_certificates(self):
        self.enroll()
        self.log.unlink()
        result = self.fleet('renew', NEEDS_X509='0', NEEDS_SSH='0')
        self.assertEqual(result.returncode, 0, result.stderr)
        kinds = [c[:2] for c in self.calls()]
        self.assertIn(['ca', 'renew'], kinds)
        self.assertIn(['ssh', 'certificate'], kinds)

    def test_renew_reissues_missing_ssh_certificate(self):
        self.enroll()
        (self.state / 'id_fleet-cert.pub').unlink()
        self.log.unlink()
        self.assertEqual(self.fleet('renew').returncode, 0)
        self.assertIn(['ssh', 'certificate'], [c[:2] for c in self.calls()])

    def pylon_stub(self, supports_renew=True):
        pylon = self.home / 'bin/pylon'
        renew = 'printf "%s\\n" "$@" > "$HOME/pylon-args"' if supports_renew else 'exit 2'
        pylon.write_text(f'#!/bin/sh\nif [ "$1" = renew ]; then\n  [ "$2" = --help ] && {{ {"exit 0" if supports_renew else "exit 2"}; }}\n'
                         f'  {renew}\nfi\n')
        pylon.chmod(0o700)
        return pylon

    def test_renew_uses_pylon_when_it_can_renew(self):
        self.enroll()
        self.log.unlink()
        pylon = self.pylon_stub()
        result = self.fleet('renew', FLEET_PYLON=str(pylon))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'pylon-args').read_text().splitlines(),
                         ['renew', '--ca-url', 'https://ca.example', '--state', str(self.state),
                          '--name', 'node-1.fleet'])
        self.assertFalse([c for c in self.calls() if c[:2] in (['ca', 'renew'], ['ssh', 'certificate'])])

    def test_renew_falls_back_to_step_for_an_older_pylon(self):
        self.enroll()
        self.log.unlink()
        pylon = self.pylon_stub(supports_renew=False)
        result = self.fleet('renew', FLEET_PYLON=str(pylon), NEEDS_X509='0', NEEDS_SSH='0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(['ca', 'renew'], [c[:2] for c in self.calls()])
        self.assertFalse((self.home / 'pylon-args').exists())

    def test_renew_writes_ssh_aliases_from_the_broker(self):
        self.enroll()
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\ncase "$*" in *v1/ssh-hosts*) [ -f "$HOME/broker-down" ] && exit 7\n'
                        '  printf "bb brev.example.ts.net ubuntu\\nbad ProxyCommand=x u\\ngpu gpu.corp.example ryan bb\\nevil h u -oProxyCommand=x\\nip 100.64.0.7 u - ip-host.example.ts.net\\n" ;; esac\n')
        curl.chmod(0o700)
        self.assertEqual(self.fleet('renew').returncode, 0)
        config = self.home / '.ssh/fleet/config'
        text = config.read_text()
        self.assertIn('Host bb\n    HostName brev.example.ts.net\n    User ubuntu\n    Port 22\n    StrictHostKeyChecking accept-new\n', text)
        self.assertNotIn('ProxyCommand', text)
        self.assertIn('Host gpu\n    HostName gpu.corp.example\n    User ryan\n    Port 22\n    StrictHostKeyChecking accept-new\n    ProxyJump bb\n', text)
        self.assertNotIn('Host evil', text)
        self.assertIn('Host ip\n    HostName 100.64.0.7\n    User u\n    Port 22\n    StrictHostKeyChecking accept-new\n    HostKeyAlias ip-host.example.ts.net\n', text)
        self.assertNotIn('ProxyJump -', text)
        self.assertLess(text.index('Host bb'), text.index('Host *'))
        resolved = subprocess.run(['ssh', '-G', '-F', str(config), 'bb'], capture_output=True, text=True, check=True).stdout
        self.assertIn('hostname brev.example.ts.net\n', resolved)
        self.assertIn('user ubuntu\n', resolved)
        self.assertIn(f'certificatefile {self.state}/id_fleet-cert.pub', resolved)
        # The last alias has no jump and no host key alias: renew must still succeed.
        curl.write_text('#!/bin/sh\ncase "$*" in *v1/ssh-hosts*) printf "ip 100.64.0.7 u - k.example\\nbb h ubuntu\\n" ;; esac\n')
        result = self.fleet('renew')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Host bb\n    HostName h\n    User ubuntu\n    Port 22\n    StrictHostKeyChecking accept-new\nHost *.ts.net ', config.read_text())
        curl.write_text('#!/bin/sh\ncase "$*" in *v1/ssh-hosts*) [ -f "$HOME/broker-down" ] && exit 7\n'
                        '  printf "bb brev.example.ts.net ubuntu\\n" ;; esac\n')
        self.assertEqual(self.fleet('renew').returncode, 0)
        # A broker outage keeps the last list instead of dropping the aliases.
        (self.home / 'broker-down').write_text('')
        self.assertEqual(self.fleet('renew').returncode, 0)
        self.assertIn('Host bb\n', config.read_text())

    def test_a_fleet_alias_keeps_port_22_when_a_later_config_names_the_same_host(self):
        # ~/.brev/ssh_config is included after the fleet config and sets Port 11009 for spark-p.
        # SSH takes the first value of each option, so without a port of its own the alias got 11009.
        self.enroll()
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\ncase "$*" in *v1/ssh-hosts*) printf "spark-p 100.64.0.9 ryan - spark-p\\n" ;; esac\n')
        curl.chmod(0o700)
        self.assertEqual(self.fleet('renew').returncode, 0)
        main = self.home / '.ssh/config'
        brev = self.home / 'brev_ssh_config'
        brev.write_text('Host spark-p\n  HostName 127.0.0.1\n  Port 11009\n  User other\n')
        main.write_text(f'Include {self.home}/.ssh/fleet/config\nInclude {brev}\n')
        resolved = subprocess.run(['ssh', '-G', '-F', str(main), 'spark-p'], capture_output=True, text=True,
                                  check=True).stdout
        self.assertIn('port 22\n', resolved)
        self.assertIn('hostname 100.64.0.9\n', resolved)
        self.assertIn('user ryan\n', resolved)

    def test_ssh_config_accepts_new_host_keys_only_for_fleet_hosts(self):
        self.enroll()
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\ncase "$*" in *v1/ssh-hosts*) printf "bb 100.112.0.5 ubuntu - brev.example.ts.net\\n" ;; esac\n')
        curl.chmod(0o700)
        tailscale = self.home / 'bin/tailscale'
        tailscale.write_text('#!/bin/sh\n[ "$1 $2" = "status --json" ] || exit 1\n'
                             'printf \'{\\n  "MagicDNSSuffix": "tail1.ts.net",\\n  "Self": {}\\n}\\n\'\n')
        tailscale.chmod(0o700)
        self.assertEqual(self.fleet('renew', FLEET_TAILSCALE=str(tailscale)).returncode, 0)
        config = self.home / '.ssh/fleet/config'
        text = config.read_text()
        self.assertIn('    CanonicalDomains tail1.ts.net\n', text)
        self.assertIn('    CanonicalizeMaxDots 0\n', text)

        def checking(host):
            out = subprocess.run(['ssh', '-G', '-F', str(config), host], capture_output=True, text=True,
                                 check=True).stdout
            return next(line.split()[1] for line in out.splitlines() if line.startswith('stricthostkeychecking '))

        for host in ['bb', '100.64.0.1', '100.127.255.254', 'node.tail1.ts.net', 'other.ts.net']:
            self.assertEqual(checking(host), 'accept-new', host)
        for host in ['github.com', 'example.com', '100.63.1.1', '100.128.0.1', '10.0.0.1']:
            self.assertEqual(checking(host), 'ask', host)

        # Without tailscale, bare names stay as typed, and addresses and ts.net names still accept new keys.
        self.assertEqual(self.fleet('renew', FLEET_TAILSCALE=str(self.home / 'no-tailscale')).returncode, 0)
        text = config.read_text()
        self.assertNotIn('Canonical', text)
        self.assertEqual(checking('100.100.1.2'), 'accept-new')
        self.assertEqual(checking('example.com'), 'ask')

        # A malformed suffix is ignored rather than written into the config.
        tailscale.write_text('#!/bin/sh\nprintf \'{"MagicDNSSuffix": "x y\\\\nHost *"}\'\n')
        self.assertEqual(self.fleet('renew', FLEET_TAILSCALE=str(tailscale)).returncode, 0)
        self.assertNotIn('Canonical', config.read_text())

    def test_renew_without_enrollment_fails(self):
        result = self.fleet('renew')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not enrolled', result.stderr)

    def test_bad_token_leaves_no_identity(self):
        result = self.fleet('enroll', 'node-1.fleet', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                            stdin='wrong.token.value\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.state / 'node.crt').exists())
        self.assertFalse((self.state / 'node.key').exists())

    def test_invalid_inputs_are_rejected(self):
        cases = {
            'name': ['enroll', 'bad name', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32],
            'url': ['enroll', 'node', '--ca-url', 'http://ca.example', '--fingerprint', 'ab' * 32],
            'fingerprint': ['enroll', 'node', '--ca-url', 'https://ca.example', '--fingerprint', 'xyz'],
            'principal': ['enroll', 'node', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                          '--principal', 'a"b'],
        }
        for label, args in cases.items():
            with self.subTest(label):
                self.assertNotEqual(self.fleet(*args, stdin=TOKEN + '\n').returncode, 0)
        self.assertFalse(self.log.exists())

    def test_config_values_are_not_executed(self):
        cfg = self.home / '.config/fleet'
        cfg.mkdir(parents=True)
        marker = self.home / 'pwned'
        (cfg / 'config').write_text(f'ca_url=$(touch {marker})\n')
        self.fleet('status')
        self.assertFalse(marker.exists())

    def test_token_uses_1password_and_removes_secrets(self):
        init = self.fleet('init', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                          '--enroll-item', 'op://Vault/Enroll')
        self.assertEqual(init.returncode, 0, init.stderr)
        result = self.fleet('token', 'node-2.fleet', '--san', 'node-2', '--san', 'node-2.example')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), TOKEN)
        seen = json.loads((self.home / 'token-seen.json').read_text())
        self.assertEqual((seen['key'], seen['password']), ('JWE-KEY', 'PASSWORD'))
        self.assertEqual(seen['sans'], ['node-2.fleet', 'node-2', 'node-2.example'])
        self.assertFalse(Path(seen['key_path']).exists())

    def test_enroll_remote_sends_token_on_stdin_and_removes_secrets(self):
        ssh = self.home / 'bin/ssh'
        ssh.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/ssh-args"\ncat > "$HOME/ssh-stdin"\n')
        ssh.chmod(0o700)
        self.fleet('init', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                   '--enroll-item', 'op://Vault/Enroll')
        result = self.fleet('enroll-remote', 'user@box', 'box.fleet', '--no-trust')
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.home / 'ssh-args').read_text().splitlines()
        self.assertEqual(args[:2], ['--', 'user@box'])
        self.assertIn('fleet enroll box.fleet --ca-url https://ca.example', args[2])
        self.assertIn('--no-trust', args[2])
        self.assertNotIn(TOKEN, args[2])
        self.assertEqual((self.home / 'ssh-stdin').read_text().strip(), TOKEN)
        seen = json.loads((self.home / 'token-seen.json').read_text())
        self.assertFalse(Path(seen['key_path']).exists())
        (self.home / 'ssh-args').unlink()
        result = self.fleet('enroll-remote', '-oProxyCommand', 'box.fleet', '--no-trust')
        self.assertIn('invalid HOST', result.stderr)
        self.assertFalse((self.home / 'ssh-args').exists())

    def test_revoke_uses_a_revoke_token(self):
        self.fleet('init', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                   '--enroll-item', 'op://Vault/Enroll')
        result = self.fleet('revoke', '7mrlHuilZFCgm5n26BWUDU')
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        token = [c for c in calls if c[:2] == ['ca', 'token']][0]
        self.assertEqual(token[2], '340142925354073613744636653243438135724')
        self.assertIn('--revoke', token)
        revoke = [c for c in calls if c[:2] == ['ca', 'revoke']][0]
        self.assertEqual(revoke[2:4], ['340142925354073613744636653243438135724', '--token'])
        self.assertEqual(revoke[4], TOKEN)
        seen = json.loads((self.home / 'token-seen.json').read_text())
        self.assertFalse(Path(seen['key_path']).exists())
        self.assertNotEqual(self.fleet('revoke', '12a-b').returncode, 0)

    def test_status_reports_the_agent_and_the_broker(self):
        self.enroll()
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\nprintf ok\n')
        curl.chmod(0o700)
        result = self.fleet('status')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('agent: off\n', result.stdout)
        self.assertIn('broker: ok\n', result.stdout)
        sock, _ = self.start_real_agent()
        (self.home / '.ssh/fleet').mkdir(parents=True, exist_ok=True)
        (self.home / '.ssh/fleet/agent').write_text(f'{sock}\n')
        pylon = self.home / 'bin/pylon'
        pylon.write_text('#!/bin/sh\nexit 0\n')
        pylon.chmod(0o700)
        curl.write_text('#!/bin/sh\nexit 7\n')
        result = self.fleet('status', FLEET_PYLON=str(pylon), FLEET_AGENT_SOCK=str(sock))
        self.assertIn(f'agent: pylon on {sock}, 2 keys\n', result.stdout)
        self.assertIn('broker: no answer\n', result.stdout)

    def test_status_shows_the_serial_in_base62(self):
        self.enroll()
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes',
                        '-keyout', '/dev/null', '-subj', '/CN=t', '-days', '1',
                        '-set_serial', '340142925354073613744636653243438135724',
                        '-out', str(self.state / 'node.crt')], check=True, capture_output=True)
        result = self.fleet('status')
        self.assertIn('serial: 7mrlHuilZFCgm5n26BWUDU\n', result.stdout)

    def socat_stub(self):
        socat = self.home / 'bin/socat'
        socat.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/socat-args"\n')
        socat.chmod(0o700)

    def test_agent_bridges_a_local_socket_to_the_broker(self):
        self.enroll()
        self.socat_stub()
        result = self.fleet('agent', XDG_RUNTIME_DIR=str(self.home / 'run'))
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.home / 'socat-args').read_text().splitlines()
        sock = self.home / 'run/fleet-agent.sock' if os.uname().sysname == 'Linux' else self.home / '.ssh/fleet/agent.sock'
        self.assertEqual(args[-2], f'UNIX-LISTEN:{sock},fork,unlink-early,mode=600')
        self.assertEqual(args[-1], f'OPENSSL:ca.example:8444,cert={self.state}/node.crt,key={self.state}/node.key,'
                                   f'cafile={self.state}/root_ca.crt,verify=1')

    def test_agent_prefers_pylon(self):
        self.enroll()
        self.socat_stub()
        pylon = self.home / 'bin/pylon'
        pylon.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/pylon-args"\n')
        pylon.chmod(0o700)
        sock = self.home / 'a.sock'
        result = self.fleet('agent', FLEET_PYLON=str(pylon), FLEET_AGENT_SOCK=str(sock))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'pylon-args').read_text().splitlines(),
                         ['agent', '--socket', str(sock), '--broker', 'ca.example:8444',
                          '--cert', f'{self.state}/node.crt', '--key', f'{self.state}/node.key',
                          '--ca', f'{self.state}/root_ca.crt'])
        self.assertFalse((self.home / 'socat-args').exists())

    def tunnel(self, *args, **env):
        return self.fleet('tunnel', *args, FLEET_TUNNEL_NO_SERVICE='1', **env)

    def test_tunnel_client_listens_on_loopback_and_dials_mtls(self):
        self.enroll()
        self.socat_stub()
        r = self.tunnel('add', 'bb', '--mode', 'client', '--listen', '127.0.0.1:38900',
                        '--to', 'relay.example:8461', '--peer', 'bb-server')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.tunnel('run', 'bb')
        self.assertEqual(r.returncode, 0, r.stderr)
        args = (self.home / 'socat-args').read_text().splitlines()
        self.assertEqual(args[-2], 'TCP-LISTEN:38900,bind=127.0.0.1,reuseaddr,fork')
        self.assertEqual(args[-1], f'OPENSSL:relay.example:8461,cert={self.state}/node.crt,key={self.state}/node.key,'
                                   f'cafile={self.state}/root_ca.crt,verify=1,commonname=bb-server')

    def test_tunnel_server_accepts_only_fleet_certificates(self):
        self.enroll()
        self.socat_stub()
        self.assertEqual(self.tunnel('add', 'door', '--mode', 'server', '--listen', '100.64.0.9:8461',
                                     '--to', '127.0.0.1:38886').returncode, 0)
        self.assertEqual(self.tunnel('run', 'door').returncode, 0)
        args = (self.home / 'socat-args').read_text().splitlines()
        self.assertEqual(args[-2], f'OPENSSL-LISTEN:8461,bind=100.64.0.9,reuseaddr,fork,cert={self.state}/node.crt,'
                                   f'key={self.state}/node.key,cafile={self.state}/root_ca.crt,verify=1')
        self.assertEqual(args[-1], 'TCP:127.0.0.1:38886')

    def test_tunnel_gate_admits_fleet_certificates_and_forwards_ciphertext(self):
        self.enroll()
        self.socat_stub()
        r = self.tunnel('add', 'hop', '--mode', 'gate', '--listen', '10.0.0.5:8461',
                        '--to', 'bb-server.example:8461', '--allow', '10.0.0.9/32')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tunnel('run', 'hop').returncode, 0)
        args = (self.home / 'socat-args').read_text().splitlines()
        tls = f'cert={self.state}/node.crt,key={self.state}/node.key,cafile={self.state}/root_ca.crt,verify=1'
        self.assertEqual(args[-2], f'OPENSSL-LISTEN:8461,bind=10.0.0.5,reuseaddr,fork,{tls},range=10.0.0.9/32')
        # The inner TLS between client and server passes through unread.
        self.assertEqual(args[-1], 'TCP:bb-server.example:8461')

    def test_tunnel_client_via_a_gate_nests_tls(self):
        self.enroll()
        calls = self.home / 'socat-calls'
        socat = self.home / 'bin/socat'
        # The two socat processes run at once, so each call is one append, not one per argument.
        socat.write_text('#!/bin/sh\nline=$(printf "%s\\t" "$@")\nprintf "%s\\n" "$line" >> "$HOME/socat-calls"\n')
        socat.chmod(0o700)
        r = self.tunnel('add', 'bb', '--mode', 'client', '--listen', '127.0.0.1:38900', '--to', 'door.example:8461',
                        '--peer', 'bb-server', '--via', 'gate.example:8461', '--via-peer', 'gate')
        self.assertEqual(r.returncode, 0, r.stderr)
        # Both socat processes are stubs that exit at once. run exits non-zero when either one
        # ends, so the service manager restarts the pair.
        self.assertEqual(self.tunnel('run', 'bb').returncode, 1)
        tls = f'cert={self.state}/node.crt,key={self.state}/node.key,cafile={self.state}/root_ca.crt,verify=1'
        lines = sorted(l.rstrip('\t') for l in calls.read_text().splitlines())
        self.assertEqual(lines, sorted([
            # Outer layer: a loopback hop that wraps the inner stream in mTLS to the gate.
            f'TCP-LISTEN:38901,bind=127.0.0.1,reuseaddr,fork\tOPENSSL:gate.example:8461,{tls},commonname=gate',
            # Inner layer: mTLS to the server, checked against its fleet name, through the hop.
            f'TCP-LISTEN:38900,bind=127.0.0.1,reuseaddr,fork\tOPENSSL:127.0.0.1:38901,{tls},commonname=bb-server',
        ]))
        self.assertNotEqual(self.tunnel('add', 'bb', '--mode', 'client', '--listen', '127.0.0.1:38900',
                                        '--to', 'd:1', '--peer', 'p', '--via', 'g:1').returncode, 0)

    def test_tunnel_has_no_unauthenticated_relay(self):
        self.enroll()
        self.assertNotEqual(self.tunnel('add', 'hop', '--mode', 'relay', '--listen', '10.0.0.5:8461',
                                        '--to', 'h:8461').returncode, 0)
        for allow in ['10.0.0.9/32,exec=sh', 'any', '10.0.0.0/99']:
            self.assertNotEqual(self.tunnel('add', 'hop', '--mode', 'gate', '--listen', '10.0.0.5:8461',
                                            '--to', 'h:8461', '--allow', allow).returncode, 0, allow)

    def test_tunnel_rejects_bad_arguments(self):
        self.enroll()
        for args in [('add', 'x', '--mode', 'client', '--listen', '127.0.0.1:1', '--to', 'h:2'),
                     ('add', 'x', '--mode', 'bogus', '--listen', '127.0.0.1:1', '--to', 'h:2'),
                     ('add', 'x', '--mode', 'server', '--listen', '127.0.0.1:1', '--to', 'h:2,exec=sh'),
                     ('add', '../x', '--mode', 'server', '--listen', '127.0.0.1:1', '--to', 'h:2'),
                     ('run', 'missing')]:
            self.assertNotEqual(self.tunnel(*args).returncode, 0, args)

    def test_linux_sockets_stay_under_the_test_home(self):
        # The host's XDG_RUNTIME_DIR must not reach fleet, whatever the parent environment holds.
        runtime = Path(self.env['XDG_RUNTIME_DIR'])
        self.assertTrue(runtime.is_relative_to(self.home), runtime)
        self.enroll()
        (self.home / 'bin/uname').write_text('#!/bin/sh\n[ "$1" = -m ] && echo x86_64 || echo Linux\n')
        (self.home / 'bin/uname').chmod(0o700)
        sentinel = runtime / 'fleet-agent.sock'
        sentinel.write_text('')
        result = self.fleet('agent', 'remove')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(sentinel.exists())
        for line in (self.home / 'scheduler.log').read_text().splitlines():
            self.assertTrue(line.split()[0] in ('systemctl', 'launchctl', 'loginctl', 'crontab', 'journalctl'), line)

    def test_agent_refuses_a_socket_path_that_is_too_long(self):
        self.enroll()
        self.socat_stub()
        result = self.fleet('agent', FLEET_AGENT_SOCK='/tmp/' + 'x' * 120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('too long', result.stderr)
        self.assertFalse((self.home / 'socat-args').exists())

    def test_agent_install_schedules_a_service(self):
        sock, _ = self.start_real_agent()
        self.enroll()
        self.socat_stub()
        result = self.fleet('agent', 'install', FLEET_AGENT_SOCK=str(sock))
        self.assertEqual(result.returncode, 0, result.stderr)
        scheduled = (self.home / 'scheduler.log').read_text()
        self.assertTrue('launchctl bootstrap' in scheduled or 'systemctl --user enable --now fleet-agent.service' in scheduled,
                        scheduled)
        self.assertIn('SSH_AUTH_SOCK=', result.stdout)

    def start_real_agent(self):
        sock = Path(tempfile.mkdtemp(dir='/tmp')) / 'a.sock'
        self.addCleanup(lambda: __import__('shutil').rmtree(sock.parent, ignore_errors=True))
        out = subprocess.run(['ssh-agent', '-a', str(sock)], capture_output=True, text=True, check=True).stdout
        pid = int(out.split('SSH_AGENT_PID=')[1].split(';')[0])
        self.addCleanup(lambda: subprocess.run(['kill', str(pid)]))
        for name in ['agent-signing', 'agent-auth']:
            key = self.home / name
            subprocess.run(['ssh-keygen', '-q', '-t', 'ecdsa', '-b', '256', '-N', '', '-C', f'fleet {name}',
                            '-f', str(key)], check=True)
            subprocess.run(['ssh-add', '-q', str(key)], env=clean_env(SSH_AUTH_SOCK=str(sock)), check=True)
        return sock, (self.home / 'agent-signing.pub').read_text().split()[:2]

    def test_agent_install_wires_git_signing_and_github(self):
        sock, pub = self.start_real_agent()
        ssh = self.home / '.ssh'
        ssh.mkdir(mode=0o700)
        (ssh / 'allowed_signers').write_text('me@example.com ssh-ed25519 AAAAOLDKEY\n')
        self.enroll()
        self.socat_stub()
        env = dict(FLEET_AGENT_SOCK=str(sock))
        result = self.fleet('agent', 'install', **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        fragment = (ssh / 'fleet/gitconfig').read_text()
        # A file path, not key::: git before 2.35 (Ubuntu 22.04 has 2.34) reads key:: as a path.
        self.assertIn(f'signingkey = {ssh}/fleet/agent-signing.pub\n', fragment)
        self.assertEqual((ssh / 'fleet/agent-signing.pub').read_text().split()[:2], pub)
        self.assertIn(f'program = {self.home}/.local/bin/fleet-ssh-keygen\n', fragment)
        self.assertIn('gpgsign = true\n', fragment)
        signers = (ssh / 'fleet/allowed_signers').read_text()
        self.assertIn('me@example.com ssh-ed25519 AAAAOLDKEY\n', signers)
        self.assertIn(f'* {" ".join(pub)}\n', signers)
        config = ssh / 'fleet/config'
        github = subprocess.run(['ssh', '-G', '-F', str(config), 'github.com'], capture_output=True, text=True,
                                check=True).stdout
        self.assertIn(f'identityagent {sock}\n', github)
        self.assertIn('identitiesonly yes\n', github)
        self.assertIn(f'identityfile {ssh}/fleet/agent-auth.pub\n', github)
        other = subprocess.run(['ssh', '-G', '-F', str(config), 'example.com'], capture_output=True, text=True,
                               check=True).stdout
        self.assertNotIn(str(sock), other)
        self.assertEqual(self.fleet('renew', **env).returncode, 0)
        self.assertIn('Host github.com', config.read_text())

        wrapper = self.home / '.local/bin/fleet-ssh-keygen'
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text((ROOT / 'dot_local/bin/executable_fleet-ssh-keygen').read_text())
        wrapper.chmod(0o755)
        repo = self.home / 'repo'
        repo.mkdir()
        genv = clean_env(HOME=str(self.home), SSH_AUTH_SOCK='/nonexistent', FLEET_AGENT_SOCK=str(sock),
                    GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=str(self.home / '.gitconfig'))
        (self.home / '.gitconfig').write_text(f'[user]\n    name = T\n    email = t@example.com\n'
                                              f'[include]\n    path = {ssh}/fleet/gitconfig\n')
        git = lambda *a: subprocess.run(['git', '-C', str(repo), *a], env=genv, capture_output=True, text=True)
        git('init', '-q')
        commit = git('commit', '--allow-empty', '-m', 'signed')
        self.assertEqual(commit.returncode, 0, commit.stderr)
        verify = git('verify-commit', 'HEAD')
        self.assertEqual(verify.returncode, 0, verify.stderr)
        self.assertIn('Good "git" signature', verify.stderr)
        status = lambda: subprocess.run(['bash', str(ROOT / 'dot_local/bin/executable_git-signing-status')],
                                        env=genv, capture_output=True, text=True)
        self.assertEqual(status().stdout.strip(), 'ready: the fleet agent holds the signing key')
        genv['FLEET_AGENT_SOCK'] = str(self.home / 'gone.sock')
        self.assertTrue(status().stdout.startswith('degraded: the fleet agent'))
        genv['FLEET_AGENT_SOCK'] = str(sock)

        self.assertEqual(self.fleet('agent', 'remove', **env).returncode, 0)
        self.assertFalse((ssh / 'fleet/gitconfig').exists())
        self.assertFalse((ssh / 'fleet/allowed_signers').exists())
        self.assertFalse((ssh / 'fleet/agent-auth.pub').exists())
        self.assertFalse((ssh / 'fleet/agent-signing.pub').exists())
        self.assertNotIn('Host github.com', config.read_text())

    def test_agent_install_fails_without_a_signing_key(self):
        self.enroll()
        self.socat_stub()
        result = self.fleet('agent', 'install', FLEET_AGENT_SOCK=str(self.home / 'missing.sock'),
                            FLEET_AGENT_WAIT='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('agent-signing', result.stderr)
        self.assertFalse((self.home / '.ssh/fleet/gitconfig').exists())

    def test_agent_needs_socat(self):
        self.enroll()
        result = self.fleet('agent', FLEET_SOCAT=str(self.home / 'no-socat'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('pylon or socat', result.stderr)

    def test_uninstall_removes_every_fleet_piece(self):
        ssh = self.home / '.ssh'
        ssh.mkdir(mode=0o700)
        (ssh / 'authorized_keys').write_text('ssh-ed25519 AAAAOTHERKEY me@laptop\n')
        sock, _ = self.start_real_agent()
        self.enroll()
        self.socat_stub()
        self.assertEqual(self.fleet('timer', 'install').returncode, 0)
        self.assertEqual(self.fleet('agent', 'install', FLEET_AGENT_SOCK=str(sock)).returncode, 0)
        self.assertEqual(self.fleet('tunnel', 'add', 'bb', '--mode', 'client', '--listen', '127.0.0.1:38900',
                                    '--to', 'h:8461', '--peer', 'p').returncode, 0)
        self.assertIn('BEGIN fleet', (ssh / 'authorized_keys').read_text())
        self.log.unlink()
        result = self.fleet('uninstall', '--yes', FLEET_AGENT_SOCK=str(sock))
        self.assertEqual(result.returncode, 0, result.stderr)
        revoke = [c for c in self.calls() if c[:2] == ['ca', 'revoke']]
        self.assertEqual(len(revoke), 1)
        self.assertIn('--cert', revoke[0])
        for gone in [self.state, self.home / '.config/fleet', ssh / 'fleet']:
            self.assertFalse(gone.exists(), gone)
        self.assertEqual((ssh / 'authorized_keys').read_text(), 'ssh-ed25519 AAAAOTHERKEY me@laptop\n')
        scheduler = (self.home / 'scheduler.log').read_text()
        labels = (['dev.fleet.renew', 'dev.fleet.agent', 'dev.fleet.tunnel.bb', 'dev.fleet.worker']
                  if os.uname().sysname == 'Darwin' else
                  ['disable --now fleet-renew.timer', 'disable --now fleet-agent.service',
                   'disable --now fleet-tunnel-bb.service', 'disable --now fleet-worker.service'])
        for label in labels:
            self.assertIn(label, scheduler)
        for plist in ['dev.fleet.renew', 'dev.fleet.agent', 'dev.fleet.tunnel.bb']:
            self.assertFalse((self.home / f'Library/LaunchAgents/{plist}.plist').exists(), plist)
        self.assertIn('removed', result.stdout)

    def test_uninstall_needs_confirmation_and_can_keep_the_certificate(self):
        self.enroll()
        result = self.fleet('uninstall', stdin='')
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.state / 'node.crt').exists())
        self.log.unlink()
        result = self.fleet('uninstall', '--yes', '--keep-cert')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse([c for c in self.calls() if c[:2] == ['ca', 'revoke']])
        self.assertFalse(self.state.exists())

    def test_uninstall_cleans_leftovers_without_an_enrollment(self):
        (self.home / '.ssh/fleet').mkdir(parents=True)
        (self.home / '.ssh/fleet/config').write_text('Host *\n')
        result = self.fleet('uninstall', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / '.ssh/fleet').exists())
        self.assertNotIn('remove', self.fleet('uninstall', '--bogus').stdout)
        self.assertNotEqual(self.fleet('uninstall', '--bogus').returncode, 0)

    def test_status_reports_missing_enrollment(self):
        result = self.fleet('status')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not enrolled', result.stdout + result.stderr)


class FleetLaptop(FleetBase):
    def init(self, *extra):
        result = self.fleet('init', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                            '--enroll-item', 'op://Vault/Enroll', *extra)
        self.assertEqual(result.returncode, 0, result.stderr)

    def source_repo(self, pushed=True):
        repo = self.home / 'src'
        repo.mkdir()
        git = lambda *a: subprocess.run(['git', '-C', str(repo), *a], check=True, capture_output=True, text=True).stdout
        git('init', '-q')
        git('-c', 'user.name=T', '-c', 'user.email=t@example.com', 'commit', '-q', '--allow-empty', '-m', 'x')
        git('remote', 'add', 'origin', 'git@github.com:owner/dots.git')
        if pushed:
            git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        return repo, git('rev-parse', 'HEAD').strip()

    def test_invite_prints_a_pinned_join_command(self):
        self.init()
        repo, sha = self.source_repo()
        result = self.fleet('invite', 'box', '--san', 'box.example', '--dotfiles', '--no-trust', FLEET_SOURCE=str(repo))
        self.assertEqual(result.returncode, 0, result.stderr)
        line = result.stdout.strip().splitlines()[-1]
        self.assertTrue(line.startswith("bash -c 'exec bash <(curl -fsSL \"$0\") \"$@\"' "))
        self.assertIn(f'https://raw.githubusercontent.com/owner/dots/{sha}/join.sh', line)
        for part in ['--repo owner/dots', f'--ref {sha}', '--name box', '--ca-url https://ca.example',
                     f'--fingerprint {"ab" * 32}', f'--token {TOKEN}', '--dotfiles', '--no-trust']:
            self.assertIn(part, line)
        token = [c for c in self.calls() if c[:2] == ['ca', 'token']][0]
        self.assertEqual(token[token.index('--not-after') + 1], '15m')
        seen = json.loads((self.home / 'token-seen.json').read_text())
        self.assertEqual(seen['sans'], ['box', 'box.example'])
        self.assertFalse(Path(seen['key_path']).exists())
        self.assertIn('unknown option', self.fleet('invite', 'box', '--ephemeral', FLEET_SOURCE=str(repo)).stderr)

    def test_invite_refuses_an_unpushed_commit(self):
        self.init()
        repo, _ = self.source_repo(pushed=False)
        result = self.fleet('invite', 'box', FLEET_SOURCE=str(repo))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('push', result.stderr)
        self.assertFalse([c for c in self.calls() if c[:2] == ['ca', 'token']])

    FAKE_SSH = """#!/bin/sh
# Records each call, answers `ssh -G`, and runs no remote command. The script on stdin decides the answer.
n=$(cat "$HOME/ssh-count" 2>/dev/null || echo 0)
echo $((n + 1)) > "$HOME/ssh-count"
printf '%s\\n' "$@" > "$HOME/ssh-$n.args"
for a in "$@"; do [ "$a" = -G ] && { printf 'hostname 203.0.113.7\\nuser ubuntu\\n'; exit 0; }; done
for a in "$@"; do
    case "$a" in
        new@*) [ -e "$HOME/account" ] || { echo 'new: Permission denied (publickey).' >&2; exit 255; } ;;
        *"| sudo bash") [ ! -e "$HOME/account-fails" ] || exit 1; touch "$HOME/account"; exit 0 ;;
        sudo) [ ! -e "$HOME/sudo-asks" ]; exit ;;
    esac
done
cat > "$HOME/ssh-$n.stdin"
case "$(cat "$HOME/ssh-$n.stdin")" in
    *node.crt*) [ -e "$HOME/enrolled" ] ;;
    *"fleet status"*) printf 'name: box\\nexpires: tomorrow\\n' ;;
    *http_code*) cat "$HOME/probe-code" 2>/dev/null || printf 200 ;;
    *X-BB-Enrollment*) [ ! -e "$HOME/bb-enroll-fails" ] ;;
    *) exit 0 ;;
esac
"""

    FAKE_BB = """#!/bin/sh
echo "$*" >> "$HOME/bb.log"
case "$1 $2" in
    "machine list") [ -e "$HOME/bb-down" ] && exit 1; cat "$HOME/bb-hosts.json" 2>/dev/null || echo '[]' ;;
    "machine create")
        printf 'On macOS or Linux, run:\\ncurl -sSL --fail-with-body -H '"'"'X-BB-Enrollment: SECRETBBTOKEN'"'"' '"'"'%s/install.sh'"'"' | sh\\nThis command expires at 1:08:49 PM.\\nFollowing machine host_test1\\n' "$(cat "$HOME/bb-url" 2>/dev/null || echo https://bb.example)" >&2
        [ -e "$HOME/bb-create-fails" ] && exit 1
        sleep 1; exit 0 ;;
    "machine provider-cli") echo '{"claude-code": {"installed": true, "currentVersion": "2.1.0", "installAction": {"command": "x"}}, "pi": {"installed": false, "currentVersion": null}}' ;;
    "machine rename") [ ! -e "$HOME/bb-rename-fails" ] ;;
    "machine remove"|"machine show") exit 0 ;;
    *) echo "unexpected bb $*" >&2; exit 99 ;;
esac
"""
    FAKE_GH = """#!/bin/sh
echo "$*" >> "$HOME/gh.log"
if [ "$1 $2" = "repo clone" ] && [ -d "$HOME/fleet-config.git" ]; then git clone -q "$HOME/fleet-config.git" "$4"; exit 0; fi
echo "gh: no clone" >&2; exit 1
"""

    def onboard_setup(self, hosts='{\n  "hosts": [\n    {"alias": "old", "hostname": "198.51.100.1", "user": "ubuntu"}\n  ]\n}\n'):
        for name, body in [('ssh', self.FAKE_SSH), ('bb', self.FAKE_BB), ('gh', self.FAKE_GH)]:
            (self.home / 'bin' / name).write_text(body)
            (self.home / 'bin' / name).chmod(0o700)
        self.init()
        repo, sha = self.source_repo()
        config = self.home / 'fleet-config'
        (config / 'broker').mkdir(parents=True)
        self.hosts_file = config / 'broker/ssh-hosts.json'
        self.hosts_file.write_text(hosts)
        self.onboard_env = dict(FLEET_SOURCE=str(repo), FLEET_CONFIG_REPO=str(config), DOTFILES_NAME='Test User',
                                DOTFILES_EMAIL='t@example.com',
                                GIT_AUTHOR_NAME='T', GIT_AUTHOR_EMAIL='t@example.com',
                                GIT_COMMITTER_NAME='T', GIT_COMMITTER_EMAIL='t@example.com')
        return sha

    def ssh_calls(self):
        count = int((self.home / 'ssh-count').read_text()) if (self.home / 'ssh-count').exists() else 0
        return [((self.home / f'ssh-{i}.args').read_text().splitlines(),
                 (self.home / f'ssh-{i}.stdin').read_text() if (self.home / f'ssh-{i}.stdin').exists() else '')
                for i in range(count)]

    def test_onboard_enrolls_installs_the_agent_and_adds_the_ssh_name(self):
        sha = self.onboard_setup()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.ssh_calls()
        join = [stdin for args, stdin in calls if '--token' in stdin]
        self.assertEqual(len(join), 1)
        for part in [f'--ref {sha}', '--name box', '--dotfiles', f'--token {TOKEN}']:
            self.assertIn(part, join[0])
        # The token travels on standard input only. The environment for the dotfiles is not secret.
        self.assertFalse([args for args, _ in calls if TOKEN in ' '.join(args)])
        joined = [args for args, stdin in calls if '--token' in stdin][0]
        self.assertIn("DOTFILES_NAME='Test User'", ' '.join(joined))
        self.assertIn("DOTFILES_EMAIL='t@example.com'", ' '.join(joined))
        self.assertTrue([1 for _, stdin in calls if 'fleet agent install' in stdin])
        hosts = json.loads(self.hosts_file.read_text())['hosts']
        self.assertEqual(hosts[-1], {'alias': 'box', 'hostname': '203.0.113.7', 'user': 'ubuntu', 'host_key_alias': 'box'})
        self.assertEqual([h['alias'] for h in hosts], ['old', 'box'])
        self.assertIn('broker/install.sh', result.stdout)
        seen = json.loads((self.home / 'token-seen.json').read_text())
        self.assertFalse(Path(seen['key_path']).exists())

    def test_onboard_twice_does_not_enroll_or_add_the_name_again(self):
        self.onboard_setup()
        self.assertEqual(self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env).returncode, 0)
        (self.home / 'enrolled').write_text('')
        tokens = len([c for c in self.calls() if c[:2] == ['ca', 'token']])
        before = self.hosts_file.read_text()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len([c for c in self.calls() if c[:2] == ['ca', 'token']]), tokens)
        self.assertEqual(self.hosts_file.read_text(), before)
        self.assertEqual(len(json.loads(before)['hosts']), 2)

    def test_onboard_keeps_the_file_layout_when_it_adds_a_name(self):
        self.onboard_setup()
        self.assertEqual(self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env).returncode, 0)
        lines = self.hosts_file.read_text().splitlines()
        self.assertEqual(lines[:2], ['{', '  "hosts": ['])
        self.assertEqual(lines[2], '    {"alias": "old", "hostname": "198.51.100.1", "user": "ubuntu"},')
        self.assertTrue(lines[3].startswith('    {"alias": "box", '))
        self.assertEqual(lines[-2:], ['  ]', '}'])

    def test_onboard_refuses_a_name_that_clashes_with_another_machine(self):
        self.onboard_setup(hosts='{\n  "hosts": [\n    {"alias": "box", "hostname": "198.51.100.1", "user": "ubuntu"}\n  ]\n}\n')
        before = self.hosts_file.read_text()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('box', result.stderr)
        self.assertEqual(self.hosts_file.read_text(), before)

    def test_onboard_with_a_jump_host_and_no_alias(self):
        self.onboard_setup()
        before = self.hosts_file.read_text()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', '--jump', 'spark-p', '--no-alias', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.hosts_file.read_text(), before)
        self.assertTrue(all('-J' in args and 'spark-p' in args for args, _ in self.ssh_calls() if args[0] != '-G'))

    def test_onboard_writes_a_jump_host_into_the_name(self):
        self.onboard_setup()
        self.assertEqual(self.fleet('onboard', 'ubuntu@box.example', 'box', '--jump', 'old', **self.onboard_env).returncode, 0)
        self.assertEqual(json.loads(self.hosts_file.read_text())['hosts'][-1]['jump'], 'old')

    def test_onboard_refuses_bad_input_before_it_does_anything(self):
        self.onboard_setup()
        for args, message in [(['-oProxyCommand=x', 'box'], 'invalid HOST'), (['ubuntu@box.example', 'bad name'], 'invalid NAME'),
                              (['ubuntu@box.example', 'Box'], '--no-alias'),
                              (['ubuntu@box.example', 'box', '--jump', '-oX'], '--jump')]:
            result = self.fleet('onboard', *args, **self.onboard_env)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn(message, result.stderr, args)
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **dict(self.onboard_env, DOTFILES_NAME='a,b'))
        self.assertIn('DOTFILES_NAME', result.stderr)
        self.assertFalse((self.home / 'ssh-count').exists())
        self.assertFalse([c for c in self.calls() if c[:2] == ['ca', 'token']])

    def test_onboard_sends_no_tailscale_command(self):
        self.onboard_setup()
        self.assertEqual(self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env).returncode, 0)
        self.assertFalse([1 for _, stdin in self.ssh_calls() if 'tailscale' in stdin])

    def bb_calls(self):
        log = self.home / 'bb.log'
        return log.read_text().splitlines() if log.exists() else []

    def bb_tunnel(self):
        tunnels = self.home / '.config/fleet/tunnels'
        tunnels.mkdir(parents=True)
        (self.home / 'bb-url').write_text('http://127.0.0.1:38900')
        (tunnels / 'bb').write_text('mode=client\nlisten=127.0.0.1:38900\nto=203.0.113.9:8461\npeer=fleet-command\nallow=\nvia=\nvia_peer=\n')

    def fleet_config_repo(self):
        """The fleet-config checkout as a git repository with its own bare origin."""
        git = lambda *a, cwd=self.home: subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True, text=True).stdout
        origin = self.home / 'fleet-config.git'
        git('init', '-q', '--bare', '-b', 'main', str(origin))
        config = self.home / 'fleet-config'
        git('-c', 'user.name=T', '-c', 'user.email=t@example.com', '-C', str(config), 'init', '-q', '-b', 'main', cwd=self.home)
        for cmd in (['add', '-A'], ['commit', '-q', '-m', 'seed'], ['remote', 'add', 'origin', str(origin)], ['push', '-q', 'origin', 'main']):
            git('-c', 'user.name=T', '-c', 'user.email=t@example.com', *cmd, cwd=config)
        return config, origin, git

    def test_onboard_commits_and_pushes_the_ssh_name(self):
        self.onboard_setup()
        config, origin, git = self.fleet_config_repo()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', '--no-bb', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git('log', '-1', '--format=%s', cwd=config).strip(), 'Add box to the ssh host list')
        self.assertEqual(git('show', '--stat', '--format=', 'HEAD', cwd=config).split()[0], 'broker/ssh-hosts.json')
        self.assertEqual(git('rev-parse', 'main', cwd=origin).strip(), git('rev-parse', 'HEAD', cwd=config).strip())
        self.assertIn('broker/install.sh', result.stdout)

    def test_onboard_clones_fleet_config_when_it_is_missing(self):
        self.onboard_setup()
        config, _, _ = self.fleet_config_repo()
        shutil.rmtree(config)
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', '--no-bb', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'gh.log').read_text().strip(), f'repo clone owner/fleet-config {config}')
        self.assertEqual(json.loads((config / 'broker/ssh-hosts.json').read_text())['hosts'][-1]['alias'], 'box')

    def test_onboard_skips_the_name_when_fleet_config_cannot_be_cloned(self):
        self.onboard_setup()
        shutil.rmtree(self.hosts_file.parent.parent)
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', '--no-bb', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('skipped', result.stderr)

    def test_onboard_refuses_a_jump_host_that_the_broker_would_reject(self):
        self.onboard_setup()
        before = self.hosts_file.read_text()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', '--jump', 'nowhere', '--no-bb', **self.onboard_env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nowhere', result.stderr)
        self.assertEqual(self.hosts_file.read_text(), before)

    def test_onboard_adds_the_machine_to_bb_through_the_tunnel(self):
        self.onboard_setup()
        self.bb_tunnel()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.ssh_calls()
        tunnel = [stdin for _, stdin in calls if 'tunnel add bb' in stdin]
        self.assertEqual(len(tunnel), 1)
        self.assertIn('fleet tunnel add bb --mode client --listen 127.0.0.1:38900 --to 203.0.113.9:8461 --peer fleet-command', tunnel[0])
        enroll = [stdin for _, stdin in calls if 'X-BB-Enrollment' in stdin]
        self.assertEqual(len(enroll), 1)
        self.assertIn('SECRETBBTOKEN', enroll[0])
        # bb's installer needs node, which pixi puts in ~/.pixi/bin: not on the PATH of a bare `bash -s`.
        self.assertIn('.pixi/bin', enroll[0].split('SECRETBBTOKEN')[0])
        # The enrollment token goes on standard input only, and never to the terminal.
        self.assertFalse([args for args, _ in calls if 'SECRETBBTOKEN' in ' '.join(args)])
        self.assertNotIn('SECRETBBTOKEN', result.stdout + result.stderr)
        bb = self.bb_calls()
        self.assertIn('machine rename host_test1 box', bb)
        self.assertEqual(bb.index('machine create --provider manual') < bb.index('machine rename host_test1 box'), True)
        self.assertFalse([c for c in bb if c.startswith('machine remove')])
        # One line for each agent CLI, not bb's whole status document.
        self.assertIn('claude-code: installed 2.1.0', result.stderr)
        self.assertIn('pi: not installed', result.stderr)
        self.assertNotIn('installAction', result.stdout + result.stderr)

    BB_DOOR = ('--bb-door', '198.51.100.9:8461', '--bb-peer', 'bb-host')

    def test_onboard_sends_bb_through_the_door_it_is_given(self):
        self.onboard_setup()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', *self.BB_DOOR, **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        scripts = [stdin for _, stdin in self.ssh_calls()]
        probe = [x for x in scripts if 'http_code' in x]
        self.assertEqual(len(probe), 1)
        self.assertIn('fleet tunnel add bb --mode client --listen 127.0.0.1:38900 --to 198.51.100.9:8461 --peer bb-host', probe[0])
        self.assertIn(' http://127.0.0.1:38900/ ', probe[0])
        enroll = [x for x in scripts if 'X-BB-Enrollment' in x]
        self.assertEqual(len(enroll), 1)
        self.assertNotIn('https://bb.example/install.sh', enroll[0])

        # Run what the machine gets, with a stub of curl that answers as bb does.
        def run(first_line):
            box = Path(tempfile.mkdtemp(dir=self.home))
            (box / 'reply').write_text(first_line + '\nprintf "%s" "$BB_ENROLLMENT" > "$HOME/ran"\n' + '# filler\n' * 20000)
            (box / '.local/bin').mkdir(parents=True)
            curl = box / '.local/bin/curl'
            curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/curl.args"\ncat "$HOME/reply"\n')
            curl.chmod(0o700)
            done = subprocess.run(['bash', '-s'], input=enroll[0], text=True, capture_output=True, timeout=20,
                                  env={'HOME': str(box), 'PATH': '/usr/bin:/bin'})
            return done, box
        done, box = run("""export BB_ENROLLMENT='{"hostId":"h","serverUrl":"https://bb.example/","credential":"c"}'""")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads((box / 'ran').read_text()),
                         {'hostId': 'h', 'serverUrl': 'http://127.0.0.1:38900', 'credential': 'c'})
        self.assertIn('http://127.0.0.1:38900/install.sh', (box / 'curl.args').read_text().splitlines())
        # A reply of another form would connect the machine to an address that it does not reach.
        done, box = run("""export BB_ENROLLMENT='{"server":"https://bb.example"}'""")
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse((box / 'ran').exists())

    def test_onboard_repairs_a_bb_enrollment_that_was_killed(self):
        self.onboard_setup()
        hosts = self.home / 'bb-hosts.json'
        hosts.write_text(json.dumps([{'id': 'host_old', 'name': 'box', 'status': 'disconnected', 'lastSeenAt': None},
                                     {'id': 'host_y', 'name': 'other', 'status': 'connected', 'lastSeenAt': 5}]))
        ssh = self.home / 'bin/ssh'
        ssh.write_text(self.FAKE_SSH.replace('    *http_code*)', '    *auth.json*) cat "$HOME/old-id" ;;\n    *http_code*)'))
        (self.home / 'old-id').write_text('host_old2\n')
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', *self.BB_DOOR, **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        bb = self.bb_calls()
        self.assertLess(bb.index('machine remove host_old --yes'), bb.index('machine create --provider manual'))
        scripts = [stdin for _, stdin in self.ssh_calls()]
        self.assertTrue([x for x in scripts if '.bb-machines/127.0.0.1-38900/auth.json' in x])
        self.assertTrue([x for x in scripts if '--uninstall --host-id host_old2' in x])
        # The installation of a machine that bb knows under another name stays.
        (self.home / 'old-id').write_text('host_y\n')
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', *self.BB_DOOR, **self.onboard_env)
        self.assert_no_bb_enrollment_after(result, 'already the bb machine other', len(scripts))

    def assert_no_bb_enrollment_after(self, result, message, calls):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertFalse([1 for _, stdin in self.ssh_calls()[calls:] if 'X-BB-Enrollment' in stdin or '--uninstall' in stdin])

    def test_a_stopped_onboard_leaves_no_pending_bb_host(self):
        """The Fleet app stops the whole process group when the user cancels."""
        self.onboard_setup()
        ssh = self.home / 'bin/ssh'
        ssh.write_text(self.FAKE_SSH.replace('[ ! -e "$HOME/bb-enroll-fails" ]', 'touch "$HOME/enrolling"; sleep 30'))
        (self.home / 'tmp').mkdir()
        proc = subprocess.Popen(['bash', str(SCRIPT), 'onboard', 'ubuntu@box.example', 'box', *self.BB_DOOR],
                                env=dict(self.env, TMPDIR=str(self.home / 'tmp'), **self.onboard_env), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            deadline = time.time() + 40
            while not (self.home / 'enrolling').exists() and time.time() < deadline:
                time.sleep(0.1)
            self.assertTrue((self.home / 'enrolling').exists())
            bb = self.home / 'bin/bb'
            bb.write_text(self.FAKE_BB.replace('"machine remove"|', '"machine remove") ls -d "$TMPDIR"/.fleet.* > "$HOME/scratch-left"; exit 0 ;;\n    '))
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        self.assertIn('machine remove host_test1 --yes', self.bb_calls())
        # The removal can take longer than the caller waits, so the tokens are gone before it starts.
        self.assertEqual((self.home / 'scratch-left').read_text(), '')

    def onboard_new(self, *extra, **env):
        return self.fleet('onboard', 'ubuntu@box.example', 'box', '--account', 'new', '--no-bb', *extra,
                          **self.onboard_env, **env)

    def account_scripts(self):
        lines = [args[-1] for args, _ in self.ssh_calls() if args[-1].endswith('| sudo bash')]
        return [base64.b64decode(line.split()[1]).decode() for line in lines]

    def test_onboard_creates_the_account_and_uses_it_from_then_on(self):
        self.enroll()
        self.onboard_setup()
        result = self.onboard_new('--sudo')
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.ssh_calls()
        created = [i for i, (args, _) in enumerate(calls) if args[-1].endswith('| sudo bash')]
        self.assertEqual(len(created), 1)
        self.assertIn('ubuntu@box.example', calls[created[0]][0])
        self.assertFalse([args for args, _ in calls[created[0] + 1:] if 'ubuntu@box.example' in args])
        self.assertTrue([args for args, stdin in calls if '--token' in stdin and 'new@box.example' in args])
        script = self.account_scripts()[0]
        self.assertRegex(script.splitlines()[0], r"^account='new' ca='[a-z0-9-]+ \S+' principal='ryan' sudo=1$")
        # A second run finds that the account works, and does not use the admin's sudo.
        (self.home / 'enrolled').write_text('')
        self.assertEqual(self.onboard_new('--sudo').returncode, 0)
        self.assertEqual(len(self.account_scripts()), 1)

    def test_onboard_stops_when_the_account_cannot_be_made(self):
        self.enroll()
        self.onboard_setup()
        (self.home / 'sudo-asks').write_text('')
        result = self.onboard_new()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('in a terminal', result.stderr)
        (self.home / 'sudo-asks').unlink()
        (self.home / 'account-fails').write_text('')
        result = self.onboard_new()
        self.assertIn('could not create the account new', result.stderr)
        self.assertFalse([1 for _, stdin in self.ssh_calls() if '--token' in stdin])

    def test_a_program_answers_the_password_requests(self):
        self.enroll()
        self.onboard_setup()
        ask = self.home / 'bin/ask'
        ask.write_text('#!/bin/sh\necho "$1" >> "$HOME/asked"\nn=$(wc -l < "$HOME/asked")\n[ ! -e "$HOME/ask-refuses" ] || exit 1\n[ $n -gt 1 ] && echo "right pass" || echo "wrong pass"\n')
        ask.chmod(0o700)
        # sudo reads one line of standard input, and takes only the second password.
        ssh = self.home / 'bin/ssh'
        ssh.write_text(self.FAKE_SSH.replace('        *"| sudo bash")', """        *"sudo -k -S"*)
            IFS= read -r pass; printf '%s\\n' "$pass" > "$HOME/ssh-$n.stdin"; [ "$pass" = "right pass" ] || exit 1
            case "$a" in *base64*) touch "$HOME/account" ;; esac; exit 0 ;;
        *"| sudo bash")"""))
        # The end of the shared connection can hang, so no secret can wait for it.
        ssh.write_text(ssh.read_text().replace('\n', '\ncase "$*" in *"-O exit"*) ls -A "$TMPDIR"/.fleet.*/ > "$HOME/at-exit"; exit ;; esac\n', 1))
        (self.home / 'sudo-asks').write_text('')
        (self.home / 'tmp').mkdir()
        progress = self.home / 'progress'
        env = dict(FLEET_ASKPASS=str(ask), FLEET_PROGRESS=str(progress), TMPDIR=str(self.home / 'tmp'))
        result = self.onboard_new(**env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'asked').read_text().splitlines(), ['sudo password for ubuntu@box.example'] * 2)
        everything = result.stdout + result.stderr + progress.read_text() + ''.join('\n'.join(args) for args, _ in self.ssh_calls())
        self.assertNotIn('right pass', everything)
        self.assertNotIn('wrong pass', everything)
        self.assertEqual([x for x in progress.read_text().splitlines()][:3], ['== ssh ubuntu@box.example', '== account new', '== fleet enrollment'])
        # Only the login that exists now can ask. The new account has no password.
        self.assertTrue(all('BatchMode=yes' in args[1:3] for args, _ in self.ssh_calls() if 'new@box.example' in args))
        self.assertTrue(all('BatchMode=no' in args[1:3] for args, _ in self.ssh_calls() if 'ubuntu@box.example' in args))
        self.assertEqual((self.home / 'at-exit').read_text(), '')
        self.assertFalse(list(self.home.glob('**/.fleet.*')))
        # A refused request stops the run before anything goes to the machine.
        (self.home / 'account').unlink()
        (self.home / 'ask-refuses').write_text('')
        before = len(self.ssh_calls())
        result = self.onboard_new(**env)
        self.assertIn('sudo needs a password', result.stderr)
        self.assertEqual(progress.read_text().splitlines()[-1], 'fleet: stopped: sudo needs a password')
        self.assertFalse([1 for args, stdin in self.ssh_calls()[before:] if '--token' in stdin or 'base64' in args[-1]])

    def test_bootstrap_sends_nothing_of_the_fleet(self):
        self.enroll()
        sha = self.onboard_setup()
        result = self.fleet('bootstrap', 'ubuntu@box.example', '--jump', 'desk', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('not in the fleet', result.stdout)
        scripts = [stdin for _, stdin in self.ssh_calls() if stdin]
        self.assertEqual(len(scripts), 1)
        self.assertIn(f'https://raw.githubusercontent.com/owner/dots/{sha}/bootstrap.sh', scripts[0])
        self.assertIn(f"DOTFILES_REF='{sha}'", scripts[0])
        for word in ('--token', 'enroll', 'ca.example', 'BBTOKEN', 'join.sh'):
            self.assertNotIn(word, scripts[0])
        self.assertEqual(self.bb_calls(), [])
        self.assertTrue(all('-J' in args and 'desk' in args for args, _ in self.ssh_calls()))
        self.assertNotEqual(self.fleet('bootstrap', 'box', '--sudo', **self.onboard_env).returncode, 0)
        self.assertNotEqual(self.fleet('bootstrap', 'box', '--no-bb', **self.onboard_env).returncode, 0)

    def test_no_machine_gets_the_use_of_the_ssh_agent(self):
        """The owner's ssh config can forward the agent to every host. Its root could then log in elsewhere."""
        self.enroll()
        self.onboard_setup()
        runs = [('host-key', 'ubuntu@box.example'), ('bootstrap', 'ubuntu@box.example', '--jump', 'desk'),
                ('bootstrap', 'ubuntu@box.example', '--account', 'new')]
        for run in runs:
            self.assertEqual(self.fleet(*run, **self.onboard_env).returncode, 0)
        (self.home / 'account').unlink()
        self.assertEqual(self.onboard_new().returncode, 0)
        calls = [args for args, _ in self.ssh_calls()]
        self.assertGreater(len(calls), 12)
        for args in calls:
            self.assertIn('-a', args[:args.index('--')], args)
            self.assertIn('-x', args[:args.index('--')], args)

    def test_a_refusal_of_the_jump_host_says_nothing_about_the_key(self):
        self.enroll()
        self.onboard_setup()
        ssh = self.home / 'bin/ssh'
        for who, status, stdout in [('ryan@desk', 1, ''), ('ubuntu@203.0.113.7', 0, 'known\n')]:
            ssh.write_text('#!/bin/sh\nfor a in "$@"; do [ "$a" = -G ] && { printf "hostname 203.0.113.7\\nuser ubuntu\\n"; exit; }; done\n'
                           f'echo "{who}: Permission denied (publickey,password)." >&2; exit 255\n')
            result = self.fleet('host-key', 'ubuntu@box.example', '--jump', 'desk', **self.onboard_env)
            self.assertEqual((result.returncode, result.stdout), (status, stdout), result.stderr)

    def test_the_help_of_bootstrap_names_no_option_of_onboard(self):
        text = self.fleet('--help').stdout
        part = text[text.index('  bootstrap ['):text.index('  login [NAME]')]
        for word in ('--bb-door', 'put that account in'):
            self.assertNotIn(word, part)

    def test_onboard_refuses_bad_account_and_door_options(self):
        self.onboard_setup()
        for extra in (['--account', 'root'], ['--account', "x'y"], ['--account', 'a.b'], ['--sudo'],
                      ['--bb-door', '198.51.100.9:8461'], ['--bb-peer', 'x'], ['--bb-door', 'x', '--bb-peer', 'y']):
            with self.subTest(extra):
                self.assertNotEqual(self.fleet('onboard', 'box.example', 'box', *extra, **self.onboard_env).returncode, 0)
        self.assertEqual(self.ssh_calls(), [])

    def assert_no_bb_enrollment(self, result, message):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertIn('machine remove host_test1 --yes', self.bb_calls())
        self.assertFalse([1 for _, stdin in self.ssh_calls() if 'X-BB-Enrollment' in stdin])
        self.assertNotIn('SECRETBBTOKEN', result.stdout + result.stderr)

    def test_onboard_does_not_enroll_in_bb_when_the_tunnel_does_not_answer(self):
        self.onboard_setup()
        self.bb_tunnel()
        (self.home / 'probe-code').write_text('000')
        self.assert_no_bb_enrollment(self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env), 'through the fleet tunnel')

    def test_onboard_of_an_enrolled_machine_installs_the_timer_again(self):
        self.onboard_setup()
        (self.home / 'enrolled').write_text('')
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', '--no-bb', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len([1 for _, stdin in self.ssh_calls() if 'fleet timer install' in stdin]), 1)
        self.assertFalse([1 for _, stdin in self.ssh_calls() if '--token' in stdin])

    def test_onboard_reports_a_bb_machine_without_its_name(self):
        self.onboard_setup()
        (self.home / 'bb-rename-fails').write_text('')
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bb machine rename host_test1 box', result.stderr)

    def test_onboard_removes_the_pending_bb_machine_when_enrollment_fails(self):
        self.onboard_setup()
        self.bb_tunnel()
        (self.home / 'bb-enroll-fails').write_text('')
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('machine remove host_test1 --yes', self.bb_calls())
        self.assertNotIn('SECRETBBTOKEN', result.stdout + result.stderr)

    def test_onboard_leaves_a_bb_machine_that_exists_alone(self):
        self.onboard_setup()
        self.bb_tunnel()
        (self.home / 'bb-hosts.json').write_text(json.dumps([{'id': 'host_x', 'name': 'box', 'status': 'connected'}]))
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(self.bb_calls()), {'machine list --json'})
        self.assertFalse([1 for _, stdin in self.ssh_calls() if 'tunnel add bb' in stdin])

    def test_onboard_adds_the_machine_to_bb_at_its_own_address(self):
        self.onboard_setup()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        scripts = [stdin for _, stdin in self.ssh_calls()]
        self.assertEqual(len([x for x in scripts if 'http_code' in x and 'https://bb.example/' in x]), 1)
        self.assertFalse([x for x in scripts if 'tunnel add' in x])
        self.assertIn('machine rename host_test1 box', self.bb_calls())

    def test_onboard_does_not_enroll_in_bb_when_the_host_cannot_reach_it(self):
        self.onboard_setup()
        (self.home / 'probe-code').write_text('000')
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assert_no_bb_enrollment(result, 'does not reach bb at https://bb.example')
        self.assertIn('--no-bb', result.stderr)
        for url, message in (('http://127.0.0.1:38900', 'no "bb" tunnel'), ('https://x$(id)', 'no address that fleet can check')):
            (self.home / 'bb-url').write_text(url)
            self.assert_no_bb_enrollment(self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env), message)

    def test_onboard_checks_bb_before_it_touches_the_host(self):
        self.onboard_setup()
        (self.home / 'bb-down').write_text('')
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', **self.onboard_env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bb does not answer', result.stderr)
        self.assertEqual(self.ssh_calls(), [])
        (self.home / 'bb.log').unlink()
        result = self.fleet('onboard', 'ubuntu@box.example', 'box', '--no-bb', **self.onboard_env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.bb_calls(), [])

    def test_login_uses_the_admin_provisioner_without_trust(self):
        self.init('--admin-item', 'op://Vault/Admin')
        result = self.fleet('login', 'laptop-1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('CERT laptop-1', (self.state / 'node.crt').read_text())
        self.assertFalse((self.home / '.ssh/authorized_keys').exists())
        seen = json.loads((self.home / 'token-seen.json').read_text())
        self.assertEqual((seen['key'], seen['password']), ('ADMIN-KEY', 'ADMIN-PASSWORD'))
        self.assertFalse(Path(seen['key_path']).exists())
        token = [c for c in self.calls() if c[:2] == ['ca', 'token']][0]
        self.assertEqual(token[token.index('--provisioner') + 1], 'admin')
        self.assertEqual(self.fleet('login').returncode, 0)

    def test_login_needs_an_admin_item(self):
        self.init()
        result = self.fleet('login', 'laptop-1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--admin-item', result.stderr)

    def test_login_on_a_new_laptop_reads_the_config_from_1password_and_schedules_renewal(self):
        result = self.fleet('login', 'laptop-2')
        self.assertEqual(result.returncode, 0, result.stderr)
        config = (self.home / '.config/fleet/config').read_text()
        for line in ['ca_url=https://ca.example', 'broker_url=https://ca.example:8443', 'admin_item=op://Vault/Admin',
                     'enroll_item=op://Vault/Enroll', 'name=laptop-2']:
            self.assertIn(line + '\n', config)
        token = [c for c in self.calls() if c[:2] == ['ca', 'token']][0]
        self.assertEqual(token[token.index('--provisioner') + 1], 'admin')
        scheduled = (self.home / 'scheduler.log').read_text()
        self.assertTrue('launchctl bootstrap' in scheduled or 'systemctl --user enable --now fleet-renew.timer' in scheduled,
                        scheduled)

    def test_login_keeps_an_existing_config(self):
        self.init('--admin-item', 'op://Vault/Admin', '--broker-url', 'https://other.example:8443')
        self.assertEqual(self.fleet('login', 'laptop-3').returncode, 0)
        self.assertIn('broker_url=https://other.example:8443\n', (self.home / '.config/fleet/config').read_text())

    def test_list_asks_the_broker_with_this_machines_certificate(self):
        self.enroll()
        self.init('--broker-url', 'https://ca.example:8443')
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/curl-args"\nprintf "NAME STATE\\nspark-d active\\n"\n')
        curl.chmod(0o700)
        result = self.fleet('list')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('spark-d active', result.stdout)
        args = (self.home / 'curl-args').read_text().splitlines()
        for flag, value in [('--cert', f'{self.state}/node.crt'), ('--key', f'{self.state}/node.key'),
                            ('--cacert', f'{self.state}/root_ca.crt'), ('-H', 'Accept: text/plain')]:
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertEqual(args[-1], 'https://ca.example:8443/v1/machines')
        self.fleet('list', '--json')
        self.assertIn('Accept: application/json', (self.home / 'curl-args').read_text())
        for flag in ['-a', '--all']:
            self.assertEqual(self.fleet('list', flag).returncode, 0)
            self.assertEqual((self.home / 'curl-args').read_text().splitlines()[-1],
                             'https://ca.example:8443/v1/machines?all=1')
        self.fleet('list', '-a', '--json')
        args = (self.home / 'curl-args').read_text()
        self.assertIn('Accept: application/json', args)
        self.assertIn('/v1/machines?all=1', args)
        self.assertNotEqual(self.fleet('list', '--bogus').returncode, 0)


    def secret_curl(self):
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/curl-args"\n'
                        'case "$*" in *v1/secrets/missing*) exit 22 ;; esac\nprintf "tok-123"\n')
        curl.chmod(0o700)
        self.enroll()
        self.init('--broker-url', 'https://ca.example:8443')

    def test_secret_get_asks_the_broker_for_the_raw_value(self):
        self.secret_curl()
        result = self.fleet('secret', 'get', 'claude-oauth-token')
        self.assertEqual((result.returncode, result.stdout), (0, 'tok-123'), result.stderr)
        args = (self.home / 'curl-args').read_text().splitlines()
        self.assertEqual(args[-1], 'https://ca.example:8443/v1/secrets/claude-oauth-token')
        self.assertIn('Accept: application/octet-stream', args)
        self.assertEqual(args[args.index('--cert') + 1], f'{self.state}/node.crt')
        self.assertNotEqual(self.fleet('secret', 'get', 'missing').returncode, 0)
        for bad in ['../x', 'A', '']:
            (self.home / 'curl-args').unlink(missing_ok=True)
            self.assertNotEqual(self.fleet('secret', 'get', bad).returncode, 0)
            self.assertFalse((self.home / 'curl-args').exists())

    def test_broker_url_defaults_to_the_ca_host(self):
        self.enroll()
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/curl-args"\nprintf ok\n')
        curl.chmod(0o700)
        result = self.fleet('secret', 'get', 'fleet-selftest')
        self.assertEqual((result.returncode, result.stdout), (0, 'ok'), result.stderr)
        self.assertEqual((self.home / 'curl-args').read_text().splitlines()[-1],
                         'https://ca.example:8443/v1/secrets/fleet-selftest')

    def test_secret_env_runs_a_command_without_printing_the_value(self):
        self.secret_curl()
        out = self.home / 'out'
        result = self.fleet('secret', 'env', 'TOKEN=claude-oauth-token', '--', 'sh', '-c', f'printf %s "$TOKEN" > {out}')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out.read_text(), 'tok-123')
        self.assertNotIn('tok-123', result.stdout + result.stderr)
        self.assertNotEqual(self.fleet('secret', 'env', 'TOKEN=missing', '--', 'true').returncode, 0)
        self.assertNotEqual(self.fleet('secret', 'env', 'bad-var=x', '--', 'true').returncode, 0)

    REF = 'op://Fleet/NGC NIM Operations PAT/credential'
    ENCODED = 'op%3A%2F%2FFleet%2FNGC%20NIM%20Operations%20PAT%2Fcredential'

    def secrets_socket(self):
        # A bound socket with no server: the curl stub plays pylon, so only the path must be a socket.
        import socket as socketlib
        path = self.home / '.ssh/fleet/secrets.sock'
        path.parent.mkdir(parents=True, exist_ok=True)
        sock = socketlib.socket(socketlib.AF_UNIX)
        sock.bind(str(path))
        self.addCleanup(sock.close)
        return path

    def ref_curl(self):
        # The curl stub answers as pylon for --unix-socket when $PYLON_UP is set, and as the broker otherwise.
        self.secret_curl()
        curl = self.home / 'bin/curl'
        curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$HOME/curl-args"; echo == >> "$HOME/curl-args"\n'
                        'case "$*" in *--unix-socket*) [ -n "$PYLON_UP" ] || exit 7; printf pylon-val; exit 0 ;; esac\n'
                        'printf broker-val\n')
        (self.home / 'curl-args').unlink(missing_ok=True)

    def curl_calls(self):
        return [c.strip().splitlines() for c in (self.home / 'curl-args').read_text().split('==') if c.strip()]

    def test_secret_get_by_reference_asks_pylon_first(self):
        self.ref_curl()
        sock = self.secrets_socket()
        result = self.fleet('secret', 'get', self.REF, PYLON_UP='1', FLEET_SECRETS_SOCK=str(sock))
        self.assertEqual((result.returncode, result.stdout), (0, 'pylon-val'), result.stderr)
        (call,) = self.curl_calls()
        self.assertEqual(call[call.index('--unix-socket') + 1], str(sock))
        self.assertEqual(call[-1], f'http://pylon/v1/secrets?ref={self.ENCODED}')

    def test_secret_get_by_reference_falls_back_to_the_broker(self):
        self.ref_curl()
        sock = self.secrets_socket()
        result = self.fleet('secret', 'get', self.REF, FLEET_SECRETS_SOCK=str(sock))
        self.assertEqual((result.returncode, result.stdout), (0, 'broker-val'), result.stderr)
        pylon, broker = self.curl_calls()
        self.assertEqual(broker[-1], f'https://ca.example:8443/v1/secrets?ref={self.ENCODED}')
        self.assertEqual(broker[broker.index('--cert') + 1], f'{self.state}/node.crt')
        (self.home / 'curl-args').unlink()
        result = self.fleet('secret', 'get', self.REF, FLEET_SECRETS_SOCK=str(self.home / 'none.sock'))
        self.assertEqual(result.stdout, 'broker-val')
        self.assertEqual(len(self.curl_calls()), 1)

    def test_secret_env_takes_references(self):
        self.ref_curl()
        out = self.home / 'out'
        result = self.fleet('secret', 'env', f'NGC_API_KEY={self.REF}', 'TOKEN=claude-oauth-token', '--',
                            'sh', '-c', f'printf "%s|%s" "$NGC_API_KEY" "$TOKEN" > {out}')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out.read_text(), 'broker-val|broker-val')

    def test_invalid_references_are_refused_before_any_request(self):
        self.ref_curl()
        for bad in ['op://Fleet/x', 'op://Fleet/a/b/c/d', 'op://Fleet/a?b/c', 'op://Fleet/a/b;rm', 'op:/Fleet/a/b']:
            self.assertNotEqual(self.fleet('secret', 'get', bad).returncode, 0, bad)
        self.assertFalse((self.home / 'curl-args').exists())

    def test_secret_flush_asks_pylon(self):
        self.ref_curl()
        sock = self.secrets_socket()
        result = self.fleet('secret', 'flush', PYLON_UP='1', FLEET_SECRETS_SOCK=str(sock))
        self.assertEqual(result.returncode, 0, result.stderr)
        (call,) = self.curl_calls()
        self.assertIn('POST', call)
        self.assertEqual(call[-1], 'http://pylon/v1/flush')
        self.assertNotEqual(self.fleet('secret', 'flush', FLEET_SECRETS_SOCK=str(self.home / 'none.sock')).returncode, 0)

    def test_agent_turns_on_the_secrets_socket_when_pylon_has_it(self):
        self.enroll()
        pylon = self.home / 'bin/pylon'
        pylon.write_text('#!/bin/sh\nif [ "$2" = --help ]; then echo "      --secrets-socket <PATH>"; exit 0; fi\n'
                         'printf "%s\\n" "$@" > "$HOME/pylon-args"\n')
        pylon.chmod(0o700)
        result = self.fleet('agent', FLEET_PYLON=str(pylon), FLEET_AGENT_SOCK=str(self.home / 'a.sock'),
                            FLEET_SECRETS_SOCK=str(self.home / 's.sock'))
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.home / 'pylon-args').read_text().splitlines()
        self.assertEqual(args[args.index('--secrets-socket') + 1], str(self.home / 's.sock'))
        self.assertEqual(args[args.index('--broker-url') + 1], 'https://ca.example:8443')

    def test_claude_launcher_supplies_the_oauth_token(self):
        self.secret_curl()
        claude = self.home / 'bin/claude'
        claude.write_text('#!/bin/sh\nprintf "%s %s" "$CLAUDE_CODE_OAUTH_TOKEN" "$*" > "$HOME/claude-run"\n')
        claude.chmod(0o700)
        result = self.fleet('claude', '--version')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'claude-run').read_text(), 'tok-123 --version')
        self.assertTrue((self.home / 'curl-args').read_text().splitlines()[-1].endswith('/v1/secrets/claude-oauth-token'))


    def test_codex_launcher_supplies_the_access_token(self):
        self.secret_curl()
        codex = self.home / 'bin/codex'
        codex.write_text('#!/bin/sh\nprintf "%s %s" "$CODEX_ACCESS_TOKEN" "$*" > "$HOME/codex-run"\n')
        codex.chmod(0o700)
        result = self.fleet('codex', 'exec', 'hi')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'codex-run').read_text(), 'tok-123 exec hi')
        self.assertTrue((self.home / 'curl-args').read_text().splitlines()[-1].endswith('/v1/secrets/codex-access-token'))


class FleetEphSocket(FleetBase):
    # Task 032 part 1d. In a task of an ephemeral worker, pylon sets FLEET_EPH_SOCKET and holds the
    # identity in memory; there are no enrollment files. A real unix-socket HTTP server plays pylon,
    # and the real curl talks to it. curl to anything else, and op, record the call and fail.
    NAME = 'claude-oauth-token'
    REF = 'op://Fleet/NGC NIM Operations PAT/credential'
    ENCODED = 'op%3A%2F%2FFleet%2FNGC%20NIM%20Operations%20PAT%2Fcredential'

    def setUp(self):
        super().setUp()
        import http.server
        import socketserver
        real_curl = shutil.which('curl')
        self.assertIsNotNone(real_curl)
        self.sock = self.home / 'eph.sock'
        self.forbidden = self.home / 'forbidden.log'
        bin_dir = self.home / 'bin'
        (bin_dir / 'curl').write_text(
            '#!/bin/sh\nprev=\nfor a in "$@"; do\n'
            '  if [ "$prev" = --unix-socket ] && [ "$a" = "$EPH_TEST_SOCK" ]; then exec ' + real_curl + ' "$@"; fi\n'
            '  prev=$a\ndone\nprintf "curl %s\\n" "$*" >> "$HOME/forbidden.log"\nexit 97\n')
        (bin_dir / 'op').write_text('#!/bin/sh\nprintf "op %s\\n" "$*" >> "$HOME/forbidden.log"\nexit 97\n')
        for name in ('curl', 'op'):
            (bin_dir / name).chmod(0o700)
        self.answers = {}
        self.requests = []
        test = self

        class Pylon(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                test.requests.append(self.path)
                status, body = test.answers.get(self.path, (404, b'Not Found\n'))
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

            def get_request(self):
                conn, _ = self.socket.accept()
                return conn, ('pylon', 0)

        server = Server(str(self.sock), Pylon)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def eph(self, *args):
        return self.fleet(*args, FLEET_EPH_SOCKET=str(self.sock), EPH_TEST_SOCK=str(self.sock))

    def assert_socket_only(self):
        self.assertFalse(self.forbidden.exists(), self.forbidden.read_text() if self.forbidden.exists() else '')
        self.assertFalse(self.state.exists())
        self.assertFalse((self.home / '.config/fleet').exists())

    def test_a_named_secret_comes_from_the_socket(self):
        self.answers[f'/v1/secrets/{self.NAME}'] = (200, b'eph-token-1\n')
        result = self.eph('secret', 'get', self.NAME)
        self.assertEqual((result.returncode, result.stdout), (0, 'eph-token-1\n'), result.stderr)
        self.assertEqual(self.requests, [f'/v1/secrets/{self.NAME}'])
        self.assert_socket_only()

    def test_a_reference_comes_from_the_socket(self):
        self.answers[f'/v1/secrets?ref={self.ENCODED}'] = (200, b'ngc-value')
        result = self.eph('secret', 'get', self.REF)
        self.assertEqual((result.returncode, result.stdout), (0, 'ngc-value'), result.stderr)
        self.assertEqual(self.requests, [f'/v1/secrets?ref={self.ENCODED}'])
        self.assert_socket_only()

    def test_claude_and_codex_start_with_only_the_socket(self):
        self.answers['/v1/secrets/claude-oauth-token'] = (200, b'claude-tok')
        self.answers['/v1/secrets/codex-access-token'] = (200, b'codex-tok')
        for tool, var, args in [('claude', 'CLAUDE_CODE_OAUTH_TOKEN', ('--version',)),
                                ('codex', 'CODEX_ACCESS_TOKEN', ('exec', 'hi'))]:
            launcher = self.home / 'bin' / tool
            launcher.write_text(f'#!/bin/sh\nprintf "%s %s" "${var}" "$*" > "$HOME/{tool}-run"\n')
            launcher.chmod(0o700)
            result = self.eph(tool, *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.home / f'{tool}-run').read_text(), f'{tool}-tok {" ".join(args)}')
        self.assertEqual(self.requests, ['/v1/secrets/claude-oauth-token', '/v1/secrets/codex-access-token'])
        self.assert_socket_only()

    def test_a_refusal_is_final(self):
        claude = self.home / 'bin/claude'
        claude.write_text('#!/bin/sh\ntouch "$HOME/claude-ran"\n')
        claude.chmod(0o700)
        for status, word in [(403, 'refused'), (404, 'no secret')]:
            for args, path in [(('secret', 'get', self.NAME), f'/v1/secrets/{self.NAME}'),
                               (('secret', 'get', self.REF), f'/v1/secrets?ref={self.ENCODED}'),
                               (('claude',), f'/v1/secrets/{self.NAME}')]:
                self.requests.clear()
                self.answers[path] = (status, b'Forbidden\n' if status == 403 else b'Not Found\n')
                result = self.eph(*args)
                self.assertNotEqual(result.returncode, 0, args)
                self.assertEqual(result.stdout, '')
                self.assertIn(word, result.stderr)
                self.assertIn(str(status), result.stderr)
                self.assertEqual(self.requests, [path], 'one request, no retry')
        self.assertFalse((self.home / 'claude-ran').exists())
        self.assert_socket_only()

    def test_bad_input_and_a_missing_socket_make_no_request(self):
        for bad in ['Bad_Name', '-x', 'op://Fleet/x', 'op://Fleet/a?b/c']:
            self.assertNotEqual(self.eph('secret', 'get', bad).returncode, 0, bad)
        result = self.fleet('secret', 'get', self.NAME, FLEET_EPH_SOCKET=str(self.home / 'missing.sock'),
                            EPH_TEST_SOCK=str(self.sock))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing.sock', result.stderr)
        self.assertEqual(self.requests, [])
        self.assert_socket_only()

    def test_an_empty_variable_is_refused_without_another_source(self):
        result = self.fleet('secret', 'get', self.NAME, FLEET_EPH_SOCKET='', EPH_TEST_SOCK=str(self.sock))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('FLEET_EPH_SOCKET', result.stderr)
        self.assertNotIn('not enrolled', result.stderr)
        self.assertEqual(self.requests, [])
        self.assert_socket_only()

    def test_another_status_is_an_error(self):
        self.answers[f'/v1/secrets/{self.NAME}'] = (503, b'unavailable\n')
        result = self.eph('secret', 'get', self.NAME)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('503', result.stderr)
        self.assertNotIn('unavailable', result.stderr)
        self.assertEqual(self.requests, [f'/v1/secrets/{self.NAME}'])
        self.assert_socket_only()

    def test_without_the_variable_the_socket_is_not_used(self):
        self.answers[f'/v1/secrets/{self.NAME}'] = (200, b'eph-token-1')
        result = self.fleet('secret', 'get', self.NAME, EPH_TEST_SOCK=str(self.sock))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not enrolled', result.stderr)
        self.assertEqual(self.requests, [])


class FleetEphemeral(FleetBase):
    def test_ephemeral_is_refused(self):
        result = self.fleet('ephemeral', 'pod-1', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32, stdin=TOKEN + '\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fleet ephemeral is off', result.stderr)
        self.assertEqual(self.calls(), [])


class FleetKill(FleetBase):
    # The broker answers from machines.json. `step ca revoke SERIAL` removes the serial there, and the
    # first renewal in renewals.json, if any, adds a new one, as a machine that renews at that moment.
    CURL = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
home = Path(os.environ['HOME'])
assert sys.argv[-1].endswith('/v1/machines?all=1'), sys.argv
if (home / 'broker-down').exists(): sys.exit(22)
print((home / 'machines.json').read_text())
'''
    REVOKE = r'''
if a[:2] == ['ca', 'revoke']:
    home = Path(os.environ['HOME'])
    if (home / 'revoke-fails').exists(): sys.exit(1)
    data = json.loads((home / 'machines.json').read_text())
    renewals = json.loads((home / 'renewals.json').read_text()) if (home / 'renewals.json').exists() else []
    for m in data['machines']:
        if a[2] in m['certificates']:
            m['certificates'].remove(a[2])
            if renewals: m['certificates'].append(renewals.pop(0))
    (home / 'machines.json').write_text(json.dumps(data))
    (home / 'renewals.json').write_text(json.dumps(renewals))
'''
    BB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
home, a = Path(os.environ['HOME']), sys.argv[1:]
with open(home / 'bb.log', 'a') as f: f.write(' '.join(a) + '\n')
hosts = json.loads((home / 'bb-hosts.json').read_text())
if a[:2] == ['machine', 'list']:
    print(json.dumps(hosts))
elif a[:2] == ['machine', 'remove']:
    stuck = (home / 'bb-stuck').read_text() if (home / 'bb-stuck').exists() else ''
    if stuck == 'connected' or stuck == 'cleanup' and '--force' not in a: sys.exit(1)
    if (home / 'bb-warns').exists(): print('warning: one access is not revoked', file=sys.stderr)
    if stuck != 'slow': (home / 'bb-hosts.json').write_text(json.dumps([h for h in hosts if h['id'] != a[2]]))
'''

    def setUp(self):
        super().setUp()
        self.fleet('init', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32, '--enroll-item', 'op://Vault/Enroll')
        self.enroll()
        self.log.unlink()
        (self.home / 'bin/step').write_text(STEP_STUB + self.REVOKE)
        for name, body in (('curl', self.CURL), ('bb', self.BB), ('sleep', '#!/bin/sh\n')):
            (self.home / 'bin' / name).write_text(body)
            (self.home / 'bin' / name).chmod(0o700)
        self.write('machines.json', {'machines': [{'name': 'box', 'certificates': ['11', '12']},
                                                  {'name': 'other', 'certificates': ['21']}]})
        self.write('bb-hosts.json', [{'id': 'host_a', 'name': 'box'}, {'id': 'host_b', 'name': 'other'}])
        self.env['FLEET_KILL_WAIT'] = '0'

    def write(self, name, value):
        (self.home / name).write_text(json.dumps(value))

    def read(self, name):
        return json.loads((self.home / name).read_text())

    def revoked(self):
        return [c[2] for c in self.calls() if c[:2] == ['ca', 'revoke']]

    def test_kill_revokes_every_certificate_and_removes_the_bb_machine(self):
        result = self.fleet('kill', 'box', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.revoked(), ['11', '12'])
        self.assertEqual(self.read('machines.json')['machines'][1]['certificates'], ['21'])
        self.assertEqual([h['id'] for h in self.read('bb-hosts.json')], ['host_b'])
        self.assertNotIn(TOKEN, result.stdout + result.stderr)
        for left in ('SSH certificates', 'Tailscale', 'Claude', 'secret'):
            self.assertIn(left, result.stdout)

    def test_kill_follows_a_machine_that_renews_meanwhile(self):
        # The last one is revoked in the last pass, which must read the list once more.
        self.write('renewals.json', ['13', '14', '15', '16', '17', '18'])
        result = self.fleet('kill', 'box', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.revoked(), [str(n) for n in range(11, 19)])

    def test_kill_shows_what_bb_could_not_revoke(self):
        (self.home / 'bb-warns').write_text('')
        result = self.fleet('kill', 'box', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('bb: warning: one access is not revoked', result.stderr)

    def test_kill_removes_from_bb_even_when_a_revocation_fails(self):
        (self.home / 'revoke-fails').write_text('')
        result = self.fleet('kill', 'box', '--yes')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('still has live certificates: 11 12', result.stderr)
        self.assertIn('not fully cut off', result.stderr)
        self.assertEqual([h['id'] for h in self.read('bb-hosts.json')], ['host_b'])

    def test_kill_skips_a_bb_cleanup_that_failed(self):
        (self.home / 'bb-stuck').write_text('cleanup')
        self.assertEqual(self.fleet('kill', 'box', '--yes').returncode, 0)
        self.assertEqual([h['id'] for h in self.read('bb-hosts.json')], ['host_b'])

    def test_kill_reports_a_machine_that_bb_still_lists(self):
        # bb answers a slow removal with success, and ends the machine's key only when it is done.
        for stuck in ('connected', 'slow'):
            with self.subTest(stuck):
                (self.home / 'bb-stuck').write_text(stuck)
                result = self.fleet('kill', 'box', '--yes')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('its key can still work', result.stderr)

    def test_kill_asks_first(self):
        for answer in ('', 'n\n'):
            result = self.fleet('kill', 'box', stdin=answer)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('revoke 2 live certificates', result.stderr)
        self.assertEqual(self.revoked(), [])
        self.assertEqual(self.fleet('kill', 'box', stdin='y\n').returncode, 0)

    def test_kill_refuses_this_machine_and_unknown_names(self):
        for args, message in ((['node-1.fleet'], 'fleet uninstall'), (['bxo'], 'neither the broker nor bb shows'),
                              ([], 'usage'), (['box', 'other'], 'usage'), (['--all'], 'usage')):
            result = self.fleet('kill', *args, *(['--yes'] if args else []))
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn(message, result.stderr)
        self.assertEqual(self.revoked(), [])

    def test_kill_removes_a_machine_that_only_bb_still_knows(self):
        self.write('bb-hosts.json', [{'id': 'host_z', 'name': 'oldbox'}])
        result = self.fleet('kill', 'oldbox', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read('bb-hosts.json'), [])

    def test_kill_removes_from_bb_without_the_broker_or_1password(self):
        def old_broker(): self.write('machines.json', {'machines': [{'name': 'box', 'serial_decimal': '12'}]})
        def broker_down(): (self.home / 'broker-down').write_text('')
        def no_1password():
            (self.home / 'broker-down').unlink()
            self.write('machines.json', {'machines': [{'name': 'box', 'certificates': ['11']}]})
            (self.home / 'bin/op').write_text('#!/bin/sh\nexit 1\n')
        for breaks, message in ((old_broker, 'deploy the current fleet-config broker'), (broker_down, 'the broker refused'),
                                (no_1password, 'from 1Password')):
            with self.subTest(breaks.__name__):
                self.write('bb-hosts.json', [{'id': 'host_a', 'name': 'box'}])
                breaks()
                result = self.fleet('kill', 'box', '--yes')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertIn('not fully cut off', result.stderr)
                self.assertIn('Tailscale', result.stdout)
                self.assertEqual(self.read('bb-hosts.json'), [])
        self.assertEqual(self.revoked(), [])

    def test_kill_leaves_no_provisioner_key_behind(self):
        self.assertEqual(self.fleet('kill', 'box', '--yes', TMPDIR=str(self.home / 'run')).returncode, 0)
        self.assertEqual([p.name for p in (self.home / 'run').iterdir() if p.name.startswith('.fleet')], [])

    def test_kill_shows_the_bb_names_when_none_matches(self):
        self.write('bb-hosts.json', [{'id': 'host_b', 'name': 'ip-10-0-0-7'}])
        result = self.fleet('kill', 'box', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('the machines are: ip-10-0-0-7', result.stdout)


@unittest.skipUnless(Path('/usr/sbin/sshd').exists(), 'needs sshd')
class OnboardHostKey(FleetBase):
    """fleet onboard against a real sshd on loopback. Its forced command is a stub: nothing that onboard
    sends runs on this host."""
    FORCED = r'''#!/bin/sh
input=$(cat)
printf '%s\n' "$input" >> "{home}/received"
case "$input" in *node.crt*) exit 0 ;; *"fleet status"*) echo "name: box" ;; esac
exit 0
'''

    def setUp(self):
        super().setUp()
        self.fleet('init', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32, '--enroll-item', 'op://Vault/Enroll')
        for key in ('host', 'host2', 'user'):
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.home / key)], check=True)
        forced = self.home / 'forced'
        forced.write_text(self.FORCED.format(home=self.home))
        forced.chmod(0o700)
        shutil.copy(self.home / 'user.pub', self.home / 'authorized')
        self.port = free_port()
        self.known = self.home / 'known_hosts'
        (self.home / 'ssh_config').write_text(
            f'Host box.example\n  HostName 127.0.0.1\n  Port {self.port}\n  IdentityFile {self.home}/user\n'
            f'  IdentitiesOnly yes\n  UserKnownHostsFile {self.known}\n  StrictHostKeyChecking accept-new\n')
        ssh = self.home / 'bin/ssh'
        ssh.write_text(f'#!/bin/sh\nexec {shutil.which("ssh")} -F "{self.home}/ssh_config" "$@"\n')
        ssh.chmod(0o700)
        self.sshd('host')

    def sshd(self, key):
        config = self.home / 'sshd_config'
        config.write_text(f'Port {self.port}\nListenAddress 127.0.0.1\nHostKey {self.home}/{key}\nPidFile none\n'
                          f'AuthorizedKeysFile {self.home}/authorized\nStrictModes no\nUsePAM no\n'
                          f'PasswordAuthentication no\nForceCommand {self.home}/forced\n')
        proc = subprocess.Popen(['/usr/sbin/sshd', '-D', '-e', '-f', str(config)], stderr=subprocess.DEVNULL)
        def stop():
            proc.terminate()
            proc.wait(timeout=10)
        self.addCleanup(stop)
        self.stop = stop
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(('127.0.0.1', self.port)) == 0:
                    return
            time.sleep(0.05)
        self.fail('sshd did not start')

    def fingerprint(self, key='host'):
        return subprocess.run(['ssh-keygen', '-lf', str(self.home / f'{key}.pub')], check=True, capture_output=True,
                              text=True).stdout.split()[1]

    def onboard(self, *extra, **kwargs):
        return self.fleet('onboard', 'box.example', 'box', '--no-bb', '--no-alias', *extra, DOTFILES_NAME='T',
                          DOTFILES_EMAIL='t@example.com', **kwargs)

    def test_an_unknown_key_without_a_terminal_is_shown_and_refused(self):
        result = self.onboard(stdin='yes\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(self.fingerprint(), result.stderr)
        self.assertIn('--host-key', result.stderr)
        self.assertFalse((self.home / 'received').exists())
        self.assertFalse(self.known.exists())

    def test_a_matching_fingerprint_is_accepted_and_kept(self):
        self.known.write_text('other.example ssh-ed25519 AAAA')
        result = self.onboard('--host-key', self.fingerprint())
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.known.read_text().splitlines()
        self.assertEqual(lines[0], 'other.example ssh-ed25519 AAAA')
        self.assertIn(f'[127.0.0.1]:{self.port} ssh-ed25519', lines[1])
        self.assertEqual(self.onboard().returncode, 0)
        self.assertEqual(self.known.read_text().splitlines(), lines)

    def test_a_host_that_keeps_no_known_hosts_file_can_be_onboarded(self):
        # Brev writes this for its hosts.
        config = self.home / 'ssh_config'
        text = config.read_text()
        for value in ('/dev/null', 'none'):
            with self.subTest(value):
                shutil.rmtree(self.home / '.ssh', ignore_errors=True)
                config.write_text(text.replace(str(self.known), value).replace('accept-new', 'no'))
                self.assertNotEqual(self.onboard().returncode, 0)
                self.assertEqual(self.onboard('--host-key', self.fingerprint()).returncode, 0)
                self.assertEqual(self.onboard().returncode, 0)

    def test_another_fingerprint_is_refused(self):
        result = self.onboard('--host-key', self.fingerprint('host2'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(self.fingerprint(), result.stderr)
        self.assertFalse((self.home / 'received').exists())
        self.assertFalse(self.known.exists())
        self.assertIn('invalid --host-key', self.onboard('--host-key', 'MD5:aa').stderr)

    def test_a_changed_key_is_refused_even_with_its_fingerprint(self):
        self.assertEqual(self.onboard('--host-key', self.fingerprint()).returncode, 0)
        (self.home / 'received').unlink()
        self.stop()
        self.sshd('host2')
        result = self.onboard('--host-key', self.fingerprint('host2'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('changed', result.stderr)
        self.assertFalse((self.home / 'received').exists())

    def test_host_key_reports_the_key_and_sends_nothing(self):
        result = self.fleet('host-key', 'box.example')
        self.assertEqual((result.returncode, result.stdout.strip()), (0, self.fingerprint()), result.stderr)
        self.assertFalse(self.known.exists())
        self.assertFalse((self.home / 'received').exists())
        self.assertEqual(self.onboard('--host-key', result.stdout.strip()).returncode, 0)
        self.assertEqual(self.fleet('host-key', 'box.example').stdout.strip(), 'known')
        self.stop()
        self.sshd('host2')
        result = self.fleet('host-key', 'box.example')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('changed', result.stderr)

    def test_a_yes_at_the_terminal_accepts_the_key(self):
        import pty
        for answer, code in ((b'no\n', 1), (b'yes\n', 0)):
            with self.subTest(answer):
                ours, theirs = pty.openpty()
                os.write(ours, answer)
                result = subprocess.run(['bash', str(SCRIPT), 'onboard', 'box.example', 'box', '--no-bb', '--no-alias'],
                                        stdin=theirs, capture_output=True, text=True, timeout=60,
                                        env=dict(self.env, DOTFILES_NAME='T', DOTFILES_EMAIL='t@example.com'))
                os.close(ours)
                os.close(theirs)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(self.fingerprint(), result.stderr)
                self.assertEqual((self.home / 'received').exists(), code == 0)


ACCOUNT_IMAGE = os.environ.get('FLEET_ACCOUNT_IMAGE')


@unittest.skipUnless(ACCOUNT_IMAGE and shutil.which('docker') and sys.platform == 'linux',
                     'set FLEET_ACCOUNT_IMAGE to an image with sshd and sudo; needs docker on Linux')
class OnboardAccount(FleetBase):
    """The account script of fleet onboard, as root in a container, and logins with SSH certificates."""

    def setUp(self):
        super().setUp()
        self.box = f'fleet-account-test-{os.getpid()}-{free_port()}'
        subprocess.run(['docker', 'run', '-d', '--rm', '--name', self.box, ACCOUNT_IMAGE, 'sleep', '300'], check=True,
                       capture_output=True, timeout=60)
        self.addCleanup(subprocess.run, ['docker', 'rm', '-f', self.box], capture_output=True, timeout=60)
        for key in ('ca', 'user'):
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', '', '-f', str(self.home / key)], check=True)
        # An admin whose home is not in /home, as on a machine that mounts network homes there.
        self.root('mkdir -p /localhome && useradd -m -b /localhome admin && groupadd -f docker && chmod 555 /home')

    def root(self, script, check=True):
        result = subprocess.run(['docker', 'exec', '-i', self.box, 'bash', '-s'], input=script, text=True,
                                capture_output=True, timeout=60)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def create(self, account='new', sudo=0, admin='admin'):
        source = SCRIPT.read_text()
        body = source.split("ACCOUNT_SCRIPT <<'EOF' || true\n", 1)[1].split('\nEOF\n', 1)[0]
        ca = ' '.join((self.home / 'ca.pub').read_text().split()[:2])
        return self.root(f"export SUDO_USER={admin}\naccount='{account}' ca='{ca}' principal='me' sudo={sudo}\n{body}\n", check=False)

    def login(self, principal):
        subprocess.run(['ssh-keygen', '-q', '-s', str(self.home / 'ca'), '-I', 't', '-n', principal, '-V', '+5m',
                        str(self.home / 'user.pub')], check=True, capture_output=True)
        address = subprocess.run(['docker', 'inspect', '-f', '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}', self.box],
                                 check=True, capture_output=True, text=True).stdout.strip()
        self.root('mkdir -p /run/sshd; ssh-keygen -A >/dev/null; pgrep -x sshd >/dev/null || /usr/sbin/sshd -o UsePAM=yes')
        return subprocess.run(['ssh', '-F', '/dev/null', '-i', str(self.home / 'user'), '-o', 'IdentityAgent=none', '-o', 'BatchMode=yes',
                               '-o', f'CertificateFile={self.home}/user-cert.pub', '-o', 'StrictHostKeyChecking=no',
                               '-o', 'UserKnownHostsFile=/dev/null', f'new@{address}', 'id -un; pwd; id -nG; sudo -n id -un'],
                              capture_output=True, text=True, timeout=30)

    def test_the_account_accepts_fleet_logins_only(self):
        result = self.create()
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.login('me').stdout.split('\n')
        self.assertEqual(lines[:4], ['new', '/localhome/new', 'new', ''], 'no docker group and no sudo')
        self.assertIn('Permission denied', self.login('someone-else').stderr)
        self.assertEqual(self.root('getent shadow new | cut -d: -f2; stat -c %a ~new ~new/.ssh ~new/.ssh/authorized_keys').stdout.split(),
                         ['*', '700', '700', '600'])
        # A second run with sudo adds only that.
        before = self.root('cat ~new/.ssh/authorized_keys').stdout
        self.assertEqual(self.create(sudo=1).returncode, 0)
        self.assertEqual(self.root('cat ~new/.ssh/authorized_keys').stdout, before)
        self.assertEqual(self.login('me').stdout.split('\n')[2:4], ['new docker', 'root'])

    def test_bootstrap_with_passwords_only(self):
        """The machine lets the admin in with a password, and its sudo asks for the same one."""
        self.enroll()
        address = self.login('me').args[-2].split('@')[1]
        self.root("echo 'admin:pass word' | chpasswd; echo 'admin ALL=(ALL:ALL) ALL' > /etc/sudoers.d/admin; "
                  "printf '#!/bin/sh\\necho \"echo ran as \\$(id -un) ref \\$DOTFILES_REF >&2\" > \"$3\"\\n' > /usr/bin/curl; chmod 755 /usr/bin/curl")
        for name, body in {
            'ssh': f'#!/bin/sh\nexec /usr/bin/ssh -F "$HOME/ssh_config" "$@"\n',
            'ask': '#!/bin/sh\necho "$1" >> "$HOME/asked"\n[ "$(wc -l < "$HOME/asked")" -gt 1 ] && echo "pass word" || echo wrong\n',
            'step': '#!/bin/sh\n[ "$1 $2" = "ssh config" ] && cut -d" " -f1,2 "$HOME/ca.pub"\n',
        }.items():
            (self.home / 'bin' / name).write_text(body)
            (self.home / 'bin' / name).chmod(0o700)
        (self.home / 'ssh_config').write_text(
            f'Host *\n UserKnownHostsFile {self.home}/known\n IdentityAgent none\n IdentityFile {self.home}/user\n CertificateFile {self.home}/user-cert.pub\n')
        (self.home / 'tmp').mkdir()
        repo, sha = FleetLaptop.source_repo(self)
        env = dict(FLEET_SOURCE=str(repo), DOTFILES_NAME='T', DOTFILES_EMAIL='t@example.com', TMPDIR=str(self.home / 'tmp'),
                   FLEET_ASKPASS=str(self.home / 'bin/ask'), FLEET_STEP=str(self.home / 'bin/step'))
        key = self.fleet('host-key', f'admin@{address}', **env).stdout.strip()
        (self.home / 'fleet-principal').write_text('')
        config = self.home / '.config/fleet/config'
        config.write_text(''.join(line for line in config.read_text().splitlines(True) if not line.startswith('principal=')) + 'principal=me\n')
        result = self.fleet('bootstrap', f'admin@{address}', '--host-key', key, '--account', 'new', '--sudo', **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'ran as new ref {sha}', result.stderr)
        # One wrong answer to ssh, the right one, then one for sudo. The shared connection saves the rest.
        asked = (self.home / 'asked').read_text().splitlines()
        self.assertEqual(len(asked), 3, asked)
        self.assertIn(f'admin@{address}', asked[0])
        self.assertEqual(asked[2], f'sudo password for admin@{address}')
        self.assertNotIn('pass word', result.stdout + result.stderr)
        # With the key known, the check needs no login.
        self.assertEqual(self.fleet('host-key', f'admin@{address}', **env).stdout, 'known\n')
        self.assertEqual(list((self.home / 'tmp').iterdir()), [])
        self.assertNotIn(str(self.home), subprocess.run(['ps', '-eo', 'args'], capture_output=True, text=True).stdout, 'the shared connection ended')

    def test_an_account_of_someone_else_is_left_alone(self):
        self.root('useradd -m -b /localhome new; install -d -o new /localhome/new/.ssh; echo "ssh-ed25519 AAAA x" > /localhome/new/.ssh/authorized_keys')
        result = self.create(sudo=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('exists and has no fleet login', result.stderr)
        self.assertEqual(self.root('cat ~new/.ssh/authorized_keys; ls /etc/sudoers.d').stdout.count('fleet'), 0)
        # Another fleet's login line does not make it ours either.
        self.root("printf '# BEGIN fleet\\ncert-authority,principals=\"me\" ssh-ed25519 AAAA\\n# END fleet\\n' > ~new/.ssh/authorized_keys")
        self.assertNotEqual(self.create(sudo=1).returncode, 0)
        self.assertNotIn('fleet', self.root('ls /etc/sudoers.d').stdout)

    def test_an_old_home_without_an_account_is_left_alone(self):
        self.root('mkdir -p /localhome/new/.ssh; echo keep > /localhome/new/data; chown -R 1001:1001 /localhome/new')
        result = self.create()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('exists without an account', result.stderr)
        self.assertEqual(self.root('cat /localhome/new/data').stdout, 'keep\n')
        self.assertNotEqual(self.root('getent passwd new', check=False).returncode, 0)

    def test_a_failed_creation_leaves_no_account(self):
        # Without this, the next run would take its own half-made account for someone else's.
        self.root('ln -s /nonexistent/x /etc/skel/.ssh')
        result = self.create()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotEqual(self.root('getent passwd new', check=False).returncode, 0)
        self.assertNotEqual(self.root('test -e /localhome/new', check=False).returncode, 0)


class FleetStateDir(FleetBase):
    # Task 032, part 2: a Slurm home is shared, so the identity goes to a node-local FLEET_STATE_DIR.
    NETWORK = ['nfs', 'nfs4', 'lustre', 'gpfs', 'cifs', 'smb2', 'smbfs', 'beegfs', 'fuse.sshfs']
    LOCAL = ['ext4', 'ext2/ext3', 'xfs', 'btrfs', 'apfs', 'tmpfs', 'overlay']

    def setUp(self):
        super().setUp()
        self.local = self.home / 'node-local/fleet'

    def linux(self):
        (self.home / 'bin/uname').write_text('#!/bin/sh\n[ "$1" = -m ] && echo x86_64 || echo Linux\n')
        (self.home / 'bin/uname').chmod(0o700)

    def test_state_goes_to_fleet_state_dir_when_set(self):
        result = self.fleet('enroll', 'node-1.fleet', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                            stdin=TOKEN + '\n', FLEET_STATE_DIR=str(self.local))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('CERT node-1.fleet', (self.local / 'node.crt').read_text())
        self.assertEqual(self.mode(self.local), 0o700)
        self.assertFalse(self.state.exists())
        self.assertIn(str(self.local / 'id_fleet'), (self.home / '.ssh/fleet/config').read_text())

    def test_state_goes_to_the_default_when_unset(self):
        self.enroll()
        self.assertTrue((self.state / 'node.crt').exists())
        self.assertFalse(self.local.exists())

    def test_a_relative_state_dir_is_refused(self):
        for bad in ['node-local/fleet', '/tmp/a b', '/tmp/a%b']:
            result = self.fleet('status', FLEET_STATE_DIR=bad)
            self.assertNotEqual(result.returncode, 0, bad)
            self.assertIn('FLEET_STATE_DIR', result.stderr)

    def test_services_receive_the_state_dir(self):
        self.linux()
        env = {'FLEET_STATE_DIR': str(self.local)}
        units = self.home / '.config/systemd/user'
        self.assertEqual(self.fleet('timer', 'install', **env).returncode, 0)
        self.assertIn(f'Environment=FLEET_STATE_DIR={self.local}\n', (units / 'fleet-renew.service').read_text())
        enrolled = self.fleet('enroll', 'node-1.fleet', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                              stdin=TOKEN + '\n', **env)
        self.assertEqual(enrolled.returncode, 0, enrolled.stderr)
        (self.home / 'bin/socat').write_text('#!/bin/sh\n')
        (self.home / 'bin/socat').chmod(0o700)
        self.fleet('agent', 'install', FLEET_AGENT_WAIT='0', FLEET_SOCAT=str(self.home / 'bin/socat'), **env)
        self.assertIn(f'Environment=FLEET_STATE_DIR={self.local}\n', (units / 'fleet-agent.service').read_text())
        self.assertEqual(self.fleet('timer', 'install').returncode, 0)
        self.assertNotIn('FLEET_STATE_DIR', (units / 'fleet-renew.service').read_text())

    def test_launchd_agents_receive_the_state_dir(self):
        (self.home / 'bin/uname').write_text('#!/bin/sh\n[ "$1" = -m ] && echo arm64 || echo Darwin\n')
        (self.home / 'bin/uname').chmod(0o700)
        self.assertEqual(self.fleet('timer', 'install', FLEET_STATE_DIR=str(self.local)).returncode, 0)
        plist = (self.home / 'Library/LaunchAgents/dev.fleet.renew.plist').read_text()
        self.assertIn('<key>EnvironmentVariables</key><dict><key>FLEET_STATE_DIR</key>'
                      f'<string>{self.local}</string></dict>', plist)

    def doctor(self, fstype, **env):
        self.linux()
        (self.home / 'bin/findmnt').write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" > "$HOME/findmnt-args"\necho {fstype}\n')
        (self.home / 'bin/findmnt').chmod(0o700)
        return self.fleet('doctor', **env)

    def test_doctor_warns_for_each_network_file_system(self):
        for fstype in self.NETWORK:
            with self.subTest(fstype=fstype):
                result = self.doctor(fstype)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'network file system ({fstype})', result.stderr)
                self.assertIn('FLEET_STATE_DIR', result.stderr)

    def test_doctor_is_quiet_for_local_file_systems(self):
        for fstype in self.LOCAL:
            with self.subTest(fstype=fstype):
                result = self.doctor(fstype)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('warning', result.stderr)
                self.assertIn(f'({fstype})', result.stdout)

    def test_doctor_checks_the_state_dir_or_its_nearest_parent(self):
        result = self.doctor('nfs4', FLEET_STATE_DIR=str(self.local))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.local), result.stdout)
        self.assertEqual((self.home / 'findmnt-args').read_text().split()[-1], str(self.home))

    def test_doctor_reads_the_macos_mount_table(self):
        (self.home / 'bin/uname').write_text('#!/bin/sh\n[ "$1" = -m ] && echo arm64 || echo Darwin\n')
        (self.home / 'bin/uname').chmod(0o700)
        (self.home / 'bin/df').write_text('#!/bin/sh\necho "Filesystem 512-blocks Used Available Capacity Mounted on"\n'
                                          'echo "srv:/home 100 1 99 1% /Volumes/home dir"\n')
        (self.home / 'bin/mount').write_text('#!/bin/sh\necho "/dev/disk3s1 on / (apfs, local, journaled)"\n'
                                             'echo "srv:/home on /Volumes/home dir (nfs, nodev, nosuid)"\n')
        for name in ('df', 'mount'):
            (self.home / f'bin/{name}').chmod(0o700)
        result = self.fleet('doctor')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('network file system (nfs)', result.stderr)

    def test_doctor_reports_an_unknown_type_without_failing(self):
        result = self.doctor('')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('unknown', result.stdout)
        self.assertNotIn('warning', result.stderr)


class InstallStep(FleetBase):
    # A Linux host with fake download tools. The step binary is a script that prints a version.
    def setUp(self):
        super().setUp()
        bin_dir = self.home / 'bin'
        stubs = {
            'uname': '#!/bin/sh\n[ "$1" = -m ] && echo aarch64 || echo Linux\n',
            'curl': '#!/bin/sh\nwhile [ $# -gt 0 ] && [ "$1" != -o ]; do shift; done; [ $# -ge 2 ] || exit 22; : > "$2"\n',
            'sha256sum': '#!/bin/sh\ncat >/dev/null\n',
            'tar': '#!/bin/sh\nd="$4/step_linux_arm64/bin"; mkdir -p "$d"\n'
                   'printf "#!/bin/sh\\necho Smallstep CLI\\n" > "$d/step"\n',
        }
        for name, body in stubs.items():
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o700)
        (bin_dir / 'step').unlink()

    def test_sudo_host_gets_step_in_local_bin(self):
        # The shell turns on the no-sudo layout when ~/.local/<arch> exists, so fleet must not make it.
        result = self.fleet('install-step')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / '.local/bin/step').exists())
        self.assertFalse((self.home / '.local/aarch64').exists())

    def test_nosudo_host_keeps_step_in_the_arch_folder(self):
        (self.home / '.local/aarch64').mkdir(parents=True)
        result = self.fleet('install-step')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / '.local/aarch64/bin/step').exists())
        self.assertFalse((self.home / '.local/bin/step').exists())


class InstallPylon(FleetBase):
    # A Linux aarch64 host. The curl stub writes $CURL_BODY to the -o file and logs the URL.
    BODY = b'\x7fELF fake pylon'

    def setUp(self):
        super().setUp()
        bin_dir = self.home / 'bin'
        stubs = {
            'uname': '#!/bin/sh\n[ "$1" = -m ] && echo aarch64 || echo Linux\n',
            'curl': '#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/curl.log"\n'
                    'while [ $# -gt 0 ] && [ "$1" != -o ]; do shift; done; [ $# -ge 2 ] || exit 22\n'
                    'cp "$CURL_BODY" "$2"\n',
        }
        for name, body in stubs.items():
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o700)
        self.body = self.home / 'body'
        self.body.write_bytes(self.BODY)
        # The pin is part of the script, so the test runs a copy with the pin of the fake binary.
        text = SCRIPT.read_text()
        self.version = re.search(r'^PYLON_VERSION=(\S+)$', text, re.M).group(1)
        good = hashlib.sha256(self.BODY).hexdigest()
        self.script = self.home / 'fleet'
        self.script.write_text(re.sub(r'^(PYLON_SHA256_linux_aarch64=)\S+$', r'\g<1>' + good, text, flags=re.M))
        self.enroll()

    def install(self):
        return subprocess.run(['bash', str(self.script), 'install-pylon'], capture_output=True, text=True,
                              env=dict(self.env, CURL_BODY=str(self.body)))

    def curls(self):
        log = self.home / 'curl.log'
        return [line for line in log.read_text().splitlines() if '/v1/artifacts/' in line] if log.exists() else []

    def test_installs_the_pinned_binary_from_the_broker(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        pylon = self.home / '.local/bin/pylon'
        self.assertEqual(pylon.read_bytes(), self.BODY)
        self.assertEqual(self.mode(pylon), 0o755)
        (curl,) = self.curls()
        self.assertIn(f'https://ca.example:8443/v1/artifacts/pylon/{self.version}/linux-aarch64', curl)
        self.assertIn(f'--cert {self.state}/node.crt', curl)
        self.assertIn('systemctl --user restart fleet-agent.service', self.restarts())

    def restarts(self):
        log = self.home / 'scheduler.log'
        return [l for l in log.read_text().splitlines() if 'fleet-agent' in l or 'dev.fleet.agent' in l] \
            if log.exists() else []

    def test_a_current_binary_is_not_downloaded_again(self):
        self.install()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.curls()), 1)

    def test_the_agent_restarts_also_when_the_binary_was_current(self):
        # A pylon-install task proves the daemon that runs, so a current file is no reason to skip.
        self.assertEqual(self.install().returncode, 0)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.restarts(), ['systemctl --user restart fleet-agent.service'] * 2)

    def test_a_failed_restart_fails_install(self):
        (self.home / 'bin/systemctl').write_text('#!/bin/sh\nprintf "systemctl %s\\n" "$*" >> "$HOME/scheduler.log"\n'
                                                 'case "$*" in *restart*) exit 5 ;; esac\n')
        for label in ['new binary', 'current binary']:
            result = self.install()
            self.assertNotEqual(result.returncode, 0, label)
            self.assertIn('could not restart the fleet agent', result.stderr, label)
        self.assertEqual((self.home / '.local/bin/pylon').read_bytes(), self.BODY)

    def test_macos_restarts_the_launchd_agent_and_fails_when_it_cannot(self):
        (self.home / 'bin/uname').write_text('#!/bin/sh\n[ "$1" = -m ] && echo arm64 || echo Darwin\n')
        text = self.script.read_text()
        good = hashlib.sha256(self.BODY).hexdigest()
        self.script.write_text(re.sub(r'^(PYLON_SHA256_darwin_arm64=)\S+$', r'\g<1>' + good, text, flags=re.M))
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.restarts(), [f'launchctl kickstart -k gui/{os.getuid()}/dev.fleet.agent'])
        (self.home / 'bin/launchctl').write_text('#!/bin/sh\nexit 113\n')
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('could not restart the fleet agent', result.stderr)

    def test_a_wrong_checksum_installs_nothing(self):
        pylon = self.home / '.local/bin/pylon'
        pylon.parent.mkdir(parents=True, exist_ok=True)
        pylon.write_text('old')
        self.body.write_bytes(b'tampered')
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('checksum', result.stderr)
        self.assertEqual(pylon.read_text(), 'old')
        self.assertEqual(list(pylon.parent.glob('.fleet.*')), [])

    def test_nosudo_host_installs_into_the_arch_folder(self):
        (self.home / '.local/aarch64').mkdir(parents=True)
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual((self.home / '.local/aarch64/bin/pylon').read_bytes(), self.BODY)
        self.assertFalse((self.home / '.local/bin/pylon').exists())


# A stub of the actl CLI. keygen writes a private seed file the way actl does and prints a public
# key. submit, status, and workers play a controller whose state is $HOME/controller.json:
#   tasks          task ID -> {"task": document, "polls": n}
#   offline        worker IDs whose tasks stay queued
#   fail           worker IDs whose tasks fail
#   lose_admitted  worker IDs whose next submit is admitted but its reply is lost
#   lose_dropped   worker IDs whose next submit is neither admitted nor answered
#   expired        true: a resend of an unknown task is refused, as for an expired request
#   down           true: every call fails as if NATS were unreachable
#   workers        the worker IDs that `actl workers` lists
ACTL_STUB = r'''#!/usr/bin/env python3
import json, os, sys, time, uuid
from pathlib import Path
home = Path(os.environ['HOME'])
a = sys.argv[1:]
with open(home / 'actl.log', 'a') as f:
    f.write(json.dumps(a) + '\n')
def opt(name):
    return a[a.index(name) + 1] if name in a else None
if a == ['--version']:
    print('actl ' + os.environ.get('ACTL_STUB_VERSION', '0.2.0'))
    sys.exit(0)
words = [w for i, w in enumerate(a) if not w.startswith('--') and (i == 0 or a[i - 1] not in
         ('--config', '--seed-file', '--repo', '--commit', '--type', '--requires', '--save-task', '--task-file',
          '--runtime', '--attempts'))]
cmd = words[0] if words else ''
if cmd == 'keygen':
    path = Path(opt('--seed-file'))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, b'SUAPRIVATESEEDSENTINEL\n')
    os.close(fd)
    n = len(list(home.glob('.keygen-*')))
    (home / f'.keygen-{n}').write_text('')
    print(os.environ.get('ACTL_PUBKEY', 'U' + 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'[n] * 55))
    sys.exit(0)
if cmd == 'doctor':
    # actl before 0.3.0 refuses the client certificate and TLS-first settings (deny_unknown_fields).
    # The CA file that the configuration names must exist, and one that holds "refusedCA" does not parse.
    text = Path(opt('--config')).read_text()
    old = tuple(int(x) for x in os.environ.get('ACTL_STUB_VERSION', '0.2.0').split('.')) < (0, 3, 0)
    ca = Path(next(l for l in text.splitlines() if l.startswith('ca_certificate = ')).split('"')[1])
    if (home / 'doctor-fails').exists() or (old and ('client_certificate' in text or 'tls_first' in text)) \
            or not ca.is_file() or 'refusedCA' in ca.read_text():
        sys.stderr.write('Error: unknown field\n')
        sys.exit(1)
    print('configuration and credential OK')
    sys.exit(0)
if cmd == 'worker':
    (home / 'worker-run.json').write_text(json.dumps({'pid': os.getpid(), 'args': a}))
    sys.exit(0)
state_path = home / 'controller.json'
state = json.loads(state_path.read_text()) if state_path.exists() else {}
state.setdefault('tasks', {})
def save():
    state_path.write_text(json.dumps(state))
def host(doc):
    return doc['required_capabilities'][0][len('host-'):]
def rejected(code):
    sys.stderr.write(f'Error: controller rejected request\n\nCaused by:\n    {code}\n')
    sys.exit(1)
if state.get('down'):
    sys.stderr.write('Error: NATS connection failed\n')
    sys.exit(1)
if cmd == 'submit':
    if opt('--task-file'):
        doc = json.loads(Path(opt('--task-file')).read_text())
    else:
        doc = {'protocol_version': 1, 'id': str(uuid.uuid4()), 'correlation_id': str(uuid.uuid4()),
               'parent_task_id': None, 'repository': opt('--repo'), 'commit': opt('--commit'),
               'task_type': opt('--type'), 'context_refs': [], 'required_capabilities': [opt('--requires')],
               'policy': {'runtime_seconds': 300, 'max_attempts': 2}, 'created_at': int(time.time())}
    if opt('--save-task'):
        fd = os.open(opt('--save-task'), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, json.dumps(doc, indent=2).encode())
        os.close(fd)
    h = host(doc)
    known = doc['id'] in state['tasks']
    if not known and h in state.get('lose_dropped', []):
        state['lose_dropped'].remove(h)
        save()
        sys.stderr.write('Error: request timed out\n')
        sys.exit(1)
    if not known and opt('--task-file') and state.get('expired'):
        rejected('expired')
    if not known:
        state['tasks'][doc['id']] = {'task': doc, 'polls': 0}
    if h in state.get('lose_admitted', []):
        state['lose_admitted'].remove(h)
        save()
        sys.stderr.write('Error: request timed out\n')
        sys.exit(1)
    save()
    print(json.dumps({'response': 'task', 'record': {'task': doc, 'state': {'status': 'queued'}, 'attempts': 0,
                                                     'updated_at': 0}}))
    sys.exit(0)
if cmd == 'status':
    entry = state['tasks'].get(words[1])
    if entry is None:
        rejected('not_found')
    entry['polls'] += 1
    h = host(entry['task'])
    if h in state.get('offline', []):
        st = {'status': 'queued'}
    elif entry['polls'] < 2:
        st = {'status': 'running', 'lease': {}}
    elif h in state.get('fail', []):
        st = {'status': 'failed', 'reason': 'execution', 'result': {'exit_code': 1, 'stdout': {}, 'stderr': {},
                                                                    'truncated': False, 'commit': None}}
    else:
        st = {'status': 'completed', 'result': {'exit_code': 0, 'stdout': {}, 'stderr': {}, 'truncated': False,
                                                'commit': entry['task']['commit']}}
    save()
    print(json.dumps({'response': 'inspection', 'record': {'task': entry['task'], 'state': st, 'attempts': 1,
                                                           'updated_at': 0},
                      'events': [], 'next': None, 'eligible_workers': 0 if h in state.get('offline', []) else 1}))
    sys.exit(0)
if cmd == 'workers':
    print(json.dumps({'response': 'workers', 'next': None, 'workers': [
        {'worker': {'worker_id': w, 'platform': 'linux', 'architecture': 'aarch64', 'version': '0.2.0',
                    'capabilities': [], 'repositories': [], 'task_types': []},
         'enrollment': {}, 'last_seen': 0, 'roots': []} for w in state.get('workers', [])]}))
    sys.exit(0)
sys.exit('unexpected actl ' + ' '.join(a))
'''

# A stub of systemctl --user for the worker service. $HOME/svc.json holds whether the service is
# active and its main PID. When the drain file exists, a read of MainPID plays the worker:
# DRAIN_MODE=ack writes the acknowledgement and exits, exit exits without one, fail exits and
# marks the unit failed, other acknowledges with another PID, hang keeps running.
SYSTEMCTL_STUB = r'''#!/usr/bin/env python3
import json, os, sys, time, hashlib
from pathlib import Path
home = Path(os.environ['HOME'])
a = sys.argv[1:]
root = home / '.local/state/fleet/actl-worker'
state_path = home / 'svc.json'
state = json.loads(state_path.read_text()) if state_path.exists() else {'active': False, 'pid': 0, 'next': 4000,
                                                                          'failed': False}
def save():
    state_path.write_text(json.dumps(state))
def binary_sum():
    for d in (home / '.local/bin', home / '.local/aarch64/bin'):
        if (d / 'actl').exists():
            return hashlib.sha256((d / 'actl').read_bytes()).hexdigest()[:12]
    return 'none'
with open(home / 'scheduler.log', 'a') as f:
    f.write('systemctl ' + ' '.join(a) + (f' actl={binary_sum()}' if 'stop' in a else '') + '\n')
args = [x for x in a if x not in ('--user', '--quiet', '--value', '--no-pager')]
def start():
    state.update(active=True, pid=state['next'], failed=False)
    state['next'] += 1
if args[:1] == ['show-environment']:
    sys.exit(0)
if args[:2] == ['show', '-p'] and args[2] == 'MainPID':
    mode = os.environ.get('DRAIN_MODE', 'ack')
    if state['active'] and (root / 'drain').exists() and mode != 'hang':
        if mode in ('ack', 'other'):
            pid = state['pid'] + (1 if mode == 'other' else 0)
            (root / 'drained').write_text(json.dumps({'pid': pid, 'drained_at': int(time.time())}))
        state.update(active=False, pid=0, failed=(mode == 'fail'))
    save()
    print(state['pid'] if state['active'] else 0)
    sys.exit(0)
if args[:1] == ['is-active']:
    sys.exit(0 if state['active'] else 3)
if args[:1] == ['is-failed']:
    sys.exit(0 if state['failed'] else 1)
if args[:1] == ['start'] or args[:2] == ['enable', '--now'] or args[:1] == ['restart']:
    if not state['active'] or args[:1] == ['restart']:
        start()
elif args[:1] == ['stop']:
    state.update(active=False, pid=0)
save()
sys.exit(0)
'''

# A stub of launchctl for the macOS worker agent, with the same state file and drain behavior.
LAUNCHCTL_STUB = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
home = Path(os.environ['HOME'])
a = sys.argv[1:]
root = home / '.local/state/fleet/actl-worker'
state_path = home / 'svc.json'
state = json.loads(state_path.read_text()) if state_path.exists() else {'active': False, 'pid': 0, 'next': 4000,
                                                                          'loaded': False}
def save():
    state_path.write_text(json.dumps(state))
with open(home / 'scheduler.log', 'a') as f:
    f.write('launchctl ' + ' '.join(a) + '\n')
worker = a[1:2] == [f'gui/{os.getuid()}/dev.fleet.worker'] or (len(a) > 2 and a[2].endswith('dev.fleet.worker.plist'))
if not worker:
    sys.exit(0)
if a[0] == 'print':
    if not state.get('loaded'):
        sys.exit(113)
    if state['active'] and (root / 'drain').exists() and os.environ.get('DRAIN_MODE', 'ack') == 'ack':
        (root / 'drained').write_text(json.dumps({'pid': state['pid'], 'drained_at': int(time.time())}))
        state.update(active=False, pid=0)
    save()
    print('gui/501/dev.fleet.worker = {\n\tstate = ' + ('running' if state['active'] else 'not running'))
    if state['active']:
        print(f"\tpid = {state['pid']}")
    print('}')
    sys.exit(0)
if a[0] == 'bootstrap':
    state.update(loaded=True, active=True, pid=state['next'])
    state['next'] += 1
elif a[0] == 'bootout':
    state.update(loaded=False, active=False, pid=0)
elif a[0] == 'kickstart':
    state.update(active=True, pid=state['next'])
    state['next'] += 1
save()
'''

# The pinned actl is the stub itself, so install can run keygen and status can run doctor with it.
ACTL_BODY = ACTL_STUB.encode()
NEW_ACTL_BODY = ACTL_STUB.encode() + b'# 0.3.0\n'
SUPERVISOR_BODY = b'\x7fELF fake actl-supervisor 0.2.0'


# The actl version that the fleet script pins; a release changes it.
ACTL_PIN = re.search(r'^ACTL_VERSION=(\S+)$', SCRIPT.read_text(), re.M).group(1)


def pinned_script(home, actl=ACTL_BODY, supervisor=SUPERVISOR_BODY, version='0.2.0'):
    """A copy of fleet with the actl pins that artifacts/release would add after the last checksum line."""
    text = SCRIPT.read_text()
    lines = [f'ACTL_VERSION={version}']
    for target in ('darwin_arm64', 'linux_aarch64', 'linux_x86_64'):
        lines.append(f'ACTL_SHA256_{target}={hashlib.sha256(actl).hexdigest()}')
        lines.append(f'ACTL_SUPERVISOR_SHA256_{target}={hashlib.sha256(supervisor).hexdigest()}')
    last = [m for m in re.finditer(r'^[A-Z_]+_SHA256_[a-z0-9_]+=\S+\n', text, re.M)][-1]
    text = text[:last.end()] + '\n'.join(lines) + '\n' + text[last.end():]
    script = home / 'fleet-pinned'
    script.write_text(text)
    return script


def unpinned_script(home):
    """A copy of fleet without the actl pins, as before the first actl release."""
    text = re.sub(r'^ACTL_(VERSION|SHA256_[a-z0-9_]+|SUPERVISOR_SHA256_[a-z0-9_]+)=\S*\n', '', SCRIPT.read_text(), flags=re.M)
    script = home / 'fleet-unpinned'
    script.write_text(text)
    return script


class ActlBase(FleetBase):
    SERVER = 'tls://ctl.example.ts.net:4222'
    PUBLIC = 'tls://203.0.113.7:4222'
    CA = '-----BEGIN CERTIFICATE-----\nMIIBfakeCA==\n-----END CERTIFICATE-----\n'

    def setUp(self):
        super().setUp()
        self.bin = self.home / 'bin'
        for name, body in [('actl', ACTL_STUB), ('systemctl', SYSTEMCTL_STUB), ('launchctl', LAUNCHCTL_STUB),
                           ('journalctl', '#!/bin/sh\necho "worker log: teardown was not confirmed"\n'),
                           ('uname', '#!/bin/sh\ncase "$1" in -m) echo "${FAKE_ARCH:-aarch64}" ;; '
                                     '*) echo "${FAKE_OS:-Linux}" ;; esac\n'),
                           ('curl', '#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/curl.log"\nout=""; url=""\n'
                                    'while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; '
                                    'https://*) url="$1"; shift ;; *) shift ;; esac; done\n'
                                    'case "$url" in\n'
                                    '  */v1/actl) [ -f "$HOME/actl.json" ] || exit 22; cat "$HOME/actl.json" ;;\n'
                                    '  */v1/artifacts/actl-supervisor/*) cp "$HOME/supervisor-body" "$out" ;;\n'
                                    '  */v1/artifacts/actl/*) cp "$HOME/actl-body" "$out" ;;\n'
                                    '  *) exit 22 ;;\nesac\n')]:
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o700)
        (self.home / 'actl-body').write_bytes(ACTL_BODY)
        (self.home / 'supervisor-body').write_bytes(SUPERVISOR_BODY)
        self.publish()
        self.script = pinned_script(self.home)
        self.user = __import__('pwd').getpwuid(os.getuid()).pw_name
        self.config_dir = self.home / '.config/fleet/actl'
        self.root = self.state / 'actl-worker'
        self.seed = self.state / 'actl/worker.seed'

    def publish(self, workers=(), servers=None, tls_first=False, ca=None):
        # The broker's reply: server is the first of servers, for fleet scripts from before task 030.
        servers = servers or [self.SERVER]
        (self.home / 'actl.json').write_text(json.dumps({
            'server': servers[0], 'servers': servers, 'tls_first': tls_first, 'ca_pem': ca or self.CA,
            'workers': [{'id': i, 'os': o} for i, o in workers]}))

    def connection(self, servers, principal='worker.node-1', seed='worker.seed', tls_first=None):
        """The [connection] section that fleet renders; tls_first None means an actl without TLS settings."""
        h = str(self.home)
        text = (f'[connection]\nservers = [{", ".join(chr(34) + x + chr(34) for x in servers)}]\n'
                f'ca_certificate = "{h}/.config/fleet/actl/ca.pem"\nseed_file = "{h}/.local/state/fleet/actl/{seed}"\n'
                f'principal = "{principal}"\n')
        if tls_first is not None:
            text += (f'client_certificate = "{h}/.local/state/fleet/node.crt"\n'
                     f'client_key = "{h}/.local/state/fleet/node.key"\ntls_first = {str(tls_first).lower()}\n')
        return text

    def enroll_as(self, name):
        result = self.fleet('enroll', name, '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                            '--no-trust', stdin=TOKEN + '\n')
        self.assertEqual(result.returncode, 0, result.stderr)

    def run_script(self, *args, script=None, **env):
        return subprocess.run(['bash', str(script or self.script), *args], capture_output=True, text=True,
                              env=dict(self.env, **env))

    def svc(self):
        path = self.home / 'svc.json'
        return json.loads(path.read_text()) if path.exists() else {'active': False, 'pid': 0}

    def set_svc(self, **values):
        state = dict({'active': False, 'pid': 0, 'next': 4000, 'failed': False, 'loaded': False}, **self.svc())
        state.update(values)
        (self.home / 'svc.json').write_text(json.dumps(state))

    def scheduler(self):
        path = self.home / 'scheduler.log'
        return path.read_text().splitlines() if path.exists() else []

    def downloads(self):
        log = self.home / 'curl.log'
        return [l for l in log.read_text().splitlines() if '/v1/artifacts/' in l] if log.exists() else []


class WorkerInstall(ActlBase):
    def setUp(self):
        super().setUp()
        self.enroll_as('node-1')

    def install(self, *args, **env):
        return self.run_script('worker', 'install', *args, **env)

    def executor_args(self, toml, name):
        block = toml.split(f'[worker.executors.{name}]\n')[1].split('\n\n')[0]
        line = next(l for l in block.splitlines() if l.startswith('args = '))
        return json.loads(line[len('args = '):])

    def test_linux_install_renders_the_worker_and_prints_only_the_public_key(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        key = 'U' + 'A' * 55
        self.assertEqual(result.stdout, f'node-1=linux:{key}\n')
        self.assertNotIn('SUAPRIVATESEEDSENTINEL', result.stdout + result.stderr)
        bindir = self.home / '.local/bin'
        self.assertEqual((bindir / 'actl').read_bytes(), ACTL_BODY)
        self.assertEqual((bindir / 'actl-supervisor').read_bytes(), SUPERVISOR_BODY)
        self.assertEqual(self.mode(bindir / 'actl'), 0o755)
        self.assertEqual(self.mode(self.seed), 0o600)
        self.assertEqual(self.mode(self.seed.parent), 0o700)
        self.assertEqual((self.config_dir / 'ca.pem').read_text(), self.CA)
        toml = (self.config_dir / 'worker.toml').read_text()
        h = str(self.home)
        for line in ['[connection]', f'servers = ["{self.SERVER}"]', f'ca_certificate = "{h}/.config/fleet/actl/ca.pem"',
                     f'seed_file = "{h}/.local/state/fleet/actl/worker.seed"', 'principal = "worker.node-1"',
                     '[worker]', f'root = "{h}/.local/state/fleet/actl-worker"', 'git_binary = "/usr/bin/git"',
                     f'supervisor_binary = "{h}/.local/bin/actl-supervisor"', 'max_disk_bytes = 10737418240',
                     'retain_attempts = 100', 'capabilities = ["host-node-1", "os-linux"]',
                     '[worker.repositories]', 'dotfiles = "https://github.com/ryanolson/dynamo-dotfiles.git"']:
            self.assertIn(line + '\n', toml)
        commands = {'fleet-apply': ['executor', 'apply'], 'pylon-install': ['executor', 'pylon-install'],
                    'secrets-flush': ['secret', 'flush'], 'fleet-probe': ['executor', 'probe']}
        uid = os.getuid()
        for name, command in commands.items():
            block = toml.split(f'[worker.executors.{name}]\n')[1]
            self.assertTrue(block.startswith('kind = "command"\nprogram = "/usr/bin/env"\n'), block)
            args = self.executor_args(toml, name)
            self.assertEqual(args[:8], ['-u', 'GIT_CONFIG_GLOBAL', '-u', 'GIT_CONFIG_NOSYSTEM', '-u',
                                        'GIT_TERMINAL_PROMPT', '-u', 'GIT_LFS_SKIP_SMUDGE'])
            env = dict(x.split('=', 1) for x in args[8:-2 - len(command)])
            self.assertEqual(env['HOME'], h)
            self.assertEqual((env['USER'], env['LOGNAME']), (self.user, self.user))
            self.assertEqual(env['XDG_CONFIG_HOME'], f'{h}/.config')
            self.assertEqual(env['XDG_STATE_HOME'], f'{h}/.local/state')
            # The runtime folder of the shell that ran install: /run/user/UID on a real machine, the
            # isolated folder here, so a test worker's executors never reach the host's sockets.
            self.assertEqual(env['XDG_RUNTIME_DIR'], self.env['XDG_RUNTIME_DIR'])
            self.assertEqual(env['LANG'], 'C.UTF-8')
            path = env['PATH'].split(':')
            self.assertEqual(path[0], f'{h}/.local/bin')
            self.assertTrue(all(p.startswith('/') for p in path), path)
            self.assertIn('/usr/bin', path)
            self.assertEqual(args[-2 - len(command):], ['/bin/bash', 'dot_local/bin/executable_fleet', *command])
            # systemctl --user finds the user manager through XDG_RUNTIME_DIR alone (systemd 255,
            # proved on spark-d with a real worker), so no D-Bus address is rendered.
            self.assertNotIn('DBUS_SESSION_BUS_ADDRESS', ' '.join(args))
        unit = (self.home / '.config/systemd/user/fleet-worker.service').read_text()
        self.assertIn(f'ExecStart={h}/.local/bin/actl --config {h}/.config/fleet/actl/worker.toml worker\n', unit)
        # The connection data is read again before each start; a failed refresh does not stop the start.
        self.assertIn(f'ExecStartPre=-{h}/.local/bin/fleet worker refresh\n', unit)
        self.assertLess(unit.index('ExecStartPre='), unit.index('ExecStart='))
        for line in ['Restart=always', 'RestartSec=30', 'TimeoutStopSec=90', 'WantedBy=default.target']:
            self.assertIn(line + '\n', unit)
        log = self.scheduler()
        self.assertIn('systemctl --user enable fleet-worker.service', log)
        self.assertTrue(self.svc()['active'])
        self.assertTrue(any(l.startswith('loginctl ') for l in log), log)
        (dl_actl, dl_sup) = sorted(self.downloads(), key=lambda l: 'supervisor' in l)
        self.assertIn(f'https://ca.example:8443/v1/artifacts/actl/{ACTL_PIN}/linux-aarch64', dl_actl)
        self.assertIn(f'https://ca.example:8443/v1/artifacts/actl-supervisor/{ACTL_PIN}/linux-aarch64', dl_sup)
        self.assertIn(f'--cert {self.state}/node.crt', dl_actl)

    def test_install_without_a_runtime_folder_renders_the_user_runtime_folder(self):
        # A Tailscale SSH session has no XDG_RUNTIME_DIR. fleet falls back to BASE/UID, and the base
        # is the test's, so nothing under the host's /run/user can be reached.
        env = dict(self.env)
        del env['XDG_RUNTIME_DIR']
        runtime = Path(env['FLEET_RUNTIME_BASE']) / str(os.getuid())
        runtime.mkdir(mode=0o700)
        result = subprocess.run(['bash', str(self.script), 'worker', 'install'], capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        args = self.executor_args((self.config_dir / 'worker.toml').read_text(), 'pylon-install')
        self.assertIn(f'XDG_RUNTIME_DIR={runtime}', args)

    def test_linux_install_refuses_paths_that_systemd_would_expand(self):
        # systemd expands % specifiers and $ variables in ExecStart, so the unit would run another path.
        for bad in ('%h', '$HOME'):
            with self.subTest(bad):
                config = self.home / f'conf{bad}'
                shutil.copytree(self.home / '.config', config)
                result = self.install(XDG_CONFIG_HOME=str(config))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('must not contain', result.stderr)
                self.assertFalse((config / 'systemd/user/fleet-worker.service').exists())

    def test_macos_install_renders_a_launchd_agent(self):
        result = self.install(FAKE_OS='Darwin', FAKE_ARCH='arm64')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith('node-1=macos:U'), result.stdout)
        toml = (self.config_dir / 'worker.toml').read_text()
        self.assertIn('capabilities = ["host-node-1", "os-macos"]\n', toml)
        args = self.executor_args(toml, 'secrets-flush')
        self.assertFalse([x for x in args if x.startswith('XDG_RUNTIME_DIR=')])
        self.assertIn('/opt/homebrew/bin', dict(x.split('=', 1) for x in args if '=' in x)['PATH'].split(':'))
        plist = (self.home / 'Library/LaunchAgents/dev.fleet.worker.plist').read_text()
        h = str(self.home)
        for part in ['<string>dev.fleet.worker</string>',
                     f'<array><string>{h}/.local/bin/fleet</string><string>worker</string><string>run</string></array>',
                     '<key>ExitTimeOut</key><integer>60</integer>', '<key>RunAtLoad</key><true/>',
                     '<key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>',
                     f'{h}/Library/Logs/fleet-worker.log']:
            self.assertIn(part, plist)
        self.assertIn(f'launchctl bootstrap gui/{os.getuid()} {h}/Library/LaunchAgents/dev.fleet.worker.plist',
                      self.scheduler())
        self.assertTrue(self.svc()['active'])

    def test_install_keeps_the_worker_in_fleet_state_dir(self):
        local = self.home / 'node-local/fleet'
        env = {'FLEET_STATE_DIR': str(local)}
        result = self.fleet('enroll', 'node-1', '--ca-url', 'https://ca.example', '--fingerprint', 'ab' * 32,
                            '--no-trust', stdin=TOKEN + '\n', **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        for os_name, arch in (('Linux', 'aarch64'), ('Darwin', 'arm64')):
            with self.subTest(os=os_name):
                result = self.install(FAKE_OS=os_name, FAKE_ARCH=arch, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                toml = (self.config_dir / 'worker.toml').read_text()
                self.assertIn(f'root = "{local}/actl-worker"\n', toml)
                self.assertIn(f'seed_file = "{local}/actl/worker.seed"\n', toml)
                self.assertIn(f'FLEET_STATE_DIR={local}', self.executor_args(toml, 'fleet-apply'))
        unit = (self.home / '.config/systemd/user/fleet-worker.service').read_text()
        self.assertIn(f'Environment=FLEET_STATE_DIR={local}\n', unit)
        plist = (self.home / 'Library/LaunchAgents/dev.fleet.worker.plist').read_text()
        self.assertIn(f'<key>FLEET_STATE_DIR</key><string>{local}</string>', plist)

    def test_unchanged_install_changes_nothing_and_starts_a_stopped_service(self):
        self.assertEqual(self.install().returncode, 0)
        files = [self.home / '.local/bin/actl', self.config_dir / 'worker.toml', self.config_dir / 'ca.pem',
                 self.home / '.config/systemd/user/fleet-worker.service', self.seed]
        before = {f: (f.stat().st_mtime_ns, f.read_bytes()) for f in files}
        log_len, pid = len(self.scheduler()), self.svc()['pid']
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f'node-1=linux:U{"A" * 55}\n')
        self.assertEqual({f: (f.stat().st_mtime_ns, f.read_bytes()) for f in files}, before)
        self.assertEqual(len(self.downloads()), 2)
        self.assertEqual(self.svc()['pid'], pid)
        self.assertFalse([l for l in self.scheduler()[log_len:] if ' stop' in l or ' start' in l or 'restart' in l])
        self.assertFalse((self.root / 'drain').exists())
        self.set_svc(active=False, pid=0)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.svc()['active'])
        self.assertEqual({f: (f.stat().st_mtime_ns, f.read_bytes()) for f in files}, before)

    def test_an_unsafe_existing_seed_stops_install(self):
        def reset():
            if self.seed.parent.exists():
                __import__('shutil').rmtree(self.seed.parent)
            self.seed.parent.mkdir(mode=0o700, parents=True)
        cases = {}
        reset()
        self.seed.write_text('SUAOTHER\n'); self.seed.chmod(0o644)
        cases['group-readable seed'] = self.install()
        reset()
        target = self.home / 'elsewhere.seed'; target.write_text('SUAOTHER\n'); target.chmod(0o600)
        self.seed.symlink_to(target)
        cases['symlinked seed'] = self.install()
        reset()
        self.seed.write_text('SUAOTHER\n'); self.seed.chmod(0o600); self.seed.parent.chmod(0o755)
        cases['shared directory'] = self.install()
        reset()
        self.seed.write_text('SUAOTHER\n'); self.seed.chmod(0o600)
        os.link(self.seed, self.home / 'second-link')
        cases['second hard link'] = self.install()
        for label, result in cases.items():
            self.assertNotEqual(result.returncode, 0, label)
            self.assertIn('seed', result.stderr, label)
            self.assertNotIn('SUAOTHER', result.stdout + result.stderr, label)
        self.assertFalse(list(self.home.glob('.keygen-*')))
        self.assertFalse((self.config_dir / 'worker.toml').exists())

    def test_update_drains_the_worker_before_it_replaces_anything(self):
        self.assertEqual(self.install().returncode, 0)
        old = hashlib.sha256(ACTL_BODY).hexdigest()[:12]
        new_body = NEW_ACTL_BODY
        (self.home / 'actl-body').write_bytes(new_body)
        script = pinned_script(self.home, actl=new_body, version='0.3.0')
        log_len, pid = len(self.scheduler()), self.svc()['pid']
        result = self.run_script('worker', 'install', script=script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / '.local/bin/actl').read_bytes(), new_body)
        log = self.scheduler()[log_len:]
        stop = next(i for i, l in enumerate(log) if l.startswith('systemctl --user stop fleet-worker.service'))
        self.assertIn(f'actl={old}', log[stop])
        self.assertTrue(any('MainPID' in l for l in log[:stop]))
        self.assertTrue(any('start fleet-worker.service' in l for l in log[stop:]))
        self.assertFalse((self.root / 'drain').exists())
        self.assertFalse((self.root / 'drained').exists())
        self.assertNotEqual(self.svc()['pid'], pid)
        self.assertTrue(self.svc()['active'])

    def test_update_stops_when_the_worker_exits_without_an_acknowledgement(self):
        self.assertEqual(self.install().returncode, 0)
        new_body = NEW_ACTL_BODY
        (self.home / 'actl-body').write_bytes(new_body)
        script = pinned_script(self.home, actl=new_body, version='0.3.0')
        for mode in ['exit', 'fail', 'other']:
            with self.subTest(mode):
                self.set_svc(active=True, pid=4100, failed=False)
                (self.root / 'drain').unlink(missing_ok=True)
                log_len = len(self.scheduler())
                result = self.run_script('worker', 'install', script=script, DRAIN_MODE=mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('without a drain acknowledgement', result.stderr)
                self.assertIn('worker log: teardown was not confirmed', result.stderr)
                self.assertEqual((self.home / '.local/bin/actl').read_bytes(), ACTL_BODY)
                self.assertTrue((self.root / 'drain').exists())
                self.assertFalse([l for l in self.scheduler()[log_len:] if ' start' in l])

    def test_update_that_times_out_removes_the_drain_file(self):
        self.assertEqual(self.install().returncode, 0)
        new_body = NEW_ACTL_BODY
        (self.home / 'actl-body').write_bytes(new_body)
        script = pinned_script(self.home, actl=new_body, version='0.3.0')
        result = self.run_script('worker', 'install', '--timeout', '2', script=script, DRAIN_MODE='hang')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('did not drain within 2 seconds', result.stderr)
        self.assertFalse((self.root / 'drain').exists())
        self.assertEqual((self.home / '.local/bin/actl').read_bytes(), ACTL_BODY)
        self.assertTrue(self.svc()['active'])

    def test_both_checksums_are_checked_before_anything_is_replaced(self):
        self.assertEqual(self.install().returncode, 0)
        new_actl, new_sup = NEW_ACTL_BODY, b'\x7fELF fake actl-supervisor 0.3.0'
        (self.home / 'actl-body').write_bytes(new_actl)
        (self.home / 'supervisor-body').write_bytes(b'tampered')
        script = pinned_script(self.home, actl=new_actl, supervisor=new_sup, version='0.3.0')
        log_len = len(self.scheduler())
        result = self.run_script('worker', 'install', script=script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('checksum', result.stderr)
        self.assertEqual((self.home / '.local/bin/actl').read_bytes(), ACTL_BODY)
        self.assertEqual((self.home / '.local/bin/actl-supervisor').read_bytes(), SUPERVISOR_BODY)
        self.assertFalse((self.root / 'drain').exists())
        self.assertFalse([l for l in self.scheduler()[log_len:] if 'stop' in l or 'MainPID' in l])
        self.assertEqual(list((self.home / '.local/bin').glob('.fleet.*')), [])

    def test_install_fails_clearly_without_the_actl_pins(self):
        result = self.run_script('worker', 'install', script=unpinned_script(self.home))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('actl is not pinned', result.stderr)
        self.assertFalse(self.downloads())
        self.assertFalse((self.home / '.local/bin/actl').exists())

    def test_install_refuses_an_unsafe_exit_marker(self):
        self.assertEqual(self.install().returncode, 0)
        (self.root).mkdir(parents=True, exist_ok=True)
        (self.root / 'unsafe-exit').write_text('{}')
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unsafe-exit', result.stderr)

    def server_line(self):
        return next(l for l in (self.config_dir / 'worker.toml').read_text().splitlines() if l.startswith('servers = '))

    def test_server_override_is_kept_until_reset_to_the_broker_value(self):
        tunnel = 'tls://127.0.0.1:38910'
        result = self.install('--server', tunnel)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server_line(), f'servers = ["{tunnel}"]')
        config = (self.home / '.config/fleet/config').read_text()
        self.assertIn(f'actl_server={tunnel}\n', config)
        self.assertIn('name=node-1\n', config)
        # A later install without the option, for example for a new actl, keeps the tunnel.
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('is current', result.stderr)
        self.assertEqual(self.server_line(), f'servers = ["{tunnel}"]')
        result = self.run_script('worker', 'status')
        self.assertIn(f'connection: {tunnel} ', result.stdout)
        result = self.install('--server', 'default')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server_line(), f'servers = ["{self.SERVER}"]')
        config = (self.home / '.config/fleet/config').read_text()
        self.assertNotIn('actl_server', config)
        self.assertIn('name=node-1\n', config)

    def test_server_override_must_be_a_plain_tls_url(self):
        for bad in ('nats://127.0.0.1:4222', 'tls://user@127.0.0.1:4222', 'tls://127.0.0.1', 'tls://127.0.0.1:4222/x', ''):
            with self.subTest(server=bad):
                result = self.install('--server', bad)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('--server', result.stderr)
                self.assertFalse((self.config_dir / 'worker.toml').exists())
                self.assertNotIn('actl_server', (self.home / '.config/fleet/config').read_text())

    def test_install_renders_every_server_and_the_tls_settings_for_actl_0_3(self):
        self.publish(servers=[self.PUBLIC, self.SERVER], tls_first=True)
        result = self.install(ACTL_STUB_VERSION='0.3.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        toml = (self.config_dir / 'worker.toml').read_text()
        self.assertTrue(toml.startswith(self.connection([self.PUBLIC, self.SERVER], tls_first=True) + '\n[worker]\n'), toml)

    def test_install_leaves_the_tls_settings_out_for_an_older_actl(self):
        # actl 0.2.0 refuses unknown fields, so the settings appear only with an actl that reads them.
        self.publish(servers=[self.PUBLIC, self.SERVER], tls_first=True)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        toml = (self.config_dir / 'worker.toml').read_text()
        self.assertTrue(toml.startswith(self.connection([self.PUBLIC, self.SERVER]) + '\n[worker]\n'), toml)

    def test_install_refuses_connection_data_without_valid_servers_and_tls_first(self):
        base = {'server': self.SERVER, 'servers': [self.SERVER], 'tls_first': False, 'ca_pem': self.CA, 'workers': []}
        cases = {
            'only server': {k: v for k, v in base.items() if k not in ('servers', 'tls_first')},
            'no tls_first': {k: v for k, v in base.items() if k != 'tls_first'},
            'tls_first a string': dict(base, tls_first='true'),
            'no servers': dict(base, servers=[]),
            'nine servers': dict(base, servers=[f'tls://s{i}.example:4222' for i in range(9)]),
            'nats url': dict(base, servers=['nats://ctl.example:4222']),
            'credentials': dict(base, servers=['tls://u@ctl.example:4222']),
            'servers a string': dict(base, servers=self.SERVER),
        }
        for label, data in cases.items():
            with self.subTest(label):
                (self.home / 'actl.json').write_text(json.dumps(data))
                result = self.install()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('/v1/actl', result.stderr)
                self.assertFalse((self.config_dir / 'worker.toml').exists())

    def test_install_needs_published_connection_data_and_a_valid_worker_id(self):
        (self.home / 'actl.json').unlink()
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('/v1/actl', result.stderr)
        self.publish()
        self.enroll_as('node-1.fleet')
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('worker ID', result.stderr)
        self.assertFalse(list(self.home.glob('.keygen-*')))

    def test_nosudo_host_installs_the_pair_into_the_arch_folder(self):
        (self.home / '.local/aarch64').mkdir(parents=True)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        arch_bin = self.home / '.local/aarch64/bin'
        self.assertEqual((arch_bin / 'actl').read_bytes(), ACTL_BODY)
        self.assertIn(f'supervisor_binary = "{arch_bin}/actl-supervisor"\n',
                      (self.config_dir / 'worker.toml').read_text())
        self.assertFalse((self.home / '.local/bin/actl').exists())

    def test_worker_status_reports_the_service_versions_and_connection(self):
        self.assertEqual(self.install().returncode, 0)
        result = self.run_script('worker', 'status')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertIn('worker: node-1 (linux)\n', out)
        self.assertIn(f'service: active, pid {self.svc()["pid"]}\n', out)
        self.assertIn(f'pinned: actl {ACTL_PIN}\n', out)
        self.assertIn(f'installed: actl {ACTL_PIN}, matches the pin\n', out)
        self.assertIn(f'connection: {self.SERVER} (', out)
        self.assertIn('active attempts: 0\n', out)
        self.publish(servers=[self.PUBLIC, self.SERVER])
        self.assertEqual(self.install().returncode, 0)
        self.assertIn(f'connection: {self.PUBLIC}, {self.SERVER} (', self.run_script('worker', 'status').stdout)
        self.assertIn('drain: none\n', out)

    def test_executor_commands(self):
        result = self.fleet('executor', 'probe', ACTL_TASK_ID='0190-test')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('fleet-probe: node-1 task 0190-test', result.stdout)
        outside = self.home / 'not-a-checkout'
        outside.mkdir()
        for command in ['apply', 'pylon-install']:
            result = subprocess.run(['bash', str(SCRIPT), 'executor', command], capture_output=True, text=True,
                                    env=self.env, cwd=outside)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('checkout of the dotfiles', result.stderr)
            self.assertFalse((self.state / 'applied').exists())


class WorkerRefresh(ActlBase):
    """The worker service reads /v1/actl again before each start (task 030 part 3): fleet worker refresh."""

    def setUp(self):
        super().setUp()
        self.enroll_as('node-1')
        self.env['ACTL_STUB_VERSION'] = '0.3.0'
        result = self.run_script('worker', 'install')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.toml = self.config_dir / 'worker.toml'

    def refresh(self, **env):
        return self.run_script('worker', 'refresh', **env)

    def snapshot(self):
        return {f: (f.stat().st_mtime_ns, f.read_bytes()) for f in (self.toml, self.config_dir / 'ca.pem')}

    def leftovers(self):
        return sorted(p.name for p in self.config_dir.iterdir() if p.name not in ('worker.toml', 'ca.pem'))

    def test_refresh_rewrites_only_the_connection_data(self):
        before = self.toml.read_text()
        self.publish(servers=[self.PUBLIC, self.SERVER], tls_first=True)
        result = self.refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.toml.read_text()
        self.assertTrue(after.startswith(self.connection([self.PUBLIC, self.SERVER], tls_first=True) + '\n[worker]\n'))
        self.assertEqual(after.split('\n\n', 1)[1], before.split('\n\n', 1)[1])
        self.assertEqual(self.mode(self.toml), 0o600)
        self.assertEqual(self.leftovers(), [])
        self.assertIn(self.PUBLIC, result.stderr)

    def test_refresh_of_current_data_changes_nothing(self):
        before = self.snapshot()
        result = self.refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('current', result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_refresh_keeps_the_last_good_config_when_the_broker_fails(self):
        before = self.snapshot()
        (self.home / 'actl.json').unlink()
        result = self.refresh()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('kept', result.stderr)
        for bad in [{'server': self.PUBLIC, 'ca_pem': self.CA, 'workers': []},
                    {'server': self.PUBLIC, 'servers': [], 'tls_first': True, 'ca_pem': self.CA, 'workers': []},
                    {'server': self.PUBLIC, 'servers': [self.PUBLIC], 'tls_first': True, 'ca_pem': 'x', 'workers': []}]:
            (self.home / 'actl.json').write_text(json.dumps(bad))
            result = self.refresh()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('kept', result.stderr)
        (self.home / 'actl.json').write_text('{')
        self.assertNotEqual(self.refresh().returncode, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.leftovers(), [])

    def test_refresh_keeps_the_last_good_config_when_actl_refuses_the_new_one(self):
        before = self.snapshot()
        # actl doctor checks the new CA, not the installed one.
        self.publish(servers=[self.PUBLIC], tls_first=True, ca=self.CA.replace('fakeCA', 'refusedCA'))
        result = self.refresh()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('kept', result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.publish(servers=[self.PUBLIC], tls_first=True, ca=self.CA.replace('fakeCA', 'otherCA'))
        (self.home / 'doctor-fails').write_text('')
        result = self.refresh()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('kept', result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.leftovers(), [])

    def test_refresh_follows_the_installed_actl(self):
        self.publish(servers=[self.PUBLIC], tls_first=True)
        result = self.refresh(ACTL_STUB_VERSION='0.2.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.toml.read_text().startswith(self.connection([self.PUBLIC]) + '\n[worker]\n'))
        result = self.refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.toml.read_text().startswith(self.connection([self.PUBLIC], tls_first=True) + '\n'))

    def test_refresh_keeps_a_saved_server_override(self):
        tunnel = 'tls://127.0.0.1:38910'
        self.assertEqual(self.run_script('worker', 'install', '--server', tunnel).returncode, 0)
        self.publish(servers=[self.PUBLIC, self.SERVER], tls_first=True)
        result = self.refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.toml.read_text().startswith(self.connection([tunnel], tls_first=True) + '\n'))

    def test_refresh_replaces_a_changed_ca(self):
        other = self.CA.replace('fakeCA', 'otherCA')
        self.publish(ca=other)
        result = self.refresh()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.config_dir / 'ca.pem').read_text(), other)
        self.assertEqual(self.mode(self.config_dir / 'ca.pem'), 0o600)
        self.assertEqual(self.leftovers(), [])
        # The installed file names the installed CA, not the copy that doctor checked.
        self.assertTrue(self.toml.read_text().startswith(self.connection([self.SERVER], tls_first=False) + '\n'))

    def test_refresh_without_an_installed_worker_writes_nothing(self):
        self.toml.unlink()
        self.publish(servers=[self.PUBLIC])
        result = self.refresh()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.toml.exists())
        self.assertEqual(self.leftovers(), [])

    def test_worker_run_refreshes_then_becomes_the_worker(self):
        # launchd has no ExecStartPre: the agent runs fleet worker run, which refreshes and then execs actl,
        # so the worker keeps the process ID that launchd and the drain check see. The exec must not
        # leave the refresh's scratch folder behind: a launchd agent starts often.
        tmp = self.home / 'tmp'
        tmp.mkdir()
        self.env['TMPDIR'] = str(tmp)
        self.publish(servers=[self.PUBLIC], tls_first=True)
        proc = subprocess.Popen(['bash', str(self.script), 'worker', 'run'], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, err)
        run = json.loads((self.home / 'worker-run.json').read_text())
        self.assertEqual(run['pid'], proc.pid)
        self.assertEqual(run['args'], ['--config', str(self.toml), 'worker'])
        self.assertTrue(self.toml.read_text().startswith(self.connection([self.PUBLIC], tls_first=True) + '\n'))
        # A failed refresh still starts the worker, with the last good configuration.
        (self.home / 'worker-run.json').unlink()
        (self.home / 'actl.json').unlink()
        before = self.snapshot()
        result = self.run_script('worker', 'run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('kept', result.stderr)
        self.assertTrue((self.home / 'worker-run.json').exists())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(tmp.iterdir()), [])


# Stubs for the executors (task 029 part 5). curl plays the broker and, for --unix-socket requests,
# a pylon that answers only after a restart ($HOME/pylon-running), and only from the STATUS_AFTER-th
# poll on. systemctl and launchctl restart that pylon. ssh-add lists $HOME/agent-keys.
EXECUTOR_CURL = r'''#!/usr/bin/env python3
import json, os, shutil, sys, time
from pathlib import Path
home = Path(os.environ['HOME'])
a = sys.argv[1:]
with open(home / 'curl.log', 'a') as f:
    f.write(json.dumps(a) + '\n')
def opt(name):
    return a[a.index(name) + 1] if name in a else None
url = next(x for x in a if x.startswith('http'))
if opt('--unix-socket'):
    with open(home / 'sockets.log', 'a') as f:
        f.write(opt('--unix-socket') + ' ' + url + '\n')
    if not (home / 'pylon-running').exists():
        sys.exit(7)
    if url.endswith('/v1/status'):
        polls = home / 'status-polls'
        n = int(polls.read_text()) + 1 if polls.exists() else 1
        polls.write_text(str(n))
        if n < int(os.environ.get('STATUS_AFTER', '1')):
            sys.exit(7)
        print((home / 'pylon-status.json').read_text())
        sys.exit(0)
    if url.endswith('/v1/flush'):
        print('{"flushed": 2}')
        sys.exit(0)
    if '/v1/secrets?ref=' in url:
        time.sleep(float(os.environ.get('SECRET_DELAY', '0')))
        value = (home / 'selftest').read_text() if (home / 'selftest').exists() else 'hf_value'
        if value == 'refused':
            sys.exit(22)
        sys.stdout.write(value)
        sys.exit(0)
    sys.exit(22)
if '/v1/artifacts/pylon/' in url:
    shutil.copy(home / 'body', opt('-o'))
    sys.exit(0)
sys.exit(22)
'''
EXECUTOR_RESTART = r'''#!/bin/sh
printf '%s %s\n' "$(basename "$0")" "$*" >> "$HOME/scheduler.log"
case "$*" in
  *"restart fleet-agent.service"*|*"kickstart -k gui/"*/dev.fleet.agent)
    [ -e "$HOME/restart-fails" ] && exit 5
    if [ -e "$HOME/restart-hangs" ]; then echo $$ > "$HOME/restart.pid"; exec sleep 60; fi
    rm -f "$HOME/status-polls"; : > "$HOME/pylon-running" ;;
esac
exit 0
'''
SSH_ADD_STUB = r'''#!/bin/sh
printf '%s %s\n' "$SSH_AUTH_SOCK" "$*" >> "$HOME/ssh-add.log"
if [ -f "$HOME/agent-hangs" ]; then echo $$ > "$HOME/ssh-add.pid"; exec sleep 60; fi
n=$(($(cat "$HOME/key-lists" 2>/dev/null || echo 0) + 1)); echo $n > "$HOME/key-lists"
[ -f "$HOME/agent-keys" ] && [ $n -ge "${KEYS_AFTER:-1}" ] || { echo 'The agent has no identities.'; exit 1; }
cat "$HOME/agent-keys"
'''


class Executors(FleetBase):
    """fleet executor apply and pylon-install, run as the worker runs them: from a depth-1 checkout of
    a dotfiles commit, with that commit's fleet script."""
    BODY = b'\x7fELF fake pylon 0.2.0'

    def setUp(self):
        super().setUp()
        for name, body in [('curl', EXECUTOR_CURL), ('systemctl', EXECUTOR_RESTART), ('launchctl', EXECUTOR_RESTART),
                           ('ssh-add', SSH_ADD_STUB),
                           ('uname', '#!/bin/sh\ncase "$1" in -m) echo "${FAKE_ARCH:-aarch64}" ;; '
                                     '*) echo "${FAKE_OS:-Linux}" ;; esac\n')]:
            (self.home / 'bin' / name).write_text(body)
            (self.home / 'bin' / name).chmod(0o700)
        (self.home / 'body').write_bytes(self.BODY)
        self.enroll()
        self.origin = self.home / 'dotfiles'
        self.git(self.origin.parent, 'init', '-q', '-b', 'main', str(self.origin))
        self.checkouts = 0
        self.applied = self.state / 'applied'
        self.set_status('0.2.0')
        (self.home / 'agent-keys').write_text('ssh-ed25519 AAAAC3Nza fleet agent-signing\n'
                                              'ssh-ed25519 AAAAC3Nzb fleet agent-auth\n')

    def git(self, cwd, *args, **env):
        return subprocess.run(['git', '-c', 'user.name=T', '-c', 'user.email=t@example.com', *args], cwd=cwd,
                              check=True, capture_output=True, text=True, env=dict(self.env, **env)).stdout.strip()

    def set_status(self, version):
        status = {'entries': 0, 'ttl': 300}
        if version is not None:
            status['version'] = version
        (self.home / 'pylon-status.json').write_text(json.dumps(status))

    def commit(self, when, version='0.2.0', marker=''):
        """A dotfiles commit whose fleet script pins pylon VERSION with the fake binary's checksum.
        WHEN is the committer time in Unix seconds. Returns the commit."""
        text = SCRIPT.read_text()
        text = re.sub(r'^PYLON_VERSION=\S+$', f'PYLON_VERSION={version}', text, flags=re.M)
        good = hashlib.sha256(self.BODY).hexdigest()
        for target in ('linux_aarch64', 'darwin_arm64'):
            text = re.sub(rf'^(PYLON_SHA256_{target}=)\S+$', r'\g<1>' + good, text, flags=re.M)
        files = {'dot_local/bin/executable_fleet': text + f'# {marker}\n',
                 'dot_local/bin/executable_fleet-ssh-keygen': f'#!/bin/sh\n# keygen {marker}\n'}
        for rel, body in files.items():
            (self.origin / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.origin / rel).write_text(body)
        stamp = f'@{when} +0000'
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '-q', '--allow-empty', '-m', f'commit {marker}',
                 GIT_COMMITTER_DATE=stamp, GIT_AUTHOR_DATE=stamp)
        sha = self.git(self.origin, 'rev-parse', 'HEAD')
        self.git(self.origin, 'tag', f't{sha[:12]}')
        return sha

    def checkout(self, sha):
        """A depth-1 checkout of SHA, as the worker fetches a task's commit."""
        self.checkouts += 1
        wt = self.home / f'attempt-{self.checkouts}'
        self.git(self.home, 'init', '-q', str(wt))
        self.git(wt, 'fetch', '-q', '--depth', '1', f'file://{self.origin}', f'refs/tags/t{sha[:12]}')
        self.git(wt, 'checkout', '-q', 'FETCH_HEAD')
        self.assertEqual(self.git(wt, 'rev-list', '--count', 'HEAD'), '1')
        return wt

    def executor(self, command, sha, **env):
        return subprocess.run(['bash', 'dot_local/bin/executable_fleet', 'executor', command], cwd=self.checkout(sha),
                              capture_output=True, text=True, timeout=120, env=dict(self.env, **dict({'FLEET_PYLON_WAIT': '3'}, **env)))

    def record(self):
        return dict((l.split()[0], l.split()[1:]) for l in self.applied.read_text().splitlines()) \
            if self.applied.exists() else {}

    def targets(self):
        return [self.home / '.local/bin/fleet', self.home / '.local/bin/fleet-ssh-keygen']

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) if p.exists() else None
                for p in self.targets() + [self.applied, self.home / '.local/bin/pylon']}

    def scheduler(self):
        log = self.home / 'scheduler.log'
        return log.read_text().splitlines() if log.exists() else []

    def downloads(self):
        log = self.home / 'curl.log'
        return [l for l in log.read_text().splitlines() if '/v1/artifacts/' in l] if log.exists() else []


class ExecutorApply(Executors):
    def test_apply_installs_the_fleet_files_of_the_commit_and_records_it(self):
        sha = self.commit(1_700_000_000, marker='one')
        result = self.executor('apply', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        fleet, keygen = self.targets()
        self.assertTrue(fleet.read_text().endswith('# one\n'))
        self.assertEqual(keygen.read_text(), '#!/bin/sh\n# keygen one\n')
        self.assertEqual((self.mode(fleet), self.mode(keygen)), (0o755, 0o755))
        self.assertEqual(self.record(), {'fleet-apply': [sha, '1700000000']})
        self.assertEqual(self.mode(self.applied), 0o600)
        self.assertEqual([p.name for p in self.state.iterdir() if p.name.startswith('.applied')], [])
        self.assertEqual([p.name for p in (self.home / '.local/bin').iterdir() if p.name.startswith('.')], [])
        self.assertIn(sha[:12], result.stdout)

    def test_the_same_commit_again_is_a_no_op(self):
        sha = self.commit(1_700_000_000, marker='one')
        self.assertEqual(self.executor('apply', sha).returncode, 0)
        before = self.snapshot()
        result = self.executor('apply', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('already', result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_the_same_commit_again_repairs_drift(self):
        sha = self.commit(1_700_000_000, marker='one')
        self.assertEqual(self.executor('apply', sha).returncode, 0)
        fleet, keygen = self.targets()
        good = fleet.read_bytes()
        fleet.write_text('#!/bin/sh\n# edited by hand\n')
        keygen.chmod(0o644)
        record = self.applied.read_bytes()
        result = self.executor('apply', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fleet.read_bytes(), good)
        self.assertEqual((self.mode(fleet), self.mode(keygen)), (0o755, 0o755))
        self.assertEqual(self.applied.read_bytes(), record)
        self.assertIn(f'installed {fleet}', result.stdout)

    def test_a_script_that_does_not_parse_changes_nothing(self):
        good = self.commit(1_700_000_000, marker='one')
        self.assertEqual(self.executor('apply', good).returncode, 0)
        before = self.snapshot()
        bad = self.commit(1_700_000_100, marker='two\nif then (')
        result = self.executor('apply', bad)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not parse', result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual([p.name for p in (self.home / '.local/bin').iterdir() if p.name.startswith('.')], [])

    def test_a_newer_commit_applies(self):
        old = self.commit(1_700_000_000, marker='one')
        new = self.commit(1_700_000_100, marker='two')
        self.assertEqual(self.executor('apply', old).returncode, 0)
        result = self.executor('apply', new)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.targets()[0].read_text().endswith('# two\n'))
        self.assertEqual(self.record(), {'fleet-apply': [new, '1700000100']})

    def test_an_older_commit_is_refused_without_changing_a_file(self):
        old = self.commit(1_700_000_000, marker='one')
        new = self.commit(1_700_000_100, marker='two')
        self.assertEqual(self.executor('apply', new).returncode, 0)
        before = self.snapshot()
        result = self.executor('apply', old)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('older than', result.stderr)
        self.assertIn(new[:12], result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_unchanged_files_keep_their_time(self):
        one = self.commit(1_700_000_000, marker='same')
        self.assertEqual(self.executor('apply', one).returncode, 0)
        before = {p: p.stat().st_mtime_ns for p in self.targets()}
        two = self.commit(1_700_000_100, marker='same')
        self.assertEqual(self.executor('apply', two).returncode, 0)
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.targets()}, before)
        self.assertEqual(self.record()['fleet-apply'][0], two)

    def test_a_held_fence_lock_fails_in_time(self):
        sha = self.commit(1_700_000_000)
        self.state.mkdir(parents=True, exist_ok=True)
        with open(self.state / 'applied.lock', 'a') as lock:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
            started = time.monotonic()
            result = self.executor('apply', sha, FLEET_FENCE_WAIT='2')
            self.assertLess(time.monotonic() - started, 20)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fence lock', result.stderr)
        self.assertIn('FLEET_FENCE_WAIT', result.stderr)
        self.assertFalse(self.targets()[0].exists())
        self.assertEqual(self.record(), {})

    def test_apply_removes_temporary_files_left_by_a_killed_apply(self):
        sha = self.commit(1_700_000_000, marker='one')
        bin_dir = self.home / '.local/bin'
        bin_dir.mkdir(parents=True)
        stale = bin_dir / '.fleet-apply.Ab12Cd'
        stale.write_text('#!/bin/sh\n')
        other = bin_dir / '.fleet-apply-notes'
        other.write_text('not ours')
        result = self.executor('apply', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(stale.exists())
        self.assertTrue(other.exists())

    def test_a_malformed_record_stops_the_executor(self):
        sha = self.commit(1_700_000_000)
        self.state.mkdir(parents=True, exist_ok=True)
        self.applied.write_text('fleet-apply not-a-commit\n')
        result = self.executor('apply', sha)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(self.applied), result.stderr)
        self.assertFalse(self.targets()[0].exists())

    def test_each_executor_has_its_own_fence(self):
        # pylon-install at a commit does not apply the fleet files, so it must not turn a later
        # fleet-apply at the same commit into a repeat; and a fleet-apply of a newer commit must not
        # make a release's pylon-install of an older pin commit stale.
        old = self.commit(1_700_000_000, marker='one')
        new = self.commit(1_700_000_100, marker='two')
        self.assertEqual(self.executor('pylon-install', old).returncode, 0)
        result = self.executor('apply', old)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.targets()[0].exists())
        self.assertEqual(self.executor('apply', new).returncode, 0)
        self.assertEqual(self.record(), {'fleet-apply': [new, '1700000100'], 'pylon-install': [old, '1700000000']})


# cmp runs in executor_apply after the fence lock is taken. With $HOLD set, it waits for
# $HOME/release, so a test holds one executor inside the lock while another starts.
HOLDING_CMP = r'''#!/bin/sh
echo "$PWD" >> "$HOME/cmp.log"
if [ -n "$HOLD" ]; then
  : > "$HOME/holding"
  i=0; while [ ! -f "$HOME/release" ] && [ $i -lt 300 ]; do sleep 0.1; i=$((i + 1)); done
fi
exec /usr/bin/cmp "$@"
'''


class ExecutorConcurrency(Executors):
    def start(self, command, sha, **env):
        return subprocess.Popen(['bash', 'dot_local/bin/executable_fleet', 'executor', command], cwd=self.checkout(sha),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=dict(self.env, **dict({'FLEET_PYLON_WAIT': '3'}, **env)))

    def wait_for(self, path):
        for _ in range(200):
            if path.exists():
                return
            time.sleep(0.05)
        self.fail(f'{path} did not appear')

    def race(self, first, second):
        """Run FIRST and hold it inside the fence lock, start SECOND, check that SECOND waits for the lock,
        then let FIRST go. Returns both results as (returncode, stdout, stderr)."""
        (self.home / 'bin/cmp').write_text(HOLDING_CMP)
        (self.home / 'bin/cmp').chmod(0o700)
        a = self.start('apply', first, HOLD='1')
        self.wait_for(self.home / 'holding')
        b = self.start('apply', second)
        time.sleep(1.5)
        self.assertIsNone(b.poll())
        self.assertEqual(len((self.home / 'cmp.log').read_text().splitlines()), 1)
        (self.home / 'release').write_text('')
        out = []
        for proc in (a, b):
            stdout, stderr = proc.communicate(timeout=60)
            out.append((proc.returncode, stdout, stderr))
        return out

    def test_an_older_commit_that_waits_for_a_newer_one_is_refused(self):
        old = self.commit(1_700_000_000, marker='one')
        new = self.commit(1_700_000_100, marker='two')
        (rc_new, _, err_new), (rc_old, _, err_old) = self.race(new, old)
        self.assertEqual(rc_new, 0, err_new)
        self.assertNotEqual(rc_old, 0)
        self.assertIn('older than', err_old)
        self.assertTrue(self.targets()[0].read_text().endswith('# two\n'))
        self.assertEqual(self.record(), {'fleet-apply': [new, '1700000100']})

    def test_a_newer_commit_that_waits_for_an_older_one_applies_after_it(self):
        old = self.commit(1_700_000_000, marker='one')
        new = self.commit(1_700_000_100, marker='two')
        (rc_old, _, err_old), (rc_new, _, err_new) = self.race(old, new)
        self.assertEqual((rc_old, rc_new), (0, 0), err_old + err_new)
        self.assertTrue(self.targets()[0].read_text().endswith('# two\n'))
        self.assertEqual(self.record(), {'fleet-apply': [new, '1700000100']})


# python3 for the fence record: with $KILL_AT_RECORD set, it kills the executor (its parent) with
# SIGKILL before the record is written, as a crash or a power loss between apply and record would.
KILLING_PYTHON = r'''#!/bin/sh
if [ "$3" = fence-record ] && [ -n "$KILL_AT_RECORD" ]; then kill -9 $PPID; exit 1; fi
exec {python} "$@"
'''


class ExecutorInterrupted(Executors):
    def killed_before_record(self, command, sha):
        tools = self.home / 'kill-bin'
        tools.mkdir(exist_ok=True)
        (tools / 'python3').write_text(KILLING_PYTHON.format(python=sys.executable))
        (tools / 'python3').chmod(0o700)
        result = self.executor(command, sha, KILL_AT_RECORD='1', PATH=f"{tools}:{self.env['PATH']}")
        self.assertEqual(result.returncode, -9)
        self.assertNotIn(command, self.record())

    def test_fleet_apply_killed_before_its_record_applies_and_records_on_rerun(self):
        sha = self.commit(1_700_000_000, marker='one')
        self.killed_before_record('apply', sha)
        self.assertTrue(self.targets()[0].read_text().endswith('# one\n'))
        self.targets()[1].unlink()
        result = self.executor('apply', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'applied {sha[:12]}', result.stdout)
        self.assertEqual(self.targets()[1].read_text(), '#!/bin/sh\n# keygen one\n')
        self.assertEqual(self.record(), {'fleet-apply': [sha, '1700000000']})

    def test_pylon_install_killed_before_its_record_installs_and_records_on_rerun(self):
        sha = self.commit(1_700_000_000)
        self.killed_before_record('pylon-install', sha)
        self.assertEqual(self.scheduler().count('systemctl --user restart fleet-agent.service'), 1)
        result = self.executor('pylon-install', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'installed {sha[:12]}', result.stdout)
        self.assertEqual(self.scheduler().count('systemctl --user restart fleet-agent.service'), 2)
        self.assertEqual(self.record(), {'pylon-install': [sha, '1700000000']})


class ExecutorPylonInstall(Executors):
    def test_install_restarts_and_proves_the_running_daemon(self):
        sha = self.commit(1_700_000_000)
        result = self.executor('pylon-install', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / '.local/bin/pylon').read_bytes(), self.BODY)
        (download,) = self.downloads()
        self.assertIn('/v1/artifacts/pylon/0.2.0/linux-aarch64', download)
        self.assertIn('systemctl --user restart fleet-agent.service', self.scheduler())
        runtime = self.env['XDG_RUNTIME_DIR']
        self.assertIn(f'{runtime}/fleet-secrets.sock http://pylon/v1/status',
                      (self.home / 'sockets.log').read_text().splitlines())
        sockets = (self.home / 'sockets.log').read_text().splitlines()
        self.assertIn(f'{runtime}/fleet-secrets.sock http://pylon/v1/secrets?ref=op%3A%2F%2FFleet%2FHuggingFace%2Fcredential',
                      sockets)
        secret_calls = [json.loads(l) for l in (self.home / 'curl.log').read_text().splitlines() if '/v1/secrets' in l]
        self.assertEqual(len(secret_calls), 1)
        self.assertIn('--max-time', secret_calls[0])
        self.assertIn('--unix-socket', secret_calls[0])
        self.assertNotIn('hf_value', result.stdout + result.stderr)
        self.assertEqual((self.home / 'ssh-add.log').read_text().splitlines()[-1], f'{runtime}/fleet-agent.sock -L')
        self.assertIn('pylon 0.2.0', result.stdout)
        self.assertIn('2 agent keys', result.stdout)
        self.assertEqual(self.record(), {'pylon-install': [sha, '1700000000']})

    def test_the_pins_come_from_the_task_commit(self):
        sha = self.commit(1_700_000_000, version='0.3.0')
        self.set_status('0.3.0')
        result = self.executor('pylon-install', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('/v1/artifacts/pylon/0.3.0/linux-aarch64', self.downloads()[0])

    def test_a_current_binary_still_restarts_and_is_checked(self):
        one = self.commit(1_700_000_000, marker='one')
        self.assertEqual(self.executor('pylon-install', one).returncode, 0)
        two = self.commit(1_700_000_100, marker='two')
        result = self.executor('pylon-install', two)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.downloads()), 1)
        self.assertEqual(self.scheduler().count('systemctl --user restart fleet-agent.service'), 2)

    def test_the_status_check_waits_for_startup(self):
        sha = self.commit(1_700_000_000)
        result = self.executor('pylon-install', sha, STATUS_AFTER='3')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'status-polls').read_text(), '3')

    def failed(self, result, message):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertNotIn('pylon-install', self.record())

    def test_a_daemon_with_another_version_fails(self):
        self.set_status('0.1.9')
        self.failed(self.executor('pylon-install', self.commit(1_700_000_000)), "reports version '0.1.9'")

    def test_a_status_without_a_version_fails(self):
        self.set_status(None)
        self.failed(self.executor('pylon-install', self.commit(1_700_000_000)), 'no version')

    def test_a_daemon_that_does_not_answer_fails(self):
        sha = self.commit(1_700_000_000)
        self.failed(self.executor('pylon-install', sha, STATUS_AFTER='99', FLEET_PYLON_WAIT='2'), 'does not answer')

    def test_a_failed_restart_fails(self):
        (self.home / 'restart-fails').write_text('')
        self.failed(self.executor('pylon-install', self.commit(1_700_000_000)), 'could not restart the fleet agent')

    def test_a_failed_secret_check_fails(self):
        (self.home / 'selftest').write_text('refused')
        self.failed(self.executor('pylon-install', self.commit(1_700_000_000)), 'op://Fleet/HuggingFace/credential')

    def test_an_empty_secret_fails(self):
        (self.home / 'selftest').write_text('')
        self.failed(self.executor('pylon-install', self.commit(1_700_000_000)), 'empty')

    def test_the_secret_check_does_not_fall_back_to_the_broker(self):
        (self.home / 'selftest').write_text('refused')
        self.failed(self.executor('pylon-install', self.commit(1_700_000_000)), 'secrets socket')
        broker = [l for l in (self.home / 'curl.log').read_text().splitlines() if '/v1/secrets' in l and 'unix-socket' not in l]
        self.assertEqual(broker, [])

    def test_the_secret_reference_can_be_overridden(self):
        sha = self.commit(1_700_000_000)
        result = self.executor('pylon-install', sha, FLEET_SELFTEST_REF='op://Fleet/Other item/password')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ref=op%3A%2F%2FFleet%2FOther%20item%2Fpassword', (self.home / 'sockets.log').read_text())

    def test_an_agent_without_keys_fails(self):
        (self.home / 'agent-keys').unlink()
        self.failed(self.executor('pylon-install', self.commit(1_700_000_000)), 'the fleet agent lists no keys')

    def test_a_repeat_is_harmless_and_an_older_commit_changes_nothing(self):
        old = self.commit(1_700_000_000, version='0.1.0', marker='old')
        new = self.commit(1_700_000_100, marker='new')
        self.assertEqual(self.executor('pylon-install', new).returncode, 0)
        before, restarts, downloads = self.snapshot(), len(self.scheduler()), len(self.downloads())
        result = self.executor('pylon-install', new)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('already', result.stdout)
        result = self.executor('pylon-install', old)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('older than', result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((len(self.scheduler()), len(self.downloads())), (restarts, downloads))

    def test_a_repeat_proves_the_running_daemon_without_a_restart(self):
        sha = self.commit(1_700_000_000)
        self.assertEqual(self.executor('pylon-install', sha).returncode, 0)
        restarts, downloads = len(self.scheduler()), len(self.downloads())
        polls = len((self.home / 'sockets.log').read_text().splitlines())
        result = self.executor('pylon-install', sha)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('already', result.stdout)
        self.assertGreater(len((self.home / 'sockets.log').read_text().splitlines()), polls)
        self.assertEqual((len(self.scheduler()), len(self.downloads())), (restarts, downloads))

    def test_a_repeat_fails_when_the_running_daemon_is_not_the_pin(self):
        # Delivery is at least once: a repeat must not report success for a daemon that a later
        # change replaced or stopped.
        sha = self.commit(1_700_000_000)
        self.assertEqual(self.executor('pylon-install', sha).returncode, 0)
        restarts = len(self.scheduler())
        self.set_status('0.1.9')
        result = self.executor('pylon-install', sha)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reports version '0.1.9'", result.stderr)
        self.assertEqual(len(self.scheduler()), restarts)
        self.assertEqual(self.record(), {'pylon-install': [sha, '1700000000']})

    def test_a_slow_secret_does_not_take_the_time_for_the_keys(self):
        # The secret has its own 30 seconds. The key check has its own FLEET_PYLON_WAIT after it.
        result = self.executor('pylon-install', self.commit(1_700_000_000), FLEET_PYLON_WAIT='3',
                               SECRET_DELAY='4', KEYS_AFTER='2')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.home / 'key-lists').read_text().strip(), '2')

    def test_a_hung_restart_fails_in_time_and_leaves_no_process(self):
        (self.home / 'restart-hangs').write_text('')
        started = time.monotonic()
        result = self.executor('pylon-install', self.commit(1_700_000_000), FLEET_RESTART_WAIT='2')
        self.assertLess(time.monotonic() - started, 20)
        self.failed(result, 'could not restart the fleet agent')
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.home / 'restart.pid').read_text()), 0)

    def test_a_wait_that_is_not_a_positive_number_is_refused(self):
        for name in ('FLEET_RESTART_WAIT', 'FLEET_FENCE_WAIT', 'FLEET_PYLON_WAIT'):
            for value in ('0', 'abc', '-1'):
                with self.subTest(name=name, value=value):
                    result = self.executor('pylon-install', self.commit(1_700_000_000), **{name: value})
                    self.failed(result, f'{name} must be a whole number of seconds more than 0')
                    self.assertEqual(self.scheduler(), [])

    def test_the_download_has_a_time_limit(self):
        self.assertEqual(self.executor('pylon-install', self.commit(1_700_000_000)).returncode, 0)
        (download,) = self.downloads()
        self.assertIn('--connect-timeout', json.loads(download))
        self.assertIn('--max-time', json.loads(download))

    def without_timeout(self):
        """A PATH with every command of this one except timeout, as on a Mac without coreutils."""
        tools = self.home / 'no-timeout-bin'
        tools.mkdir()
        for d in self.env['PATH'].split(':'):
            if not os.path.isdir(d) or Path(d) == self.home / 'bin':
                continue
            for entry in os.scandir(d):
                if entry.name not in ('timeout', 'gtimeout') and not (tools / entry.name).exists():
                    (tools / entry.name).symlink_to(entry.path)
        return f"{self.home / 'bin'}:{tools}"

    def check_a_hung_agent(self, **env):
        (self.home / 'agent-hangs').write_text('')
        started = time.monotonic()
        result = self.executor('pylon-install', self.commit(1_700_000_000), FLEET_PYLON_WAIT='2', **env)
        self.assertLess(time.monotonic() - started, 20)
        self.failed(result, 'the fleet agent lists no keys')
        pid = int((self.home / 'ssh-add.pid').read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_a_hung_agent_fails_in_time_and_leaves_no_process(self):
        self.check_a_hung_agent()

    def test_a_hung_agent_fails_in_time_without_timeout(self):
        self.check_a_hung_agent(PATH=self.without_timeout())

    def test_macos_restarts_the_launchd_agent(self):
        sha = self.commit(1_700_000_000)
        result = self.executor('pylon-install', sha, FAKE_OS='Darwin', FAKE_ARCH='arm64')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'launchctl kickstart -k gui/{os.getuid()}/dev.fleet.agent', self.scheduler())
        self.assertIn(f'{self.home}/.ssh/fleet/secrets.sock http://pylon/v1/status',
                      (self.home / 'sockets.log').read_text().splitlines())


class ActlClient(ActlBase):
    def setUp(self):
        super().setUp()
        self.enroll_as('laptop-1')
        self.env['FLEET_ACTL'] = str(self.bin / 'actl')

    def test_client_init_creates_the_seed_once_and_prints_only_the_public_key(self):
        result = self.fleet('actl', 'client-init')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f'U{"A" * 55}\n')
        seed = self.state / 'actl/client.seed'
        self.assertEqual(self.mode(seed), 0o600)
        self.assertEqual(self.mode(seed.parent), 0o700)
        again = self.fleet('actl', 'client-init')
        self.assertEqual((again.returncode, again.stdout), (0, result.stdout), again.stderr)
        self.assertEqual(len(list(self.home.glob('.keygen-*'))), 1)
        self.assertNotIn('SUAPRIVATESEEDSENTINEL', result.stdout + result.stderr + again.stdout + again.stderr)
        seed.chmod(0o640)
        self.assertNotEqual(self.fleet('actl', 'client-init').returncode, 0)

    def test_client_config_renders_from_the_broker(self):
        self.assertNotEqual(self.fleet('actl', 'client-config').returncode, 0)
        self.assertEqual(self.fleet('actl', 'client-init').returncode, 0)
        result = self.fleet('actl', 'client-config')
        self.assertEqual(result.returncode, 0, result.stderr)
        h = str(self.home)
        self.assertEqual((self.config_dir / 'client.toml').read_text(),
                         f'[connection]\nservers = ["{self.SERVER}"]\nca_certificate = "{h}/.config/fleet/actl/ca.pem"\n'
                         f'seed_file = "{h}/.local/state/fleet/actl/client.seed"\nprincipal = "client.cli"\n')
        self.assertEqual((self.config_dir / 'ca.pem').read_text(), self.CA)

    def test_client_config_rewrites_an_existing_config_and_keeps_its_mode(self):
        self.assertEqual(self.fleet('actl', 'client-init').returncode, 0)
        self.assertEqual(self.fleet('actl', 'client-config').returncode, 0)
        toml = self.config_dir / 'client.toml'
        toml.chmod(0o640)
        self.publish(servers=[self.PUBLIC, self.SERVER], tls_first=True)
        result = self.fleet('actl', 'client-config', ACTL_STUB_VERSION='0.3.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(toml.read_text(), self.connection([self.PUBLIC, self.SERVER], principal='client.cli',
                                                           seed='client.seed', tls_first=True))
        self.assertEqual(self.mode(toml), 0o640)
        self.assertEqual(sorted(p.name for p in self.config_dir.iterdir()), ['ca.pem', 'client.toml'])

    def test_client_commands_fail_clearly_without_the_actl_pins(self):
        del self.env['FLEET_ACTL']
        result = subprocess.run(['bash', str(unpinned_script(self.home)), 'actl', 'client-init'],
                                capture_output=True, text=True, env=self.env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('actl is not pinned', result.stderr)


# An ssh stub. The worker host answers `fleet worker install` with $INSTALL_LINE. The controller
# records --add-worker and adds the worker to the controller state that the actl stub lists.
# $HOME/fail-install and $HOME/fail-add-worker make that step fail.
SSH_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
home = Path(os.environ['HOME'])
a = sys.argv[1:]
with open(home / 'ssh.log', 'a') as f:
    f.write(json.dumps(a) + '\n')
host, command = a[-2], a[-1]
if 'fleet worker install' in command:
    if (home / 'fail-install').exists():
        sys.exit('install failed on ' + host)
    print('installed actl 0.2.0', file=sys.stderr)
    print(os.environ['INSTALL_LINE'])
    sys.exit(0)
if '--add-worker' in command:
    if (home / 'fail-add-worker').exists():
        sys.exit('provision.py: reload failed')
    spec = command.split('--add-worker ')[1].split()[0]
    state_path = home / 'controller.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    workers = state.setdefault('workers', [])
    if spec.split('=')[0] not in workers and not (home / 'worker-offline').exists():
        workers.append(spec.split('=')[0])
    state_path.write_text(json.dumps(state))
    sys.exit(0)
sys.exit('unexpected ssh ' + ' '.join(a))
'''


class WorkerEnroll(ActlBase):
    KEY = 'U' + 'K' * 55

    def setUp(self):
        super().setUp()
        self.enroll_as('laptop-1')
        self.env['FLEET_ACTL'] = str(self.bin / 'actl')
        (self.bin / 'ssh').write_text(SSH_STUB)
        (self.bin / 'ssh').chmod(0o700)
        self.repo = self.home / 'fleet-config'
        (self.repo / 'broker').mkdir(parents=True)
        self.roster = self.repo / 'broker/actl.json'
        self.roster.write_text(json.dumps({'server': self.SERVER, 'ca_pem': self.CA, 'workers': []}, indent=2) + '\n')
        self.assertEqual(self.fleet('actl', 'client-init').returncode, 0)
        self.env['INSTALL_LINE'] = f'brev-x86-cpu=linux:{self.KEY}'

    def enroll_worker(self, *extra, **env):
        return self.fleet('worker', 'enroll', 'bb', '--fleet-config', str(self.repo), '--timeout', '3', *extra, **env)

    def ssh_calls(self):
        return [json.loads(l) for l in (self.home / 'ssh.log').read_text().splitlines()]

    def test_enroll_uses_the_worker_id_from_the_install_line_not_the_alias(self):
        result = self.enroll_worker()
        self.assertEqual(result.returncode, 0, result.stderr)
        install, add = self.ssh_calls()
        self.assertEqual(install[-2:], ['bb', '~/.local/bin/fleet worker install'])
        # The controller moved to fleet-command in task 031.
        self.assertEqual(add[-2], 'fleet-command')
        self.assertIn('sudo -n ~/repos/agentic-control-fleet/scripts/provision.py --config /etc/actl-fleet/deployment.json '
                      f'--environment prod --add-worker brev-x86-cpu=linux:{self.KEY}', add[-1])
        self.assertEqual(json.loads(self.roster.read_text())['workers'], [{'id': 'brev-x86-cpu', 'os': 'linux'}])
        self.assertIn('bb is the worker brev-x86-cpu', result.stdout)
        self.assertIn('commit broker/actl.json', result.stdout)
        self.assertIn('brev-x86-cpu is connected', result.stdout)

    def test_a_host_or_controller_that_looks_like_an_option_is_refused(self):
        for args in (['-oProxyCommand'], ['bb', '--controller', '-oProxyCommand'], ['.bb'], ['bb', '--controller', '_x']):
            with self.subTest(args):
                result = self.fleet('worker', 'enroll', *args, '--fleet-config', str(self.repo), '--timeout', '3')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('invalid', result.stderr)
        self.assertFalse((self.home / 'ssh.log').exists())

    def test_ssh_gets_the_host_after_the_end_of_options(self):
        self.assertEqual(self.enroll_worker().returncode, 0)
        for call in self.ssh_calls():
            self.assertEqual(call[-3], '--', call)

    def test_controller_and_provisioner_are_configurable(self):
        result = self.enroll_worker('--controller', 'ctl-host', '--provisioner', '/srv/actl')
        self.assertEqual(result.returncode, 0, result.stderr)
        add = self.ssh_calls()[1]
        self.assertEqual(add[-2], 'ctl-host')
        self.assertIn('sudo -n /srv/actl/scripts/provision.py ', add[-1])
        self.assertNotEqual(self.enroll_worker('--provisioner', '/srv/$(x)').returncode, 0)

    def test_each_step_can_be_interrupted_and_run_again(self):
        steps = [('install', self.home / 'fail-install', 'install failed'),
                 ('add-worker', self.home / 'fail-add-worker', '--add-worker'),
                 ('roster', self.roster, 'actl.json'),
                 ('wait', self.home / 'worker-offline', 'not connected')]
        for step, marker, message in steps:
            with self.subTest(step):
                (self.home / 'controller.json').unlink(missing_ok=True)
                if step == 'roster':
                    saved = self.roster.read_text()
                    self.roster.unlink()
                else:
                    marker.write_text('')
                result = self.enroll_worker()
                self.assertNotEqual(result.returncode, 0, step)
                self.assertIn(message, result.stderr, step)
                if step == 'roster':
                    self.roster.write_text(saved)
                else:
                    marker.unlink()
                result = self.enroll_worker()
                self.assertEqual(result.returncode, 0, f'{step}: {result.stderr}')
                self.assertEqual(json.loads(self.roster.read_text())['workers'],
                                 [{'id': 'brev-x86-cpu', 'os': 'linux'}], step)

    def test_roster_refuses_an_id_enrolled_with_another_os(self):
        self.roster.write_text(json.dumps({'server': self.SERVER, 'ca_pem': self.CA,
                                           'workers': [{'id': 'Brev-X86-CPU', 'os': 'macos'}]}))
        result = self.enroll_worker()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('already in the roster', result.stderr)
        self.assertEqual(json.loads(self.roster.read_text())['workers'], [{'id': 'Brev-X86-CPU', 'os': 'macos'}])

    def test_a_malformed_install_line_stops_before_the_controller(self):
        for line in ['nonsense', 'brev-x86-cpu=linux:SUASEED', f'bad.id=linux:{self.KEY}']:
            (self.home / 'ssh.log').unlink(missing_ok=True)
            result = self.enroll_worker(INSTALL_LINE=line)
            self.assertNotEqual(result.returncode, 0, line)
            self.assertIn('ID=OS:PUBLIC_KEY', result.stderr)
            self.assertEqual(len(self.ssh_calls()), 1, line)


class FleetTask(ActlBase):
    COMMIT = 'c' * 40

    def setUp(self):
        super().setUp()
        self.enroll_as('laptop-1')
        self.env['FLEET_ACTL'] = str(self.bin / 'actl')
        self.env['FLEET_TASK_POLL'] = '0.05'
        self.publish([('brev-x86-cpu', 'linux'), ('spark-d', 'linux'), ('mba-15', 'macos')])
        self.assertEqual(self.fleet('actl', 'client-init').returncode, 0)
        self.tasks = self.state / 'tasks'

    def controller(self, **values):
        path = self.home / 'controller.json'
        state = json.loads(path.read_text()) if path.exists() else {}
        state.update(values)
        path.write_text(json.dumps(state))

    def run_dir(self, result):
        m = re.search(r'fleet task --resume (\S+)', result.stdout + result.stderr)
        self.assertTrue(m, result.stdout + result.stderr)
        return self.tasks / m.group(1)

    def docs(self, run, worker):
        return sorted((run / worker).glob('task-*.json'), key=lambda p: int(p.stem.split('-')[1]))

    def report(self, result):
        return {l.split()[0]: l.split()[1] for l in result.stdout.splitlines() if l and l.split()[0] in
                ('brev-x86-cpu', 'spark-d', 'mba-15')}

    def submits(self):
        return [json.loads(l) for l in (self.home / 'actl.log').read_text().splitlines() if 'submit' in l]

    def test_all_sends_one_task_per_machine_and_reports_an_offline_machine(self):
        self.controller(offline=['mba-15'])
        result = self.fleet('task', 'secrets-flush', '--all', '--commit', self.COMMIT, '--timeout', '2')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(self.report(result), {'brev-x86-cpu': 'completed', 'spark-d': 'completed', 'mba-15': 'queued'})
        self.assertIn('1 machine unfinished', result.stdout)
        run = self.run_dir(result)
        spec = json.loads((run / 'spec.json').read_text())
        self.assertEqual((spec['task'], spec['commit'], spec['hosts']),
                         ('secrets-flush', self.COMMIT, ['brev-x86-cpu', 'spark-d', 'mba-15']))
        self.assertEqual(spec['roster'], [{'id': 'brev-x86-cpu', 'os': 'linux'}, {'id': 'spark-d', 'os': 'linux'},
                                          {'id': 'mba-15', 'os': 'macos'}])
        for worker in spec['hosts']:
            (doc,) = self.docs(run, worker)
            task = json.loads(doc.read_text())
            self.assertEqual((task['task_type'], task['commit'], task['required_capabilities']),
                             ('secrets-flush', self.COMMIT, [f'host-{worker}']))
        for call in self.submits():
            self.assertIn('--save-task', call)
        self.assertTrue((self.config_dir / 'client.toml').exists())
        self.controller(offline=[])
        resumed = self.fleet('task', '--resume', run.name, '--timeout', '2')
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual(set(self.report(resumed).values()), {'completed'})
        self.assertEqual(len(self.submits()), 3)

    def test_host_selects_one_machine_from_the_roster(self):
        result = self.fleet('task', 'fleet-probe', '--host', 'spark-d', '--commit', self.COMMIT, '--timeout', '2')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.report(result), {'spark-d': 'completed'})
        result = self.fleet('task', 'fleet-probe', '--host', 'bb', '--commit', self.COMMIT)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not in the roster', result.stderr)
        for bad in [('task', 'rm-rf', '--all', '--commit', self.COMMIT), ('task', 'fleet-probe', '--commit', self.COMMIT),
                    ('task', 'fleet-probe', '--all', '--commit', 'main')]:
            self.assertNotEqual(self.fleet(*bad).returncode, 0, bad)

    def test_default_commit_is_main_of_the_public_dotfiles(self):
        (self.bin / 'git').write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$HOME/git-args"\n'
                                      f'printf "{self.COMMIT}\\trefs/heads/main\\n"\n')
        (self.bin / 'git').chmod(0o700)
        result = self.fleet('task', 'fleet-probe', '--host', 'spark-d', '--timeout', '2')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.home / 'git-args').read_text().strip(),
                         'ls-remote https://github.com/ryanolson/dynamo-dotfiles.git refs/heads/main')
        self.assertEqual(json.loads((self.run_dir(result) / 'spec.json').read_text())['commit'], self.COMMIT)

    def test_resume_keeps_a_task_whose_reply_was_lost(self):
        self.controller(lose_admitted=['spark-d'], lose_dropped=['mba-15'])
        result = self.fleet('task', 'secrets-flush', '--all', '--commit', self.COMMIT, '--timeout', '1')
        self.assertNotEqual(result.returncode, 0)
        run = self.run_dir(result)
        admitted = json.loads(self.docs(run, 'spark-d')[0].read_text())['id']
        dropped = json.loads(self.docs(run, 'mba-15')[0].read_text())['id']
        resumed = self.fleet('task', '--resume', run.name, '--timeout', '2')
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual(set(self.report(resumed).values()), {'completed'})
        self.assertEqual(len(self.docs(run, 'spark-d')), 1)
        self.assertEqual(len(self.docs(run, 'mba-15')), 1)
        tasks = json.loads((self.home / 'controller.json').read_text())['tasks']
        self.assertIn(admitted, tasks)
        self.assertIn(dropped, tasks)
        resends = [c for c in self.submits() if '--task-file' in c]
        self.assertEqual([c[c.index('--task-file') + 1] for c in resends], [str(self.docs(run, 'mba-15')[0])])

    def test_a_refused_resend_or_a_missing_document_gets_a_new_task(self):
        self.controller(lose_dropped=['spark-d', 'mba-15'], down=False)
        result = self.fleet('task', 'secrets-flush', '--all', '--commit', self.COMMIT, '--timeout', '1')
        run = self.run_dir(result)
        self.docs(run, 'mba-15')[0].write_text('{"id": "trunc')
        self.controller(expired=True)
        resumed = self.fleet('task', '--resume', run.name, '--timeout', '2')
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual(self.report(resumed), {'brev-x86-cpu': 'completed', 'spark-d': 'completed',
                                                'mba-15': 'completed'})
        for worker in ['spark-d', 'mba-15']:
            docs = self.docs(run, worker)
            self.assertEqual([d.name for d in docs], ['task-1.json', 'task-2.json'], worker)
            new = json.loads(docs[1].read_text())
            self.assertIn(new['id'], json.loads((self.home / 'controller.json').read_text())['tasks'])
            self.assertIn(new['id'], resumed.stdout)

    def test_an_unreachable_controller_creates_no_new_documents(self):
        result = self.fleet('task', 'secrets-flush', '--all', '--commit', self.COMMIT, '--timeout', '1',
                            )
        run = self.run_dir(result)
        self.controller(down=True)
        resumed = self.fleet('task', '--resume', run.name, '--timeout', '1')
        self.assertNotEqual(resumed.returncode, 0)
        for worker in ['brev-x86-cpu', 'spark-d', 'mba-15']:
            self.assertEqual(len(self.docs(run, worker)), 1)
        self.assertIn('fleet task --resume', resumed.stdout)

    def test_one_resume_runs_at_a_time(self):
        self.controller(offline=['mba-15'])
        result = self.fleet('task', 'secrets-flush', '--host', 'mba-15', '--commit', self.COMMIT, '--timeout', '1')
        run = self.run_dir(result)
        holder = subprocess.Popen(['python3', '-c', 'import fcntl, sys, time\n'
                                   'f = open(sys.argv[1], "a"); fcntl.flock(f, fcntl.LOCK_EX); print("held", flush=True)\n'
                                   'time.sleep(30)', str(run / 'lock')], stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), 'held')
        resumed = self.fleet('task', '--resume', run.name, '--timeout', '1')
        self.assertNotEqual(resumed.returncode, 0)
        self.assertIn('another fleet task', resumed.stderr)

    def test_secret_flush_all_sends_secrets_flush_to_every_machine(self):
        result = self.fleet('secret', 'flush', '--all', '--commit', self.COMMIT, '--timeout', '2')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.report(result), {'brev-x86-cpu': 'completed', 'spark-d': 'completed', 'mba-15': 'completed'})
        types = [c[c.index('--type') + 1] for c in self.submits()]
        self.assertEqual(types, ['secrets-flush'] * 3)
        self.assertEqual(sorted(c[c.index('--requires') + 1] for c in self.submits()),
                         ['host-brev-x86-cpu', 'host-mba-15', 'host-spark-d'])
        self.assertFalse((self.home / 'curl.log').exists() and '--unix-socket' in (self.home / 'curl.log').read_text())
        self.controller(fail=['spark-d'])
        failed = self.fleet('secret', 'flush', '--all', '--commit', self.COMMIT, '--timeout', '2')
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('1 machine failed', failed.stdout)
        self.assertNotEqual(self.fleet('secret', 'flush', 'extra').returncode, 0)

    def test_run_specification_is_written_before_any_submission(self):
        self.controller(down=True)
        result = self.fleet('task', 'fleet-apply', '--all', '--commit', self.COMMIT, '--timeout', '1')
        self.assertNotEqual(result.returncode, 0)
        run = self.run_dir(result)
        self.assertEqual(json.loads((run / 'spec.json').read_text())['task'], 'fleet-apply')
        self.assertEqual(list(run.glob('.spec*')), [])
        self.assertIn('unsent', result.stdout)


def find_openssl3():
    # The test certificates need OpenSSL 3.4 or later, for -not_before and -not_after.
    for path in [os.environ.get('FLEET_TEST_OPENSSL'), '/opt/homebrew/opt/openssl@3/bin/openssl',
                 str(Path.home() / '.pixi/envs/socat/bin/openssl'), shutil.which('openssl')]:
        if path and os.path.exists(path):
            usage = subprocess.run([path, 'x509', '-help'], capture_output=True, text=True)
            if '-not_before' in usage.stdout + usage.stderr:
                return path
    return None


OPENSSL3 = find_openssl3()


class Pki:
    # The fleet's shape: a root, an intermediate, and leaves; node.crt holds the leaf and the intermediate.
    def __init__(self, folder):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.serial = 1000

    def ssl(self, *args):
        subprocess.run([OPENSSL3, *args], check=True, capture_output=True, cwd=self.dir)

    def key(self, name):
        self.ssl('genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:P-256', '-out', f'{name}.key')
        return self.dir / f'{name}.key'

    def sign(self, name, issuer, ext, validity):
        self.serial += 1
        self.ssl('req', '-new', '-key', f'{name}.key', '-subj', f'/CN={name}', '-out', f'{name}.csr')
        (self.dir / f'{name}.ext').write_text(ext)
        self.ssl('x509', '-req', '-in', f'{name}.csr', '-CA', f'{issuer}.crt', '-CAkey', f'{issuer}.key',
                 '-set_serial', str(self.serial), '-extfile', f'{name}.ext', '-out', f'{name}.crt', *validity)

    def ca(self, root, intermediate):
        self.key(root)
        self.ssl('req', '-x509', '-new', '-key', f'{root}.key', '-subj', f'/CN={root}', '-days', '2',
                 '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign,cRLSign',
                 '-out', f'{root}.crt')
        self.key(intermediate)
        self.sign(intermediate, root, 'basicConstraints=critical,CA:TRUE,pathlen:0\n'
                                      'keyUsage=critical,keyCertSign,cRLSign\n', ['-days', '2'])
        return self.dir / f'{root}.crt'

    def fingerprint(self, crt):
        out = subprocess.run([OPENSSL3, 'x509', '-noout', '-fingerprint', '-sha256', '-in', str(crt)],
                             check=True, capture_output=True, text=True).stdout
        return out.strip().split('=', 1)[1].replace(':', '').lower()

    def leaf(self, file, name, intermediate, eku='serverAuth,clientAuth', validity=('-days', '1')):
        # file names the output; name is the certificate's CN and DNS name.
        self.key(file)
        self.serial += 1
        self.ssl('req', '-new', '-key', f'{file}.key', '-subj', f'/CN={name}', '-out', f'{file}.csr')
        (self.dir / f'{file}.ext').write_text('basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\n'
                                              f'extendedKeyUsage={eku}\nsubjectAltName=DNS:{name}\n')
        self.ssl('x509', '-req', '-in', f'{file}.csr', '-CA', f'{intermediate}.crt', '-CAkey', f'{intermediate}.key',
                 '-set_serial', str(self.serial), '-extfile', f'{file}.ext', '-out', f'{file}.leaf', *validity)
        chain = self.dir / f'{file}.crt'
        chain.write_text((self.dir / f'{file}.leaf').read_text() + (self.dir / f'{intermediate}.crt').read_text())
        serial = f'{self.serial:X}'
        # OpenSSL and Python print a serial as whole bytes.
        return chain, self.dir / f'{file}.key', serial.zfill(len(serial) + len(serial) % 2)


class Door(FleetBase):
    def setUp(self):
        super().setUp()
        self.prefix = self.home / 'root'
        self.env['FLEET_DOOR_PREFIX'] = str(self.prefix)

    def pin(self, fingerprint):
        config = self.home / '.config/fleet/config'
        config.write_text(re.sub(r'^fingerprint=.*$', f'fingerprint={fingerprint}', config.read_text(), flags=re.M))

    def render(self, *args):
        if not (self.home / '.config/fleet/config').exists():
            self.enroll()
        out = self.home / 'out'
        result = self.fleet('door', 'render', str(out), *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        files = {str(p.relative_to(out)): p.read_text() for p in out.rglob('*') if p.is_file()}
        return out, files

    def lines(self, text):
        return [l.strip() for l in text.splitlines()]

    def test_render_defaults_to_a_public_door_with_client_certificates_and_limits(self):
        out, files = self.render()
        p = self.prefix
        self.assertEqual(sorted(files), ['etc/fleet-door/nginx.conf', 'etc/systemd/system/fleet-door-sync.path',
                                         'etc/systemd/system/fleet-door-sync.service',
                                         'etc/systemd/system/fleet-door-sync.timer',
                                         'etc/systemd/system/fleet-door.service', 'usr/local/libexec/fleet-door-sync'])
        conf = self.lines(files['etc/fleet-door/nginx.conf'])
        for line in ['load_module /usr/lib/nginx/modules/ngx_stream_module.so;', f'pid {p}/run/fleet-door.pid;', 'worker_shutdown_timeout 1h;',
                     'listen 0.0.0.0:8461 ssl;', 'limit_conn door_source 64;', 'limit_conn door_all 1024;',
                     f'ssl_certificate {p}/etc/fleet-door/tls/current/node.crt;',
                     f'ssl_certificate_key {p}/etc/fleet-door/tls/current/node.key;',
                     f'ssl_client_certificate {p}/etc/fleet-door/tls/current/root_ca.crt;', 'ssl_verify_client on;',
                     'ssl_verify_depth 1;', 'ssl_protocols TLSv1.2 TLSv1.3;', 'ssl_ciphers HIGH:!aNULL:!eNULL:!PSK;',
                     'ssl_handshake_timeout 10s;', 'proxy_pass 127.0.0.1:38886;']:
            self.assertIn(line, conf)
        # The total limit leaves out 127.0.0.1 only, where the sync checks the served certificate.
        loopback = ['map $remote_addr $door_all_key {', '127.0.0.1 "";', 'default $server_port;', '}',
                    'limit_conn_zone $door_all_key zone=door_all:1m;']
        start = conf.index(loopback[0])
        self.assertEqual(conf[start:start + len(loopback)], loopback)
        self.assertEqual([l for l in conf if l.startswith('limit_conn_zone')],
                         ['limit_conn_zone $binary_remote_addr zone=door_source:10m;', loopback[-1]])
        unit = self.lines(files['etc/systemd/system/fleet-door.service'])
        for line in [f'ExecStartPre={p}/usr/local/libexec/fleet-door-sync copy',
                     f"ExecStart=/usr/sbin/nginx -c {p}/etc/fleet-door/nginx.conf -g 'daemon off;'",
                     'ExecReload=/bin/kill -HUP $MAINPID', 'Restart=always', 'RestartSec=5', 'TasksMax=32',
                     'MemoryMax=256M', 'LimitNOFILE=16384', 'ProtectSystem=full',
                     f'ReadWritePaths={p}/etc/fleet-door/tls']:
            self.assertIn(line, unit)
        path = self.lines(files['etc/systemd/system/fleet-door-sync.path'])
        self.assertIn(f'PathChanged={self.state}/node.crt', path)
        self.assertIn(f'PathChanged={self.state}/node.key', path)
        self.assertIn('OnUnitActiveSec=15min', self.lines(files['etc/systemd/system/fleet-door-sync.timer']))
        self.assertIn(f'ExecStart={p}/usr/local/libexec/fleet-door-sync',
                      self.lines(files['etc/systemd/system/fleet-door-sync.service']))
        self.assertTrue(os.access(out / 'usr/local/libexec/fleet-door-sync', os.X_OK))

    def test_render_takes_the_listener_target_limits_and_deadline(self):
        _, files = self.render('--listen', '127.0.0.1:9461', '--to', '127.0.0.1:9000', '--per-source', '3',
                               '--max', '8', '--handshake-timeout', '2')
        conf = self.lines(files['etc/fleet-door/nginx.conf'])
        for line in ['listen 127.0.0.1:9461 ssl;', 'proxy_pass 127.0.0.1:9000;', 'limit_conn door_source 3;',
                     'limit_conn door_all 8;', 'ssl_handshake_timeout 2s;']:
            self.assertIn(line, conf)

    def test_render_needs_the_fleet_ca_fingerprint_from_enrollment(self):
        # The root-run sync trusts only this CA, not whatever root_ca.crt the user's state holds.
        r = self.fleet('door', 'render', str(self.home / 'out'))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('fingerprint', r.stderr)
        self.enroll()
        _, files = self.render()
        self.assertIn(f"fingerprint={'ab' * 32}", files['usr/local/libexec/fleet-door-sync'])

    def test_render_rejects_bad_options(self):
        self.enroll()
        out = str(self.home / 'out')
        for args in [('--listen', '0.0.0.0:8461;'), ('--to', '127.0.0.1:1 ssl'), ('--per-source', '0'),
                     ('--per-source', 'x'), ('--max', '8;'), ('--handshake-timeout', '0'),
                     ('--handshake-timeout', '61'), ('--handshake-timeout', '5s'), ('--bogus', '1')]:
            self.assertNotEqual(self.fleet('door', 'render', out, *args).returncode, 0, args)
        # The served-certificate check runs from loopback, which the total limit does not count.
        for listen in ['10.0.0.5:8461', '100.112.182.96:8461', 'door.example:8461']:
            r = self.fleet('door', 'render', out, '--listen', listen)
            self.assertNotEqual(r.returncode, 0, listen)
            self.assertIn('0.0.0.0 or a 127.', r.stderr)
        self.assertNotEqual(self.fleet('door', 'bogus').returncode, 0)
        self.assertNotEqual(self.fleet('door', 'render').returncode, 0)

    def install_stubs(self):
        bin_dir = self.home / 'bin'
        (bin_dir / 'sudo').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/sudo.log"\n'
                                      '[ "$1" = -v ] && exit 0\nexec "$@"\n')
        (bin_dir / 'sudo').chmod(0o700)
        nginx = self.home / 'nginx'
        nginx.write_text('#!/bin/sh\nexit 0\n')
        nginx.chmod(0o700)
        module = self.home / 'ngx_stream_module.so'
        module.write_text('')
        return dict(FLEET_DOOR_NGINX=str(nginx), FLEET_DOOR_MODULE=str(module))

    def test_install_works_where_sudo_v_asks_for_a_password(self):
        # A sudoers file with both a password rule and a NOPASSWD rule makes sudo -v ask for a
        # password (verifypw=all), while sudo -n runs commands. brev is set up this way.
        self.enroll()
        env = self.install_stubs()
        (self.home / 'bin/sudo').write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/sudo.log"\n'
            '[ "$1" = -v ] && { echo "sudo: a password is required" >&2; exit 1; }\n'
            '[ "$1" = -n ] && shift\nexec "$@"\n')
        result = self.fleet('door', 'install', **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.prefix / 'etc/fleet-door/nginx.conf').exists())

    def test_install_writes_root_files_and_starts_the_units(self):
        self.enroll()
        env = self.install_stubs()
        result = self.fleet('door', 'install', **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.prefix / 'etc/fleet-door/nginx.conf').exists())
        self.assertTrue((self.prefix / 'etc/systemd/system/fleet-door.service').exists())
        self.assertEqual(self.mode(self.prefix / 'usr/local/libexec/fleet-door-sync'), 0o755)
        self.assertEqual(self.mode(self.prefix / 'etc/fleet-door/nginx.conf'), 0o644)
        self.assertEqual(self.mode(self.prefix / 'etc/fleet-door/tls'), 0o700)
        log = (self.home / 'scheduler.log').read_text().splitlines()
        self.assertEqual(log, ['systemctl daemon-reload',
                               'systemctl enable fleet-door.service fleet-door-sync.path fleet-door-sync.timer',
                               'systemctl restart fleet-door.service',
                               'systemctl restart fleet-door-sync.path fleet-door-sync.timer',
                               'systemctl start fleet-door-sync.service'])

    def test_install_never_gives_root_a_file_the_user_can_write(self):
        # A process running as the user could swap such a file during the sudo prompt; the sync
        # script then runs as root. Content goes to root on stdin, and sudo names only destinations.
        self.enroll()
        env = self.install_stubs()
        result = self.fleet('door', 'install', **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (self.home / 'sudo.log').read_text().splitlines()
        # Credentials come first: sudo -n true where no password is needed, else sudo -v.
        self.assertIn(calls[0], ('-n true', '-v'))
        for call in calls:
            for word in call.split():
                if word.startswith('/'):
                    self.assertTrue(word.startswith(str(self.prefix) + '/'), call)
        out = self.home / 'out'
        self.assertEqual(self.fleet('door', 'render', str(out), **env).returncode, 0)
        for path in [p for p in out.rglob('*') if p.is_file()]:
            rel = path.relative_to(out)
            self.assertEqual((self.prefix / rel).read_text(), path.read_text(), rel)
            self.assertEqual(self.mode(self.prefix / rel), self.mode(path), rel)

    def test_install_needs_enrollment_and_the_nginx_stream_module(self):
        env = self.install_stubs()
        self.assertIn('not enrolled', self.fleet('door', 'install', **env).stderr)
        self.enroll()
        missing = dict(env, FLEET_DOOR_MODULE=str(self.home / 'none.so'))
        self.assertIn('libnginx-mod-stream', self.fleet('door', 'install', **missing).stderr)
        self.assertFalse(self.prefix.exists())

    def test_remove_and_uninstall_stop_the_door(self):
        self.enroll()
        env = self.install_stubs()
        self.assertEqual(self.fleet('door', 'install', **env).returncode, 0)
        (self.home / 'scheduler.log').unlink()
        result = self.fleet('uninstall', '--yes', '--keep-cert', **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('systemctl disable --now fleet-door.service fleet-door-sync.path fleet-door-sync.timer',
                      (self.home / 'scheduler.log').read_text())
        self.assertFalse((self.prefix / 'etc/fleet-door').exists())
        self.assertFalse((self.prefix / 'etc/systemd/system/fleet-door.service').exists())
        self.assertFalse((self.prefix / 'usr/local/libexec/fleet-door-sync').exists())

    @unittest.skipUnless(OPENSSL3, 'needs OpenSSL 3.4 or later for test certificates')
    def test_sync_copy_takes_only_a_matching_current_fleet_certificate(self):
        self.enroll()
        pki = Pki(self.home / 'pki')
        root = pki.ca('root', 'inter')
        good, good_key, serial = pki.leaf('door', 'door', 'inter')
        pki.ca('evil', 'evilinter')
        evil, evil_key, _ = pki.leaf('evildoor', 'door', 'evilinter')
        evil_root = pki.dir / 'evil.crt'
        expired, expired_key, _ = pki.leaf('old', 'door', 'inter',
                                            validity=('-not_before', '20200101000000Z', '-not_after', '20200102000000Z'))
        self.pin(pki.fingerprint(root))
        out, _ = self.render()
        sync = out / 'usr/local/libexec/fleet-door-sync'
        env = dict(PATH=f'{Path(OPENSSL3).parent}:{self.env["PATH"]}')
        tls = self.prefix / 'etc/fleet-door/tls'

        def use(crt, key, ca=root):
            shutil.copy(crt, self.state / 'node.crt')
            shutil.copy(key, self.state / 'node.key')
            shutil.copy(ca, self.state / 'root_ca.crt')
            return subprocess.run([str(sync), 'copy'], capture_output=True, text=True, env=dict(self.env, **env))

        # A door from before the version folders kept its files flat in tls/.
        tls.mkdir(parents=True)
        for f in ('node.crt', 'node.key', 'root_ca.crt'):
            (tls / f).write_text('old')
        r = use(good, good_key)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'serial {serial}', r.stderr)
        for f in ('node.crt', 'node.key', 'root_ca.crt'):
            self.assertFalse((tls / f).exists(), f)
        self.assertEqual((tls / 'current/node.crt').read_text(), good.read_text())
        self.assertEqual(self.mode(tls), 0o700)
        self.assertEqual(self.mode(tls / 'current/node.key'), 0o600)
        r = use(good, good_key)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        # The last case is a user-writable state with its own CA: a consistent chain under another root.
        for crt, key, ca, why in [(good, evil_key, root, 'do not match'),
                                  (evil, evil_key, root, 'not issued by the fleet CA'),
                                  (expired, expired_key, root, 'expired'),
                                  (evil, evil_key, evil_root, 'is not the fleet CA')]:
            r = use(crt, key, ca)
            self.assertNotEqual(r.returncode, 0, why)
            self.assertIn(why, r.stderr)
            self.assertEqual((tls / 'current/node.crt').read_text(), good.read_text(), why)
            self.assertEqual((tls / 'current/root_ca.crt').read_text(), root.read_text(), why)
        self.assertEqual(sorted(p.name for p in tls.iterdir() if p.name != '.lock' and p.name != 'current'),
                         [os.readlink(tls / 'current')])
        (self.state / 'node.key').unlink()
        r = subprocess.run([str(sync), 'copy'], capture_output=True, text=True, env=dict(self.env, **env))
        self.assertIn('cannot read', r.stderr)

    @unittest.skipUnless(OPENSSL3, 'needs OpenSSL 3.4 or later for test certificates')
    def test_sync_copy_runs_one_at_a_time_and_swaps_all_files_at_once(self):
        self.enroll()
        pki = Pki(self.home / 'pki')
        root = pki.ca('root', 'inter')
        self.pin(pki.fingerprint(root))
        pairs = [pki.leaf(f'door{n}', 'door', 'inter')[:2] for n in range(2)]
        known = {(c.read_text(), k.read_text()) for c, k in pairs}
        out, _ = self.render()
        sync = out / 'usr/local/libexec/fleet-door-sync'
        env = dict(self.env, PATH=f'{Path(OPENSSL3).parent}:{self.env["PATH"]}')
        tls = self.prefix / 'etc/fleet-door/tls'
        # Each run reads its own state, so the runs disagree about what the door should hold.
        states = []
        for n in range(8):
            state = self.home / f'state{n}/fleet'
            state.mkdir(parents=True)
            shutil.copy(pairs[n % 2][0], state / 'node.crt')
            shutil.copy(pairs[n % 2][1], state / 'node.key')
            shutil.copy(root, state / 'root_ca.crt')
            states.append(state)
        seen, stop = [], threading.Event()

        def read():
            # nginx reads the files through current at reload; every read must see one matching pair.
            while not stop.is_set():
                try:
                    d = tls / os.readlink(tls / 'current')
                    seen.append(((d / 'node.crt').read_text(), (d / 'node.key').read_text()))
                except OSError:
                    pass

        reader = threading.Thread(target=read)
        reader.start()
        procs = [subprocess.Popen(['bash', '-c', f'sed "s#^src=.*#src={state}#" "$1" > "$1.$2" && '
                                  f'chmod +x "$1.$2" && exec "$1.$2" copy', '-', str(sync), str(n)],
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for n, state in enumerate(states * 3)]
        results = [p.communicate(timeout=120) + (p.returncode,) for p in procs]
        stop.set()
        reader.join()
        for out_, err, rc in results:
            self.assertEqual(rc, 0, err)
        self.assertTrue(seen)
        self.assertEqual(set(seen) - known, set())
        self.assertEqual(sorted(p.name for p in tls.iterdir() if p.name not in ('.lock', 'current')),
                         [os.readlink(tls / 'current')])

    @unittest.skipUnless(OPENSSL3 and shutil.which('timeout'), 'needs OpenSSL 3.4 or later and timeout')
    def test_served_check_ends_when_the_door_does_not_answer(self):
        self.enroll()
        pki = Pki(self.home / 'pki')
        root = pki.ca('root', 'inter')
        self.pin(pki.fingerprint(root))
        crt, key, _ = pki.leaf('door', 'door', 'inter')
        shutil.copy(crt, self.state / 'node.crt')
        shutil.copy(key, self.state / 'node.key')
        shutil.copy(root, self.state / 'root_ca.crt')
        # A listener that accepts TCP and never speaks TLS.
        mute = socket.socket()
        mute.bind(('127.0.0.1', 0))
        mute.listen(16)
        self.addCleanup(mute.close)
        out, _ = self.render('--listen', f'127.0.0.1:{mute.getsockname()[1]}')
        env = dict(self.env, PATH=f'{Path(OPENSSL3).parent}:{self.env["PATH"]}')
        start = time.time()
        r = subprocess.run([str(out / 'usr/local/libexec/fleet-door-sync')], capture_output=True, text=True,
                           env=env, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('serves serial none', r.stderr)
        self.assertLess(time.time() - start, 40)

    @unittest.skipUnless(OPENSSL3 and shutil.which('timeout'), 'needs OpenSSL 3.4 or later and timeout')
    def test_sync_releases_the_lock_before_it_reloads_the_door(self):
        # systemctl reload waits for a start in progress, whose ExecStartPre (sync copy) takes the lock.
        # systemd starts ExecStartPre with its own environment, so the stand-in drops FLEET_DOOR_LOCKED.
        self.enroll()
        pki = Pki(self.home / 'pki')
        root = pki.ca('root', 'inter')
        self.pin(pki.fingerprint(root))
        first, renewed = pki.leaf('door', 'door', 'inter'), pki.leaf('door2', 'door', 'inter')
        env = dict(self.env, PATH=f'{Path(OPENSSL3).parent}:{self.env["PATH"]}')

        def use(identity):
            shutil.copy(identity[0], self.state / 'node.crt')
            shutil.copy(identity[1], self.state / 'node.key')
            shutil.copy(root, self.state / 'root_ca.crt')

        use(first)
        port = free_port()
        out, _ = self.render('--listen', f'127.0.0.1:{port}')
        sync = out / 'usr/local/libexec/fleet-door-sync'
        self.assertEqual(subprocess.run([str(sync), 'copy'], capture_output=True, env=env).returncode, 0)
        # The door stand-in serves tls/current; a reload restarts it, as nginx rereads the files.
        current = self.prefix / 'etc/fleet-door/tls/current'
        door = (f'{OPENSSL3} s_server -accept 127.0.0.1:{port} -www -cert {current}/node.crt '
                f'-key {current}/node.key </dev/null >/dev/null 2>&1 & echo $! > "$HOME/door.pid"')
        subprocess.run(['sh', '-c', door], env=env, check=True)
        self.addCleanup(lambda: subprocess.run(['sh', '-c', 'kill $(cat "$HOME/door.pid")'], env=env))
        (self.home / 'bin/systemctl').write_text(
            f'#!/bin/sh\n[ "$1" = reload ] || exit 0\nenv -u FLEET_DOOR_LOCKED timeout 20 {sync} copy\nrc=$?\n'
            'echo "reload copy rc=$rc" >> "$HOME/scheduler.log"\n'
            f'kill $(cat "$HOME/door.pid"); sleep 0.5; {door}\nexit $rc\n')
        (self.home / 'bin/systemctl').chmod(0o700)
        use(renewed)
        r = subprocess.run([str(sync)], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr + (self.home / 'scheduler.log').read_text())
        self.assertIn('reload copy rc=0', (self.home / 'scheduler.log').read_text())

    @unittest.skipUnless(OPENSSL3 and shutil.which('timeout'), 'needs OpenSSL 3.4 or later and timeout')
    def test_a_failed_reload_is_retried_by_the_next_sync(self):
        # After a failed reload, or a sync killed between swap and reload, the copy is already current.
        # The next run must compare what the door serves, not only the files.
        self.enroll()
        pki = Pki(self.home / 'pki')
        root = pki.ca('root', 'inter')
        self.pin(pki.fingerprint(root))
        first, renewed = pki.leaf('door', 'door', 'inter'), pki.leaf('door2', 'door', 'inter')
        env = dict(self.env, PATH=f'{Path(OPENSSL3).parent}:{self.env["PATH"]}')

        def use(identity):
            shutil.copy(identity[0], self.state / 'node.crt')
            shutil.copy(identity[1], self.state / 'node.key')
            shutil.copy(root, self.state / 'root_ca.crt')

        use(first)
        port = free_port()
        out, _ = self.render('--listen', f'127.0.0.1:{port}')
        sync = out / 'usr/local/libexec/fleet-door-sync'
        self.assertEqual(subprocess.run([str(sync), 'copy'], capture_output=True, env=env).returncode, 0)
        current = self.prefix / 'etc/fleet-door/tls/current'
        door = (f'{OPENSSL3} s_server -accept 127.0.0.1:{port} -www -cert {current}/node.crt '
                f'-key {current}/node.key </dev/null >/dev/null 2>&1 & echo $! > "$HOME/door.pid"')
        subprocess.run(['sh', '-c', door], env=env, check=True)
        self.addCleanup(lambda: subprocess.run(['sh', '-c', 'kill $(cat "$HOME/door.pid")'], env=env))
        (self.home / 'bin/systemctl').write_text(
            '#!/bin/sh\n[ "$1" = reload ] || exit 0\n[ -e "$HOME/reload-fails" ] && exit 1\n'
            'echo reloaded >> "$HOME/scheduler.log"\n'
            f'kill $(cat "$HOME/door.pid"); sleep 0.5; {door}\n')
        (self.home / 'bin/systemctl').chmod(0o700)
        log = self.home / 'scheduler.log'
        use(renewed)
        (self.home / 'reload-fails').touch()
        r = subprocess.run([str(sync)], capture_output=True, text=True, env=env, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('could not reload', r.stderr)
        (self.home / 'reload-fails').unlink()
        r = subprocess.run([str(sync)], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(log.read_text().splitlines().count('reloaded'), 1)
        # A door that already serves the current certificate is not reloaded.
        r = subprocess.run([str(sync)], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(log.read_text().splitlines().count('reloaded'), 1)
        # A door that does not answer is reported, not reloaded: a failed probe is not another serial.
        subprocess.run(['sh', '-c', 'kill $(cat "$HOME/door.pid")'], env=env)
        r = subprocess.run([str(sync)], capture_output=True, text=True, env=env, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('serves serial none', r.stderr)
        self.assertEqual(log.read_text().splitlines().count('reloaded'), 1)

    def test_install_writes_nothing_when_a_file_fails_to_render(self):
        # A cat that stops partway when it writes to a pipe stands in for a render that dies midway.
        self.enroll()
        env = self.install_stubs()
        real = shutil.which('cat')
        # Only the nginx.conf render fails; fleet uses cat elsewhere too.
        (self.home / 'bin/cat').write_text(
            f'#!/bin/sh\n[ $# -eq 0 ] || exec {real} "$@"\nt=$(mktemp)\n{real} > "$t"\n'
            'if [ -p /dev/stdout ] && grep -q worker_connections "$t"; then head -n 3 "$t"; rm -f "$t"; exit 1; fi\n'
            f'{real} "$t"\nrm -f "$t"\n')
        (self.home / 'bin/cat').chmod(0o700)
        result = self.fleet('door', 'install', **env)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.prefix / 'etc/fleet-door').is_dir(), result.stderr)
        self.assertFalse((self.prefix / 'etc/fleet-door/nginx.conf').exists())
        self.assertFalse((self.prefix / 'usr/local/libexec/fleet-door-sync').exists())

    def test_renew_warns_when_the_fleet_ca_differs_from_the_door(self):
        self.enroll()
        env = self.install_stubs()
        self.assertEqual(self.fleet('door', 'install', **env).returncode, 0)
        r = self.fleet('renew', **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('fleet door', r.stderr)
        self.pin('cd' * 32)
        r = self.fleet('renew', **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('fleet door install', r.stderr)
        self.assertIn('ab' * 32, r.stderr)


DOOR_IMAGE = os.environ.get('FLEET_DOOR_IMAGE')


@unittest.skipUnless(DOOR_IMAGE and OPENSSL3 and shutil.which('docker') and shutil.which('socat')
                     and sys.platform == 'linux', 'set FLEET_DOOR_IMAGE to an nginx image; needs docker, socat, '
                                                  'OpenSSL 3.4 or later, and Linux (127.0.0.0/8 sources)')
class DoorNginx(FleetBase):
    # The rendered door, run by the deployed nginx (an image of the target's nginx package), against
    # real fleet-shaped certificates. Sources 127.0.0.2 and up stand for distinct client addresses.
    DEADLINE = 2

    def setUp(self):
        super().setUp()
        self.enroll()
        pki = self.pki = Pki(self.home / 'pki')
        self.root = pki.ca('root', 'inter')
        self.door = pki.leaf('door', 'door', 'inter')
        self.client = pki.leaf('client', 'client', 'inter')
        self.install_identity(*self.door)
        self.backend = socket.socket()
        self.backend.bind(('127.0.0.1', 0))
        self.backend.listen(64)
        self.addCleanup(self.backend.close)
        threading.Thread(target=self.echo, daemon=True).start()
        self.port = free_port()
        self.prefix = self.home / 'root'
        self.env.update(FLEET_DOOR_PREFIX=str(self.prefix), PATH=f'{Path(OPENSSL3).parent}:{self.env["PATH"]}')
        config = self.home / '.config/fleet/config'
        config.write_text(re.sub(r'^fingerprint=.*$', f'fingerprint={pki.fingerprint(self.root)}',
                                 config.read_text(), flags=re.M))
        out = self.prefix
        r = self.fleet('door', 'render', str(out), '--listen', f'127.0.0.1:{self.port}',
                       '--to', f'127.0.0.1:{self.backend.getsockname()[1]}', '--per-source', '3', '--max', '6',
                       '--handshake-timeout', str(self.DEADLINE))
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.prefix / 'run').mkdir()
        self.sync = self.prefix / 'usr/local/libexec/fleet-door-sync'
        r = subprocess.run([str(self.sync), 'copy'], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.conf = self.prefix / 'etc/fleet-door/nginx.conf'
        self.name = f'fleet-door-test-{os.getpid()}-{self.port}'
        subprocess.run(['docker', 'run', '-d', '--rm', '--name', self.name, '--network', 'host',
                        '-v', f'{self.home}:{self.home}', DOOR_IMAGE, '/usr/sbin/nginx', '-c', str(self.conf),
                        '-g', 'daemon off;'], check=True, capture_output=True, timeout=60)
        self.addCleanup(subprocess.run, ['docker', 'rm', '-f', self.name], capture_output=True, timeout=60)
        # nginx runs as root in the container and writes the pid file; let the test remove it.
        self.addCleanup(subprocess.run, ['docker', 'exec', self.name, 'chmod', '-R', 'a+rwX', str(self.prefix)],
                        capture_output=True, timeout=60)
        (self.home / 'bin/systemctl').write_text(
            f'#!/bin/sh\n[ "$1" = reload ] && exec docker exec {self.name} /usr/sbin/nginx -c {self.conf} -s reload\n'
            'printf "systemctl %s\\n" "$*" >> "$HOME/scheduler.log"\n')
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                socket.create_connection(('127.0.0.1', self.port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.2)
        else:
            logs = subprocess.run(['docker', 'logs', self.name], capture_output=True, text=True).stderr
            self.fail(f'nginx did not listen: {logs}')

    def install_identity(self, chain, key, _serial):
        shutil.copy(chain, self.state / 'node.crt')
        shutil.copy(key, self.state / 'node.key')
        shutil.copy(self.root, self.state / 'root_ca.crt')

    def echo(self):
        while True:
            try:
                conn, _ = self.backend.accept()
            except OSError:
                return
            threading.Thread(target=self.echo_one, args=(conn,), daemon=True).start()

    @staticmethod
    def echo_one(conn):
        with conn:
            while data := conn.recv(4096):
                conn.sendall(data)

    def tls(self, identity=None, source='127.0.0.1', root=None, name='door'):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(root or self.root)
        if identity:
            ctx.load_cert_chain(identity[0], identity[1])
        raw = socket.create_connection(('127.0.0.1', self.port), timeout=5, source_address=(source, 0))
        return ctx.wrap_socket(raw, server_hostname=name)

    def echoes(self, identity=None, source='127.0.0.1'):
        # In TLS 1.3 the server checks the client certificate after the client's handshake ends, so
        # a rejection shows as an alert or a close on the first read.
        try:
            with self.tls(identity, source) as s:
                s.sendall(b'ping')
                return s.recv(4) == b'ping'
        except (OSError, ssl.SSLError):
            return False

    def slow(self, source, drip):
        # A client that never finishes the handshake: silent, or one ClientHello byte every 0.3 s.
        s = socket.create_connection(('127.0.0.1', self.port), timeout=10, source_address=(source, 0))
        result = {'start': time.time(), 'closed': None}

        def run():
            hello = bytes([0x16, 0x03, 0x01, 0x02, 0x00, 0x01, 0x00, 0x01, 0xfc, 0x03, 0x03]) + bytes(600)
            s.settimeout(0.3)
            for i in range(len(hello)):
                try:
                    if drip:
                        s.send(hello[i:i + 1])
                    if s.recv(100) == b'':
                        break
                except socket.timeout:
                    continue
                except OSError:
                    break
            result['closed'] = time.time() - result['start']
            s.close()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        result['thread'] = thread
        return result

    def served_serial(self):
        with self.tls(self.client) as s:
            return s.getpeercert()['serialNumber']

    def test_only_current_fleet_client_certificates_reach_the_service(self):
        pki = self.pki
        pki.ca('evil', 'evilinter')
        evil = pki.leaf('evilclient', 'client', 'evilinter')
        expired = pki.leaf('expired', 'client', 'inter',
                           validity=('-not_before', '20200101000000Z', '-not_after', '20200102000000Z'))
        server_only = pki.leaf('serveronly', 'client', 'inter', eku='serverAuth')
        self.assertTrue(self.echoes(self.client))
        for label, identity in [('no certificate', None), ('another CA', evil), ('expired', expired),
                                ('server use only', server_only)]:
            self.assertFalse(self.echoes(identity), label)
        old = subprocess.run([OPENSSL3, 's_client', '-connect', f'127.0.0.1:{self.port}', '-tls1_1', '-cipher',
                              'DEFAULT:@SECLEVEL=0', '-cert', str(self.client[0]), '-key', str(self.client[1])],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(old.returncode, 0)
        self.assertIn('alert protocol version', old.stdout + old.stderr)

    def tunnel_client(self, peer):
        port = free_port()
        r = self.fleet('tunnel', 'add', 'bb', '--mode', 'client', '--listen', f'127.0.0.1:{port}',
                       '--to', f'127.0.0.1:{self.port}', '--peer', peer, FLEET_TUNNEL_NO_SERVICE='1')
        self.assertEqual(r.returncode, 0, r.stderr)
        proc = subprocess.Popen(['bash', str(SCRIPT), 'tunnel', 'run', 'bb'], env=self.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.terminate)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                s = socket.create_connection(('127.0.0.1', port), timeout=5)
                break
            except OSError:
                time.sleep(0.1)
        with s:
            s.sendall(b'ping')
            try:
                return s.recv(4) == b'ping'
            except OSError:
                return False

    def test_the_fleet_tunnel_client_checks_the_server_name_and_ca(self):
        self.assertTrue(self.tunnel_client('door'))
        self.assertFalse(self.tunnel_client('brev-x86-cpu'))
        # A door with a certificate from another CA, under the expected name.
        self.pki.ca('evil', 'evilinter')
        chain, key, _ = self.pki.leaf('evildoor', 'door', 'evilinter')
        tls = self.prefix / 'etc/fleet-door/tls/current'
        shutil.copy(chain, tls / 'node.crt')
        shutil.copy(key, tls / 'node.key')
        subprocess.run(['docker', 'exec', self.name, '/usr/sbin/nginx', '-c', str(self.conf), '-s', 'reload'],
                       check=True, capture_output=True, timeout=30)
        time.sleep(1)
        self.assertFalse(self.tunnel_client('door'))

    def test_slow_handshakes_end_at_the_deadline_and_capacity_returns(self):
        # Fill the per-source limit (3) from one address with clients that never finish a handshake.
        slow = [self.slow('127.0.0.2', drip) for drip in (False, True, True)]
        time.sleep(0.3)
        self.assertFalse(self.echoes(self.client, '127.0.0.2'))
        self.assertTrue(self.echoes(self.client, '127.0.0.3'))
        for s in slow:
            s['thread'].join(10)
            self.assertIsNotNone(s['closed'])
            self.assertGreater(s['closed'], self.DEADLINE - 0.5)
            self.assertLess(s['closed'], self.DEADLINE + 1.5)
        self.assertTrue(self.echoes(self.client, '127.0.0.2'))

    def test_the_global_limit_holds_across_sources_and_frees_at_the_deadline(self):
        slow = [self.slow(f'127.0.0.{n}', True) for n in (2, 2, 3, 3, 4, 4)]
        time.sleep(0.3)
        self.assertFalse(self.echoes(self.client, '127.0.0.5'))
        for s in slow:
            s['thread'].join(10)
            self.assertLess(s['closed'], self.DEADLINE + 1.5)
        self.assertTrue(self.echoes(self.client, '127.0.0.5'))

    def test_sync_checks_the_served_certificate_while_the_global_limit_is_full(self):
        # Established fleet connections, not slow ones: they hold the global limit (6) past any deadline.
        held = []
        for source in ('127.0.0.2', '127.0.0.2', '127.0.0.3', '127.0.0.3', '127.0.0.4', '127.0.0.4'):
            s = self.tls(self.client, source)
            s.sendall(b'ping')
            self.assertEqual(s.recv(4), b'ping')
            held.append(s)
        self.addCleanup(lambda: [s.close() for s in held])
        self.assertFalse(self.echoes(self.client, '127.0.0.5'))
        renewed = self.pki.leaf('door2', 'door', 'inter')
        self.install_identity(*renewed)
        r = subprocess.run([str(self.sync)], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.served_serial(), renewed[2])

    def test_sync_reloads_the_served_certificate_and_fails_when_it_is_stale(self):
        self.assertEqual(self.served_serial(), self.door[2])
        renewed = self.pki.leaf('door2', 'door', 'inter')
        self.install_identity(*renewed)
        r = subprocess.run([str(self.sync)], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.served_serial(), renewed[2])
        # Unchanged: no reload, and the served certificate still checks out.
        r = subprocess.run([str(self.sync)], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        soon = time.strftime('%Y%m%d%H%M%SZ', time.gmtime(time.time() + 7200))
        short = self.pki.leaf('door3', 'door', 'inter', validity=('-not_after', soon))
        self.install_identity(*short)
        r = subprocess.run([str(self.sync)], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('expires within 8 hours', r.stderr)
        self.assertEqual(self.served_serial(), short[2])


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class TestEnvironment(unittest.TestCase):
    def test_inherited_sockets_never_reach_fleet(self):
        # A developer's shell holds the live agent, secrets, and SSH sockets. A test that removes "its"
        # socket must not find one of these through an inherited variable. Short paths: socket limits.
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            live = {name: Path(tmp) / name for name in ('FLEET_AGENT_SOCK', 'FLEET_SECRETS_SOCK', 'SSH_AUTH_SOCK')}
            for path in live.values():
                path.write_text('')
            env = dict(os.environ, **{name: str(path) for name, path in live.items()})
            result = subprocess.run([sys.executable, __file__, 'Fleet.test_linux_sockets_stay_under_the_test_home'], capture_output=True, text=True, env=env, timeout=240)
            for path in live.values():
                self.assertTrue(path.exists(), path)
            self.assertEqual(result.returncode, 0, result.stderr)


class GitconfigInclude(unittest.TestCase):
    def test_gitconfig_includes_the_fleet_fragment_last(self):
        for data in ['data:\n  name: T\n  email: t@example.com\n',
                     'data:\n  name: T\n  email: t@example.com\n  onepassword:\n    enabled: true\n'
                     '    ssh_agent: true\n    signing_public_key: "ssh-ed25519 AAAA"\n']:
            with tempfile.TemporaryDirectory() as tmp, self.subTest(data=data):
                config = Path(tmp) / 'chezmoi.yaml'
                config.write_text(data)
                text = subprocess.run(['chezmoi', '--config', str(config), '--source', str(ROOT), 'execute-template'],
                                      input=(ROOT / 'dot_gitconfig.tmpl').read_text(), capture_output=True, text=True,
                                      check=True, env=clean_env(HOME=tmp)).stdout
                includes = [l.strip() for l in text.splitlines() if l.strip().startswith('path =')]
                self.assertEqual(includes[-1], 'path = ~/.ssh/fleet/gitconfig')


class SshConfigInclude(unittest.TestCase):
    def test_modify_script_includes_fleet_config_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = home / 'chezmoi.yaml'
            config.write_text('data:\n  name: Test\n  email: test@example.com\n')
            env = clean_env(HOME=str(home))
            modifier = subprocess.run(['chezmoi', '--config', str(config), '--source', str(ROOT), 'execute-template'],
                                      input=(ROOT / 'private_dot_ssh/modify_private_config.tmpl').read_text(),
                                      capture_output=True, text=True, check=True, env=env).stdout
            # A config from before 2026-10-15 also includes ~/.ssh/provisioned/config. The modifier removes it.
            text = 'Include ~/.ssh/provisioned/config\nHost example\n    User me\n'
            for _ in range(2):
                text = subprocess.run(['bash', '-c', modifier], input=text, capture_output=True, text=True,
                                      check=True, env=env).stdout
            lines = text.splitlines()
            self.assertEqual(lines[0], 'Include ~/.ssh/fleet/config')
            self.assertEqual(text.count('Include ~/.ssh/fleet/config'), 1)
            self.assertNotIn('provisioned', text)
            self.assertIn('Host example\n    User me\n', text)

if __name__ == '__main__':
    unittest.main()
