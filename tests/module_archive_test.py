import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class ModuleArchiveTest(unittest.TestCase):
    def test_only_declared_server_is_signed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / 'sample'
            for path in ('dist/ui', 'dist/bin', 'dist/backend'):
                (module / path).mkdir(parents=True)
            server = Path('/bin/true').read_bytes()
            architecture = {62: 'amd64', 183: 'arm64'}[int.from_bytes(server[18:20], 'little')]
            (module / 'manifest.json').write_text(json.dumps(dict(id='sample', version='1', architecture=architecture, service='bin/server')))
            for path in ('LICENSE', 'NOTICE', 'dist/ui/index.js', 'dist/bin/old-worker', 'dist/backend/legacy.py'):
                (module / path).write_text('fixture')
            (module / 'dist/bin/server').write_bytes(server)
            key = root / 'test.key'
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', key], check=True)
            builder = Path(__file__).resolve().parents[1] / 'modules/build-archives.py'
            command = [sys.executable, builder, '--root', root, '--key', key, '--module', 'sample']
            subprocess.run(command, check=True, capture_output=True)
            with zipfile.ZipFile(next((root / 'dist').glob('*.panasms'))) as archive:
                manifest = json.loads(archive.read('modules/sample/manifest.json'))
                self.assertEqual(set(manifest['files']), {'LICENSE', 'NOTICE', 'ui/index.js', 'bin/server'})
            (module / 'dist/bin/server').write_text('#!/usr/bin/python3\n')
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)

    def test_cloud_sync_download_contains_the_current_authorization_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / 'cloud-sync'
            for path in ('dist/ui', 'dist/bin', 'dist/backend', 'tools'):
                (module / path).mkdir(parents=True)
            server = Path('/bin/true').read_bytes()
            architecture = {62: 'amd64', 183: 'arm64'}[int.from_bytes(server[18:20], 'little')]
            (module / 'manifest.json').write_text(json.dumps(dict(id='cloud-sync', version='1', architecture=architecture, operations='bin/server')))
            for path in ('LICENSE', 'NOTICE', 'dist/ui/index.js', 'dist/backend/authorize.go'):
                (module / path).write_text('stale fixture')
            source = b'package main\nfunc main() {}\n'
            (module / 'tools/authorize.go').write_bytes(source)
            (module / 'dist/bin/server').write_bytes(server)
            key = root / 'test.key'
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', key], check=True)
            builder = Path(__file__).resolve().parents[1] / 'modules/build-archives.py'
            subprocess.run([sys.executable, builder, '--root', root, '--key', key, '--module', 'cloud-sync'], check=True, capture_output=True)
            with zipfile.ZipFile(next((root / 'dist').glob('*.panasms'))) as archive:
                manifest = json.loads(archive.read('modules/cloud-sync/manifest.json'))
                self.assertEqual(archive.read('modules/cloud-sync/backend/authorize.go'), source)
                self.assertEqual(manifest['files']['backend/authorize.go'], hashlib.sha256(source).hexdigest())
                self.assertEqual(archive.read('modules/cloud-sync/bin/server'), server)
