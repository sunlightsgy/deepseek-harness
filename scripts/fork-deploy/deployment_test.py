"""Negative controls for release extraction and activation failure recovery."""
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import server


class ArchiveTests(unittest.TestCase):
    def archive(self, entries):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as archive:
            for name, target in entries:
                member = tarfile.TarInfo(name)
                if target is not None:
                    member.type = tarfile.SYMTYPE
                    member.linkname = target
                archive.addfile(member)
        data.seek(0)
        return tarfile.open(fileobj=data)

    def test_runtime_and_internal_bin_link(self):
        with self.archive([('runtime/package.json', None),
                           ('runtime/node_modules/.bin/dsh', '../@deepseek-ai/dsh/lib/bin.js')]) as archive:
            self.assertEqual(len(server.validate_archive(archive)), 2)

    def test_traversal_and_external_links(self):
        for entries in [[('runtime/../../escape', None)], [('runtime/a', '/root/file')],
                        [('runtime/a', '../escape')], [('runtime/a', None), ('runtime/a', None)],
                        [('runtime/a', 'b'), ('runtime/a/file', None)]]:
            with self.subTest(entries=entries), self.archive(entries) as archive:
                with self.assertRaises(ValueError):
                    server.validate_archive(archive)


class ActivationTests(unittest.TestCase):
    def test_failed_activation_restores_code_and_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            old = root / 'old'
            new = root / 'new'
            old.mkdir()
            new.mkdir()
            state = root / 'state'
            state.mkdir()
            (state / 'session').write_text('before')
            (root / 'current').symlink_to(old)
            config = {'root': directory, 'state': str(state), 'backups': str(root / 'backups'),
                      'legacy_persistence': {'session': 4, 'storage': 1, 'session_query': 8}}
            metadata = {'persistence': config['legacy_persistence'], 'commit': 'a' * 40}
            starts = []

            def start(_config):
                starts.append((root / 'current').resolve())
                if len(starts) == 1:
                    (state / 'session').write_text('after')
                    raise RuntimeError('failed website check')

            with patch.object(server, 'stop'), patch.object(server, 'start', side_effect=start):
                with self.assertRaisesRegex(RuntimeError, 'failed website check'):
                    server.activate(config, new, metadata)
            self.assertEqual(starts, [new, old])
            self.assertEqual((root / 'current').resolve(), old)
            self.assertEqual((state / 'session').read_text(), 'before')
            self.assertEqual(json.loads((root / 'transaction.json').read_text())['status'], 'restored')

    def test_format_change_rejected_before_service_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            old = root / 'old'
            old.mkdir()
            (root / 'current').symlink_to(old)
            config = {'root': directory, 'legacy_persistence': {'session': 4}}
            with patch.object(server, 'stop') as stop:
                with self.assertRaisesRegex(ValueError, 'persistence version changed'):
                    server.activate(config, root / 'new', {'persistence': {'session': 5}})
                stop.assert_not_called()

    def test_successful_release_then_rollback_restores_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            old = root / 'old'
            new = root / 'new'
            old.mkdir()
            new.mkdir()
            state = root / 'state'
            state.mkdir()
            (state / 'session').write_text('before')
            (root / 'current').symlink_to(old)
            config = {'root': str(root), 'state': str(state), 'backups': str(root / 'backups'),
                      'legacy_persistence': {'session': 4, 'storage': 1, 'session_query': 8}}
            metadata = {'persistence': config['legacy_persistence'], 'commit': 'b' * 40}
            with patch.object(server, 'stop'), patch.object(server, 'start'):
                server.activate(config, new, metadata)
                self.assertEqual((root / 'current').resolve(), new)
                (state / 'session').write_text('new data')
                server.rollback(config)
            self.assertEqual((root / 'current').resolve(), old)
            self.assertEqual((state / 'session').read_text(), 'before')
            retained = list(root.glob('.dsh-failed-state-*/session'))
            self.assertTrue(any(path.read_text() == 'new data' for path in retained))

    def test_interrupted_switch_recovered_without_new_deployment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            old = root / 'old'
            new = root / 'new'
            old.mkdir()
            new.mkdir()
            state = root / 'state'
            state.mkdir()
            (state / 'session').write_text('before')
            (root / 'current').symlink_to(old)
            config = {'root': str(root), 'state': str(state), 'backups': str(root / 'backups')}
            backup = server.backup_state(config, old, new)
            server.atomic_json(root / 'transaction.json', {'status': 'switching', 'previous': str(old),
                                                        'selected': str(new), 'backup': str(backup)})
            server.set_current(root / 'current', new)
            (state / 'session').write_text('during switch')
            with patch.object(server, 'stop'), patch.object(server, 'start'):
                server.rollback(config)
            self.assertEqual((root / 'current').resolve(), old)
            self.assertEqual((state / 'session').read_text(), 'before')


if __name__ == '__main__':
    unittest.main()
