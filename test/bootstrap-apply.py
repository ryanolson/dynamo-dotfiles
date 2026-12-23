"""Drive init_dotfiles from bootstrap.sh."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BootstrapApply(unittest.TestCase):
    def test_failed_entry_does_not_stop_the_rest_of_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            # bootstrap.sh ends with `main "$@"`; drop that line so its functions can be sourced.
            lines = (ROOT / 'bootstrap.sh').read_text().splitlines()
            self.assertEqual(lines[-1].strip(), 'main "$@"')
            (tmp / 'bootstrap.sh').write_text('\n'.join(lines[:-1]) + '\n')
            log = tmp / 'log'
            # Like chezmoi: without --keep-going, apply stops at the failing install script and skips
            # the entries after it. With --keep-going, it applies them and still exits 1.
            stub = tmp / 'chezmoi'
            stub.write_text('#!/bin/bash\necho "$*" >> "{log}"\n'
                            'if [ "$1" = apply ]; then\n'
                            '  case " $* " in *" --keep-going "*) echo rest-applied >> "{log}" ;; esac\n'
                            '  exit 1\nfi\n'.format(log=log))
            stub.chmod(0o755)
            result = subprocess.run(
                ['bash', '-c', 'source "$1"; NO_SUDO=0; REPO_URL=x; init_dotfiles', 'bash', str(tmp / 'bootstrap.sh')],
                env={'HOME': str(tmp), 'PATH': '{}:/usr/bin:/bin'.format(tmp), 'DOTFILES_NAME': 'T',
                     'DOTFILES_EMAIL': 't@example.com'}, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=30)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn('rest-applied', log.read_text())


@unittest.skipUnless(shutil.which('chezmoi'), 'needs chezmoi')
class PinnedDotfiles(unittest.TestCase):
    """The real chezmoi and git, with a small dotfiles repository that has one commit after the pinned one."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.home = self.dir / 'home'
        self.home.mkdir()
        lines = (ROOT / 'bootstrap.sh').read_text().splitlines()
        (self.dir / 'bootstrap.sh').write_text('\n'.join(lines[:-1]) + '\n')
        self.env = {'HOME': str(self.home), 'PATH': f'{Path(shutil.which("chezmoi")).parent}:/usr/bin:/bin', 'DOTFILES_NAME': 'T',
                    'DOTFILES_EMAIL': 't@example.com', 'GIT_CONFIG_NOSYSTEM': '1',
                    **{f'GIT_{who}_{what}': 't@example.com' for who in ('AUTHOR', 'COMMITTER') for what in ('NAME', 'EMAIL')}}
        self.origin = self.dir / 'origin'
        self.git('init', '-q', '-b', 'main', str(self.origin), cwd=self.dir)
        self.approved, self.newest = self.commit('approved'), self.commit('newest')
        self.source = self.home / '.local/share/chezmoi'

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd or self.origin, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, text):
        # The configuration template must come from the pinned commit too.
        (self.origin / '.chezmoi.yaml.tmpl').write_text(f'data:\n  from: {text}\n')
        (self.origin / 'marker.tmpl').write_text(text + ' {{ .from }}\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', text)
        return self.git('rev-parse', 'HEAD')

    def bootstrap(self, ref):
        env = dict(self.env, **({'DOTFILES_REF': ref} if ref else {}))
        return subprocess.run(['bash', '-c', 'source "$1"; NO_SUDO=0; REPO_URL=$2; init_dotfiles', 'bash',
                               str(self.dir / 'bootstrap.sh'), str(self.origin)], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60)

    def marker(self):
        return (self.home / 'marker').read_text().strip()

    def test_the_pinned_commit_is_installed_and_a_later_run_moves_forward(self):
        for ref, text in ((self.approved, 'approved'), (self.approved, 'approved'), (self.newest, 'newest')):
            result = self.bootstrap(ref)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(self.marker(), f'{text} {text}')
            self.assertEqual(self.git('rev-parse', 'HEAD', cwd=self.source), ref)
        # chezmoi update needs a branch that follows origin.
        self.assertEqual(self.git('rev-parse', '--abbrev-ref', 'main@{upstream}', cwd=self.source), 'origin/main')

    def test_without_a_pin_the_newest_commit_is_installed(self):
        self.assertEqual(self.bootstrap('').returncode, 0)
        self.assertEqual(self.marker(), 'newest newest')

    def test_nothing_is_applied_when_the_source_cannot_be_at_the_commit(self):
        for label, ref in (('missing', 'a' * 40), ('short', self.approved[:12])):
            with self.subTest(label):
                self.assertNotEqual(self.bootstrap(ref).returncode, 0)
                self.assertFalse((self.home / 'marker').exists())
                shutil.rmtree(self.source, ignore_errors=True)
        self.assertEqual(self.bootstrap(self.newest).returncode, 0)
        (self.home / 'marker').unlink()
        self.assertIn('newer commits', self.bootstrap(self.approved).stdout)
        (self.source / 'marker.tmpl').write_text('local')
        self.assertIn('local changes', self.bootstrap(self.newest).stdout)
        self.assertFalse((self.home / 'marker').exists())


if __name__ == '__main__':
    unittest.main()
