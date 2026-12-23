"""bb-backup with a stub bb: an export is a tar file of a data directory, and an import unpacks it."""
import os
from pathlib import Path
import plistlib
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'dot_local/bin/executable_bb-backup'
URL = 'https://bb.example'

BB = r'''#!/bin/sh
echo "$BB_SERVER_URL $*" >> "$HOME/bb.log"
case "$1 $2" in
    "server export") [ ! -e "$HOME/export-fails" ] || { echo 'error: no server' >&2; exit 1; }; cp "$HOME/export.tar.gz" "$4" ;;
    "server import") mkdir -p "$5" && tar -xzf "$6" -C "$5" ;;
    *) exit 99 ;;
esac
'''


class BbBackup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        self.stub('bb', BB)
        self.stub('launchctl', '#!/bin/sh\necho "$*" >> "$HOME/launchctl.log"\n[ "$1" != print ] || [ -e "$HOME/stuck" ]\n')
        self.stub('fdesetup', '#!/bin/sh\necho "FileVault is On."\n')
        self.stub('uname', '#!/bin/sh\necho Darwin\n')
        self.dir = self.home / '.local/share/bb-backup'
        self.env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin', 'BB_SERVER_URL': URL}
        self.export()

    def stub(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def export(self, damage=False, threads=20):
        db = self.home / 'bb.db'
        db.unlink(missing_ok=True)
        with sqlite3.connect(db) as conn:
            conn.execute('CREATE TABLE threads (id TEXT, body TEXT)')
            conn.executemany('INSERT INTO threads VALUES (?, ?)', [(str(i), 'x' * 3000) for i in range(threads)])
        conn.close()
        if damage:
            data = bytearray(db.read_bytes())
            data[8192:16384] = b'\xff' * 8192
            db.write_bytes(data)
        with tarfile.open(self.home / 'export.tar.gz', 'w:gz') as tar:
            tar.add(db, 'bb.db')

    def run_script(self, *args, **env):
        return subprocess.run(['bash', str(SCRIPT), *args], env=dict(self.env, **env), capture_output=True, text=True, timeout=60)

    def copies(self):
        return sorted(p.name for p in self.dir.glob('bb-server-*.tar.gz'))

    def old(self, *days):
        self.dir.mkdir(parents=True, exist_ok=True)
        for day in days:
            (self.dir / f'bb-server-202001{day:02}T000000Z.tar.gz').write_text('old')

    def test_an_empty_copy_does_not_push_out_a_full_one(self):
        self.export(threads=0)
        self.assertEqual(self.run_script('run').returncode, 0)
        self.assertEqual(len(self.copies()), 1)
        result = self.run_script('run', BB_BACKUP_KEEP='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('older copies stay', result.stderr)
        self.assertEqual(len(self.copies()), 1)

    def test_the_daily_run_keeps_the_settings_of_the_install(self):
        self.assertEqual(self.run_script('install', URL, BB_BACKUP_KEEP='30', BB_BACKUP_DIR=str(self.home / 'copies')).returncode, 0)
        plist = plistlib.loads(next((self.home / 'Library/LaunchAgents').iterdir()).read_bytes())
        self.assertEqual(plist['EnvironmentVariables']['BB_BACKUP_KEEP'], '30')
        self.assertEqual(plist['EnvironmentVariables']['BB_BACKUP_DIR'], str(self.home / 'copies'))
        (self.home / 'stuck').touch()
        self.assertNotEqual(self.run_script('remove').returncode, 0)
        self.assertEqual(len(list((self.home / 'Library/LaunchAgents').iterdir())), 1)

    def test_run_keeps_a_checked_private_copy(self):
        result = self.run_script('run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('database ok, 20 threads', result.stdout)
        self.assertEqual(len(self.copies()), 1)
        self.assertEqual(stat.S_IMODE((self.dir / self.copies()[0]).stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)
        # Nothing else stays: a restored folder holds the server's credentials.
        self.assertEqual([p.name for p in self.dir.iterdir()], self.copies())

    def test_run_deletes_only_the_oldest_copies(self):
        self.old(1, 2, 3)
        (self.dir / 'log').write_text('')
        self.assertEqual(self.run_script('run', BB_BACKUP_KEEP='2').returncode, 0)
        self.assertEqual(self.copies()[0], 'bb-server-20200103T000000Z.tar.gz')
        self.assertEqual(len(self.copies()), 2)
        self.assertTrue((self.dir / 'log').exists())

    def test_a_failed_or_damaged_export_deletes_nothing(self):
        self.old(1, 2, 3)
        before = self.copies()
        (self.home / 'export-fails').write_text('')
        result = self.run_script('run', BB_BACKUP_KEEP='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no server', result.stderr)
        (self.home / 'export-fails').unlink()
        self.export(damage=True)
        result = self.run_script('run', BB_BACKUP_KEEP='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not restore', result.stderr)
        self.assertEqual(self.copies(), before)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), before)

    def test_run_refuses_bad_settings(self):
        for env in ({'BB_SERVER_URL': ''}, {'BB_SERVER_URL': 'https://x/<a>'}, {'BB_BACKUP_KEEP': '0'}):
            self.assertNotEqual(self.run_script('run', **env).returncode, 0, env)
        self.assertFalse((self.home / 'bb.log').exists())

    def test_check_and_status(self):
        for command in ('check', 'status'):
            self.assertNotEqual(self.run_script(command).returncode, 0)
        self.run_script('run')
        self.assertIn('20 threads', self.run_script('check').stdout)
        self.assertEqual(self.run_script('status').returncode, 0)
        old = time.time() - 31 * 3600
        os.utime(self.dir / self.copies()[0], (old, old))
        self.assertIn('older than 30 hours', self.run_script('status').stderr)

    def test_install_writes_a_daily_job(self):
        self.assertNotEqual(self.run_script('install', 'https://x/</string>').returncode, 0)
        result = self.run_script('install', URL)
        self.assertEqual(result.returncode, 0, result.stderr)
        plist = self.home / 'Library/LaunchAgents/dev.fleet.bb-backup.plist'
        job = plistlib.loads(plist.read_bytes())
        self.assertEqual(job['ProgramArguments'], [f'{self.home}/.local/bin/bb-backup', 'run'])
        self.assertEqual(job['EnvironmentVariables']['BB_SERVER_URL'], URL)
        self.assertIn('bootstrap', (self.home / 'launchctl.log').read_text())
        self.assertEqual(self.run_script('remove').returncode, 0)
        self.assertFalse(plist.exists())

    def test_install_needs_an_encrypted_disk(self):
        self.stub('fdesetup', '#!/bin/sh\necho "FileVault is Off."\n')
        result = self.run_script('install', URL)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('FileVault', result.stderr)


if __name__ == '__main__':
    unittest.main()
