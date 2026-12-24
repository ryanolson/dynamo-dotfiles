"""bb-backup with a stub bb: an export is a tar file of a data directory, and an import unpacks it."""
import os
from pathlib import Path
import datetime
import plistlib
import shutil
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


RCLONE = shutil.which('rclone')
AGE = shutil.which('age')
KEYGEN = shutil.which('age-keygen')

# The real rclone, with a log and a way to fail or to damage one step.
RCLONE_WRAPPER = r'''#!/bin/sh
echo "$*" >> "$HOME/rclone.log"
if [ -e "$HOME/rclone-fails" ]; then
    case "$*" in $(cat "$HOME/rclone-fails")) echo "Failed: couldn't fetch token: invalid_grant" >&2; exit 1 ;; esac
fi
if [ -e "$HOME/upload-damaged" ] && [ "$1" = cat ]; then echo damaged; exit 0; fi
exec @RCLONE@ "$@"
'''


@unittest.skipUnless(RCLONE and AGE and KEYGEN, 'needs rclone and age')
class Drive(BbBackup):
    """The off-site copy, with the real rclone and age. The remote is a local folder."""

    def setUp(self):
        super().setUp()
        self.stub('rclone', RCLONE_WRAPPER.replace('@RCLONE@', RCLONE))
        (self.bin / 'age').symlink_to(AGE)
        self.stub('osascript', '#!/bin/sh\necho "$*" >> "$HOME/osascript.log"\n')
        self.identity = subprocess.run([KEYGEN], capture_output=True, text=True, check=True).stdout
        self.conf = self.home / '.config/bb-backup'
        self.conf.mkdir(parents=True)
        recipient = subprocess.run([KEYGEN, '-y'], input=self.identity, capture_output=True, text=True, check=True).stdout
        (self.conf / 'recipients.txt').write_text(recipient)
        self.remote = self.home / 'remote'
        self.remote.mkdir()
        (self.conf / 'rclone.conf').write_text(f'[off]\ntype = alias\nremote = {self.remote}\n')
        self.settings()
        self.folder = self.remote / 'bb'

    def settings(self, **changes):
        values = {'remote': 'off:bb', 'recipients': '~/.config/bb-backup/recipients.txt',
                  'rclone_config': '~/.config/bb-backup/rclone.conf', **changes}
        (self.conf / 'drive.conf').write_text('# comment\n' + ''.join(f'{k}={v}\n' for k, v in values.items() if v))

    def remote_names(self):
        return sorted(p.name for p in self.folder.iterdir()) if self.folder.exists() else []

    def remote_old(self, *days, marker=True):
        self.folder.mkdir(exist_ok=True)
        for day in days:
            name = f'bb-server-202001{day:02}T000000Z.tar.gz.age'
            (self.folder / name).write_text('old')
            if marker:
                (self.folder / f'{name}.sha256').write_text('old')

    def restore(self, *args, identity=None):
        return subprocess.run(['bash', str(SCRIPT), 'drive', 'restore', *args], env=self.env, capture_output=True,
                              text=True, timeout=60, input=self.identity if identity is None else identity)

    def test_run_uploads_an_encrypted_copy_that_restores(self):
        result = self.run_script('run')
        self.assertEqual(result.returncode, 0, result.stderr)
        name = self.copies()[0]
        self.assertEqual(self.remote_names(), [f'{name}.age', f'{name}.age.sha256'])
        self.assertTrue((self.folder / f'{name}.age').read_bytes().startswith(b'age-encryption.org/v1'))
        self.assertEqual([p.name for p in self.dir.iterdir()], [name])
        out = self.home / 'restored.tar.gz'
        result = self.restore('-o', str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('database ok, 20 threads', result.stdout)
        self.assertEqual(out.read_bytes(), (self.dir / name).read_bytes())
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        self.assertNotEqual(self.restore('-o', str(out)).returncode, 0)
        self.assertEqual([p.name for p in self.dir.iterdir()], [name])

    def test_the_drive_keeps_as_many_copies_and_deletes_older_leftovers(self):
        self.remote_old(1, marker=False)
        self.remote_old(2, 3, 4)
        self.remote_old(5, marker=False)
        (self.folder / 'other.txt').write_text('mine')
        self.assertEqual(self.run_script('run', BB_BACKUP_KEEP='2').returncode, 0)
        kept = self.remote_names()
        # Copy 5 has no marker, so it does not count as one of the two.
        self.assertEqual([n for n in kept if '2020010' in n],
                         ['bb-server-20200104T000000Z.tar.gz.age', 'bb-server-20200104T000000Z.tar.gz.age.sha256',
                          'bb-server-20200105T000000Z.tar.gz.age'])
        self.assertIn('other.txt', kept)
        self.assertEqual(len(kept), 6)
        deleted = [line for line in (self.home / 'rclone.log').read_text().splitlines() if line.startswith('deletefile')]
        self.assertEqual(len(deleted), 5)
        for line in deleted:
            self.assertIn('--drive-use-trash=false', line)
        time.sleep(1.1)  # The name of a copy has the second in it, and the same copy is not uploaded twice.
        (self.home / 'rclone-fails').write_text('deletefile*')
        self.assertIn('was not deleted', self.run_script('run', BB_BACKUP_KEEP='1').stderr)

    def test_a_failed_upload_keeps_the_local_copy_and_deletes_nothing(self):
        self.remote_old(1, 2, 3)
        before = self.remote_names()
        for pattern in ('copyto*', 'cat*', '*sha256', 'lsf*'):
            (self.home / 'rclone-fails').write_text(pattern)
            result = self.run_script('run', BB_BACKUP_KEEP='1')
            self.assertNotEqual(result.returncode, 0, pattern)
            self.assertIn('invalid_grant', result.stderr)
            self.assertEqual(len(self.copies()), 1)
            self.assertTrue(set(before) <= set(self.remote_names()), pattern)
        (self.home / 'rclone-fails').unlink()
        (self.home / 'upload-damaged').touch()
        time.sleep(1.1)
        result = self.run_script('run', BB_BACKUP_KEEP='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not match', result.stderr)
        self.assertTrue(set(before) <= set(self.remote_names()))
        newest = self.copies()[-1]
        self.assertNotIn(f'{newest}.age.sha256', self.remote_names())

    def test_drive_settings_are_checked_before_an_upload(self):
        self.run_script('run')
        (self.home / 'rclone.log').unlink()
        for bad in ({'remote': ''}, {'remote': 'off:'}, {'remote': 'off:../x'}, {'remote': '--config=x:y'},
                    {'recipients': ''}, {'recipients': '~/none'}, {'rclone_config': '~/none'}, {'typo': 'x'}):
            self.settings(**bad)
            result = self.run_script('drive', 'upload')
            self.assertNotEqual(result.returncode, 0, bad)
            self.assertIn('drive.conf', result.stderr)
        self.assertFalse((self.home / 'rclone.log').exists())

    def test_the_password_command_reaches_rclone(self):
        self.settings(rclone_password_command='secret-tool get "a b"')
        self.stub('rclone', '#!/bin/sh\nenv | grep ^RCLONE_ > "$HOME/rclone.env"\nexit 1\n')
        self.run_script('drive', 'status')
        env = (self.home / 'rclone.env').read_text()
        self.assertIn('RCLONE_PASSWORD_COMMAND=secret-tool get "a b"\n', env)
        self.assertIn('RCLONE_ASK_PASSWORD=false\n', env)

    def test_status_reports_both_places(self):
        result = self.run_script('drive', 'status')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no complete copy', result.stderr)
        self.run_script('run')
        self.remote_old(1)
        result = self.run_script('status')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 2)
        for path in self.folder.iterdir():
            path.unlink()
        self.remote_old(1)
        result = self.run_script('status')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('older than 30 hours', result.stderr)
        # A missing local copy must not hide the state of the Drive.
        shutil.rmtree(self.dir)
        result = self.run_script('status')
        self.assertIn('there is no copy', result.stderr)
        self.assertIn('older than 30 hours', result.stderr)
        # A leftover without its marker is not a copy.
        (self.home / 'rclone-fails').write_text('lsf*')
        self.assertIn('invalid_grant', self.run_script('drive', 'status').stderr)

    def test_restore_refuses_a_changed_copy_and_a_wrong_key(self):
        self.run_script('run')
        other = subprocess.run([KEYGEN], capture_output=True, text=True, check=True).stdout
        self.assertNotEqual(self.restore(identity=other).returncode, 0)
        self.assertNotEqual(self.restore(identity='').returncode, 0)
        file = next(self.folder.glob('*.age'))
        file.write_bytes(file.read_bytes() + b'x')
        result = self.restore()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not match', result.stderr)
        self.assertEqual([p.name for p in self.dir.iterdir()], self.copies())

    def test_restore_takes_a_named_copy(self):
        self.run_script('run')
        name = self.remote_names()[0]
        self.remote_old(1)
        self.assertEqual(self.restore(name).returncode, 0)
        result = self.restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(self.copies()[0], result.stdout)
        for bad in ('bb-server-20200101T000000Z.tar.gz.age', 'bb-server-20210101T000000Z.tar.gz.age', '../x', 'a', '-x'):
            self.assertNotEqual(self.restore(bad).returncode, 0, bad)

    def test_watch_notifies_only_about_a_problem(self):
        self.assertEqual(self.run_script('drive', 'watch').returncode, 0)
        plist = self.home / 'Library/LaunchAgents/dev.fleet.bb-backup-watch.plist'
        job = plistlib.loads(plist.read_bytes())
        self.assertEqual(job['ProgramArguments'][1:], ['drive', 'notify'])
        self.run_script('run')
        self.assertEqual(self.run_script('drive', 'notify').returncode, 0)
        self.assertFalse((self.home / 'osascript.log').exists())
        (self.home / 'rclone-fails').write_text('lsf*')
        self.assertNotEqual(self.run_script('drive', 'notify', BB_BACKUP_RETRY_SECONDS='0').returncode, 0)
        self.assertIn('display notification', (self.home / 'osascript.log').read_text())
        self.assertEqual(self.run_script('remove').returncode, 0)
        self.assertFalse(plist.exists())

    def remote_at(self, hours):
        self.folder.mkdir(exist_ok=True)
        when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=hours)
        name = f'bb-server-{when:%Y%m%dT%H%M%SZ}.tar.gz.age'
        for file in (name, f'{name}.sha256'):
            (self.folder / file).write_text('x')

    def test_status_knows_the_age_of_an_upload(self):
        self.remote_at(-31)
        self.assertNotEqual(self.run_script('drive', 'status').returncode, 0)
        self.remote_at(-29)
        self.assertEqual(self.run_script('drive', 'status').returncode, 0)
        # A clock that was ahead must not hide that the uploads stopped.
        self.remote_at(48)
        result = self.run_script('drive', 'status')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('future', result.stderr)

    def test_a_repeated_upload_leaves_a_good_one_alone(self):
        self.run_script('run')
        (self.home / 'rclone-fails').write_text('copyto*')
        result = self.run_script('drive', 'upload')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('already uploaded', result.stdout)
        self.assertEqual(self.restore_all(), 0)

    def restore_all(self):
        (self.home / 'rclone-fails').unlink(missing_ok=True)
        return self.restore().returncode

    def test_a_damaged_upload_is_replaced_and_does_not_count_until_then(self):
        self.run_script('run')
        for pattern in ('copyto*age', 'copyto*sha256'):
            file = next(self.folder.glob('*.age'))
            file.write_bytes(b'damaged')
            (self.home / 'rclone-fails').write_text(pattern)
            self.assertNotEqual(self.run_script('drive', 'upload').returncode, 0)
            (self.home / 'rclone-fails').unlink()
            self.assertIn('no complete copy', self.run_script('drive', 'status').stderr)
            self.assertEqual(self.run_script('drive', 'upload').returncode, 0)
            self.assertEqual(self.restore().returncode, 0)

    def test_only_one_upload_runs_at_a_time(self):
        self.run_script('run')
        lock = self.dir / '.upload.lock'
        # The script knows a live run by its process.
        live = subprocess.Popen(['/bin/bash', '-c', 'sleep 30; :', 'bb-backup'])
        other = subprocess.Popen(['/bin/sleep', '30'])
        for process in (live, other):
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
        for pid, blocked in ((live.pid, True), (other.pid, False), (999999, False)):
            lock.symlink_to(str(pid))
            leftover = self.dir / f'.work.{pid}.abc'
            leftover.mkdir()
            (leftover / 'secret').write_text('x')
            result = self.run_script('drive', 'upload')
            self.assertEqual(result.returncode != 0, blocked, result.stderr)
            self.assertEqual(lock.is_symlink(), blocked)
            self.assertEqual(leftover.exists(), blocked)
            if blocked:
                self.assertIn('another upload', result.stderr)
                lock.unlink()
                shutil.rmtree(leftover)

    def test_copies_from_the_future_do_not_push_out_the_new_one(self):
        self.remote_at(24 * 200)
        self.remote_at(24 * 201)
        self.dir.mkdir(parents=True)
        (self.dir / 'bb-server-20990101T000000Z.tar.gz').write_text('x')
        result = self.run_script('run', BB_BACKUP_KEEP='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.copies()), 2)
        self.assertEqual(len(self.remote_names()), 6)
        self.assertEqual(self.restore(f'{self.copies()[0]}.age').returncode, 0)

    def test_an_empty_copy_is_not_uploaded(self):
        self.remote_old(1, 2)
        before = self.remote_names()
        self.export(threads=0)
        result = self.run_script('run', BB_BACKUP_KEEP='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('not uploaded', result.stderr)
        self.assertEqual(self.remote_names(), before)

    def test_a_manual_upload_deletes_no_upload(self):
        self.run_script('run')
        self.remote_at(-1)
        self.remote_at(-2)
        before = self.remote_names()
        older = self.dir / 'bb-server-20200101T000000Z.tar.gz'
        shutil.copy(self.dir / self.copies()[0], older)
        self.assertEqual(self.run_script('drive', 'upload', str(older), BB_BACKUP_KEEP='1').returncode, 0)
        self.assertEqual(self.remote_names(), sorted([*before, f'{older.name}.age', f'{older.name}.age.sha256']))

    def test_a_listing_without_the_new_upload_deletes_nothing(self):
        self.remote_old(1, 2, 3)
        before = self.remote_names()
        listing = '\\n'.join(before)
        self.stub('rclone', f'#!/bin/sh\n[ "$1" != lsf ] || {{ printf "{listing}\\n"; exit 0; }}\nexec {RCLONE} "$@"\n')
        self.assertNotEqual(self.run_script('run', BB_BACKUP_KEEP='1').returncode, 0)
        self.assertTrue(set(before) <= set(self.remote_names()))

    def test_watch_tries_again_when_the_laptop_is_offline(self):
        self.run_script('run')
        self.stub('rclone', f'#!/bin/sh\necho x >> "$HOME/tries"\n[ "$(wc -l < "$HOME/tries")" -ge 3 ] || exit 1\nexec {RCLONE} "$@"\n')
        self.assertEqual(self.run_script('drive', 'notify', BB_BACKUP_RETRY_SECONDS='0').returncode, 0)
        self.assertFalse((self.home / 'osascript.log').exists())

    def test_watch_needs_drive_settings(self):
        (self.conf / 'drive.conf').unlink()
        self.assertNotEqual(self.run_script('drive', 'watch').returncode, 0)


if __name__ == '__main__':
    unittest.main()
