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
            (module / 'manifest.json').write_text(json.dumps(dict(id='sample', version='1', architecture='amd64', service='bin/server')))
            for path in ('LICENSE', 'NOTICE', 'dist/ui/index.js', 'dist/bin/old-worker', 'dist/backend/legacy.py'):
                (module / path).write_text('fixture')
            (module / 'dist/bin/server').write_bytes(Path('/bin/true').read_bytes())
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
