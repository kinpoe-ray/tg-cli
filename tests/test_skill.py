import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import tg_cli as tg


class SkillTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / '团队 repo'
        self.repo.mkdir()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.claude = self.home / '.claude/skills/tg-cli'
        self.codex = self.home / '.agents/skills/tg-cli'
        for mock in (patch.object(Path, 'home', return_value=self.home),
                     patch.object(tg, 'state_dir', side_effect=AssertionError('read Telegram state')),
                     patch('socket.socket.connect', side_effect=AssertionError('network access'))):
            mock.start()
            self.addCleanup(mock.stop)

    def invoke(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                status = tg.main(['skill', 'install', *map(str, args)])
            except SystemExit as exc:
                status = exc.code
        self.assertEqual(status, code, err.getvalue())
        return out.getvalue() + err.getvalue()

    def check_skill(self, path):
        self.assertEqual({p.relative_to(path).as_posix() for p in path.rglob('*') if p.is_file()},
                         {'SKILL.md', 'references/desktop.md', 'scripts/track.py', '.tg-cli.json'})
        self.assertIn('name: tg-cli', (path / 'SKILL.md').read_text(encoding='utf-8'))
        self.assertIn('--from-export', (path / 'scripts/track.py').read_text(encoding='utf-8'))
        receipt = (path / '.tg-cli.json').read_text(encoding='utf-8')
        self.assertEqual(json.loads(receipt)['version'], tg.VERSION)
        self.assertNotIn(str(self.root), receipt)

    def test_monorepo_preview_and_custom_subdir_are_isolated(self):
        manifest = self.repo / 'skills-manifest.json'
        manifest.write_bytes(b'unchanged')
        target = self.repo / 'skills/core/tg-cli'
        args = ('--monorepo', self.repo, '--subdir', 'skills/core')
        preview = self.invoke(*args)
        self.assertIn(str(target), preview)
        self.assertIn('--apply', preview)
        self.assertEqual(list(self.repo.iterdir()), [manifest])
        self.invoke(*args, '--apply')
        self.check_skill(target)
        self.assertEqual(manifest.read_bytes(), b'unchanged')
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_monorepo_default_replays_without_writing(self):
        args = ('--monorepo', self.repo, '--apply')
        self.invoke(*args)
        target = self.repo / 'skills/tg-cli'
        self.check_skill(target)
        with patch.object(Path, 'write_bytes', side_effect=AssertionError('rewrote files')), \
                patch.object(Path, 'rename', side_effect=AssertionError('replaced directory')):
            self.assertIn('已是最新', self.invoke(*args))

    def test_project_layout_and_git_line_endings(self):
        args = ('--monorepo', self.repo, '--subdir', '.agents/skills', '--apply')
        self.invoke(*args)
        target = self.repo / '.agents/skills/tg-cli'
        self.check_skill(target)
        guide = target / 'SKILL.md'
        crlf = guide.read_bytes().replace(b'\n', b'\r\n')
        guide.write_bytes(crlf)
        self.assertIn('已是最新', self.invoke(*args))
        self.assertEqual(guide.read_bytes(), crlf)
        self.assertFalse(self.codex.exists())

    def test_damaged_bundle_does_not_create_directories(self):
        original = Path(tg.tg_skill.__file__).parent / 'bundle.json'
        data = json.loads(original.read_bytes())
        data['files']['scripts/track.py'] = ['changed']
        broken = self.root / 'bundle.json'
        broken.write_text(json.dumps(data), encoding='utf-8')
        with patch.object(tg.tg_skill.resources, 'files', return_value=self.root):
            self.assertIn('校验失败', self.invoke('--monorepo', self.repo, '--apply', code=1))
        self.assertEqual(list(self.repo.iterdir()), [])

    def test_one_host_or_both(self):
        self.invoke('--target', 'both')
        self.assertEqual(list(self.home.iterdir()), [])
        self.invoke('--target', 'codex', '--apply')
        self.check_skill(self.codex)
        self.assertFalse(self.claude.exists())
        self.invoke('--target', 'both', '--apply')
        self.check_skill(self.claude)
        self.check_skill(self.codex)

    def test_rejects_ambiguous_or_escaping_targets(self):
        for args in [(), ('--target', 'both', '--monorepo', self.repo),
                     ('--target', 'claude', '--subdir', 'skills'), ('--monorepo', ''),
                     ('--monorepo', self.repo, '--ap')]:
            with self.subTest(args=args):
                self.invoke(*args, code=2)
        for subdir in ('', '../outside', 'nested/../outside', '/absolute', 'C:\\outside', '.git/hooks'):
            with self.subTest(subdir=subdir):
                self.invoke('--monorepo', self.repo, '--subdir', subdir, '--apply', code=2)
        self.invoke('--monorepo', self.repo / 'missing', '--apply', code=1)
        self.assertEqual(list(self.repo.iterdir()), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_both_hosts_preflight_before_writing(self):
        self.codex.mkdir(parents=True)
        source = self.codex / 'SKILL.md'
        source.write_bytes(b'managed elsewhere')
        self.invoke('--target', 'both', '--apply', code=1)
        self.assertFalse(self.claude.exists())
        self.assertEqual(source.read_bytes(), b'managed elsewhere')

    def test_no_replace_of_local_edits_extra_files_or_broken_receipt(self):
        args = ('--target', 'claude', '--apply')
        self.invoke(*args)
        for name in ('scripts/track.py', 'local.txt', '.tg-cli.json'):
            with self.subTest(name=name):
                path = self.claude / name
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(b'local edit')
                self.invoke(*args, code=1)
                self.assertEqual(path.read_bytes(), b'local edit')
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def test_managed_update_preserves_original_on_failure(self):
        args = ('--monorepo', self.repo, '--apply')
        target = self.repo / 'skills/tg-cli'
        with patch.object(tg, 'VERSION', '0.3.0'):
            self.invoke(*args)
        original = (target / '.tg-cli.json').read_bytes()
        self.invoke(*args[:-1])
        self.assertEqual((target / '.tg-cli.json').read_bytes(), original)
        rename = Path.rename

        def fail_publish(path, dest):
            if dest == target and path.name == 'new':
                raise OSError('simulated publication failure')
            return rename(path, dest)

        with patch.object(Path, 'rename', fail_publish):
            self.invoke(*args, code=1)
        self.assertEqual((target / '.tg-cli.json').read_bytes(), original)
        self.invoke(*args)
        self.check_skill(target)
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_symlink_in_subdir_or_at_destination_is_never_followed(self):
        outside = self.root / 'outside'
        outside.mkdir()
        for relative in ('skills', 'skills/tg-cli'):
            link = self.repo / relative
            link.parent.mkdir(exist_ok=True)
            try:
                link.symlink_to(outside, target_is_directory=True)
            except OSError as error:
                self.skipTest(f'symlinks unavailable: {error}')
            self.invoke('--monorepo', self.repo, '--apply', code=1)
            self.assertTrue(link.is_symlink())
            self.assertEqual(list(outside.iterdir()), [])
            link.unlink()
