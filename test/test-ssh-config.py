import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FORWARD_ALL = 'Host *\n    ForwardAgent yes\n'


class SshConfig(unittest.TestCase):
    """The modify script of ~/.ssh/config."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def apply(self, config, ssh_agent=False):
        data = json.dumps({'onepassword': {'ssh_agent': ssh_agent}})
        script = subprocess.run(['chezmoi', 'execute-template', '--source', str(ROOT), '--override-data', data],
                                input=(ROOT / 'private_dot_ssh/modify_private_config.tmpl').read_text(),
                                capture_output=True, text=True, check=True).stdout
        return subprocess.run(['/bin/bash', '-c', script], input=config, capture_output=True, text=True, check=True).stdout

    def forwards(self, config, host, *options):
        # Without the include, which reads the settings of this machine.
        path = self.tmp / 'config'
        path.write_text(config.replace('Include ~/.ssh/fleet/config\n', ''))
        out = subprocess.run(['ssh', '-G', '-F', str(path), *options, host], capture_output=True, text=True, check=True).stdout
        return 'forwardagent yes' in out.splitlines()

    def test_only_the_named_machines_can_get_the_agent(self):
        """A tool such as Brev adds its own file, and that turns forwarding on for its hosts."""
        brev = self.tmp / 'brev'
        brev.write_text('Host rented\n    ForwardAgent yes\n')
        config = self.apply(f'Include "{brev}"\n{FORWARD_ALL}')
        for host in ('spark-p', 'spark-d', 'mac-mini-m6', 'spark-d.example.ts.net'):
            self.assertTrue(self.forwards(config, host), host)
        for host in ('rented', 'gb300', '192.0.2.7', 'spark-p.example.com', 'not-spark-p'):
            self.assertFalse(self.forwards(config, host), host)
        self.assertTrue(self.forwards(config, 'rented', '-A'))

    def test_the_rule_turns_nothing_on(self):
        self.assertFalse(self.forwards(self.apply(''), 'spark-p'))

    def test_a_second_apply_changes_nothing(self):
        for ssh_agent in (False, True):
            for config in ('', FORWARD_ALL, 'Host a\n    User b\n\n' + FORWARD_ALL):
                once = self.apply(config, ssh_agent)
                self.assertEqual(self.apply(once, ssh_agent).rstrip(), once.rstrip())
                self.assertEqual(once.count('ForwardAgent no'), 1)
                self.assertIn(config.strip(), once)


if __name__ == '__main__':
    unittest.main()
