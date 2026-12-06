"""Small regression checks for interrupted imports and immutable archive creation."""
import gzip
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools/d1a' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

setup = load('community_setup', 'community-setup.py')
builder = load('community_builder', 'build-community-package.py')
settings = load('launcher_config', 'launcher/config.py')
sha = lambda data: hashlib.sha256(data).hexdigest()

class PackageChecks(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='d1a-package-audit-')
        self.root = Path(self.directory.name)
        setup.ROOT = self.root
        setup.CANDIDATE = self.root / 'candidate'
        setup.CANDIDATE.mkdir()
        self.source = self.root / 'original'
        self.source.mkdir()
        (self.source / 'default.xex').write_bytes(b'original-executable')
        (self.source / 'package.pkg').write_bytes(b'original-package')
        with gzip.open(self.root / 'update.gz', 'wb') as stream:
            stream.write(b'D1APATCH' + struct.pack('>QI', 0, 7) + b'updated')
        files = [
            {'path': 'default.xex', 'sourceSha256': sha(b'original-executable'), 'targetSha256': sha(b'original-executable'), 'targetBytes': 19},
            {'path': 'package.pkg', 'sourceSha256': sha(b'original-package'), 'targetSha256': sha(b'updatedl-package'), 'targetBytes': 16, 'patch': 'update.gz'},
        ]
        (self.root / 'game-import.json').write_text(json.dumps({'files': files}))
        entries = [{'path': name, 'bytes': (self.root / name).stat().st_size, 'sha256': setup.digest(self.root / name)} for name in ('game-import.json', 'update.gz')]
        (self.root / 'package-manifest.json').write_text(json.dumps({'files': entries}))
        (setup.CANDIDATE / 'xenia-canary-netplay.config.toml').write_text(
            '["D1 Alpha"]\nd1a_auto_confirm_single_profile_signin = false # comment\n'
            '[Profiles]\nlogged_profile_slot_0_xuid = ""\n')
    def tearDown(self):
        self.directory.cleanup()
    def test_cancel_then_resume_without_copying_verified_files(self):
        cancelled = threading.Event()
        def progress(message):
            if message.startswith('Imported 2/2'):
                cancelled.set()
        with self.assertRaises(setup.InstallCancelled):
            setup.import_game(self.source, progress, cancelled)
        self.assertFalse((setup.CANDIDATE / 'game').exists())
        self.assertTrue((setup.CANDIDATE / 'game.importing/default.xex').is_file())
        with patch.object(setup.shutil, 'copyfile', side_effect=AssertionError('Verified file copied again')):
            setup.import_game(self.source, lambda _: None)
        self.assertEqual((self.source / 'package.pkg').read_bytes(), b'original-package')
        self.assertEqual((setup.CANDIDATE / 'game/package.pkg').read_bytes(), b'updatedl-package')
        self.assertTrue((self.root / 'installation.json').is_file())
    def test_concurrent_installer_is_rejected(self):
        with setup.install_lock(), self.assertRaisesRegex(ValueError, 'Another setup'):
            setup.import_game(self.source, lambda _: None)
        self.assertFalse((setup.CANDIDATE / 'game').exists())
    def test_archive_rejects_changed_build_without_rehashing_manifest(self):
        original = (self.root / 'package-manifest.json').read_bytes()
        (self.root / 'update.gz').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Build changed'):
            builder.archive(self.root)
        self.assertEqual((self.root / 'package-manifest.json').read_bytes(), original)
        self.assertFalse(self.root.with_suffix('.zip').exists())
    def test_archive_rejects_paths_outside_package(self):
        (self.root / 'package-manifest.json').write_text(json.dumps({'files': [{'path': '../outside.txt'}]}))
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            builder.archive(self.root)

    def test_setup_rejects_damaged_package_file(self):
        (self.root / 'update.gz').write_bytes(b'damaged fixture')
        with self.assertRaisesRegex(ValueError, 'Package is missing or damaged: update.gz'):
            setup.verify_package(lambda _: None)

    def test_settings_preserve_profiles_and_reject_concurrent_changes(self):
        path = self.root / 'config.toml'
        original = '[Display]\nfullscreen = false # comment\n[Profiles]\nxuid = "earned-profile"\n'
        path.write_text(original)
        settings.save_config(path, original, original, {('Display', 'fullscreen'): True})
        self.assertEqual(path.read_text(), original.replace('false', 'true'))
        self.assertEqual(next(self.root.glob('*.settings.bak')).read_text(), original)
        with self.assertRaisesRegex(ValueError, 'changed while Settings'):
            settings.save_config(path, original, original, {('Display', 'fullscreen'): False})

    def test_preflight_error_is_the_message_not_the_script_line(self):
        stderr = 'Exception: preflight.ps1:7\n  7 |  throw\n{"error":"Direct3D 12 could not create a device."}\n'
        self.assertEqual(setup.preflight_error(stderr), 'Direct3D 12 could not create a device.')
        self.assertEqual(setup.preflight_error('boom\n'), 'The machine check failed: boom')

    def test_builder_rejects_personal_paths(self):
        (self.root / 'notes.json').write_text(json.dumps({'source': str(Path.home() / 'secret')}))
        with self.assertRaisesRegex(ValueError, 'Personal paths in package files: notes.json'):
            builder.assert_no_personal_paths(self.root)

    def test_install_location_rejects_protected_synced_and_long_folders(self):
        environment = {'ProgramFiles': 'C:\\Program Files', 'OneDrive': 'C:\\Users\\player\\OneDrive', 'SystemRoot': 'C:\\Windows'}
        with patch.dict(setup.os.environ, environment):
            self.assertIn('protects', setup.install_location_problem(Path('C:/Program Files/D1Alpha'), 100))
            self.assertIn('OneDrive', setup.install_location_problem(Path('C:/Users/player/OneDrive/Games/D1Alpha'), 100))
            self.assertIsNone(setup.install_location_problem(Path('C:/Users/player/OneDriveBackup/D1Alpha'), 100))
            self.assertIsNone(setup.install_location_problem(Path('C:/Games/D1Alpha'), 194))
            long_root = Path('C:/Users/player/Downloads/' + 'x' * 40)
            self.assertIn('too long', setup.install_location_problem(long_root, 194))

    def test_setup_clears_downloaded_mark_before_checking(self):
        marks = [self.root / f'{name}:Zone.Identifier' for name in ('update.gz', 'package-manifest.json')]
        for marked in marks:
            marked.write_text('[ZoneTransfer]\nZoneId=3\n')
        setup.verify_package(lambda _: None)
        for marked in marks:
            with self.assertRaises(FileNotFoundError):
                marked.read_text()
        self.assertTrue((self.root / 'update.gz').is_file())

    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 is not on PATH')
    def test_runtime_finds_game_ports_in_reserved_ranges(self):
        netsh = ['Protocol tcp Port Exclusion Ranges', '', 'Start Port    End Port', '----------    --------',
                 '      1000        1015', '     32001       32001     *', '     50000       50059', '',
                 '* - Administered port exclusions.']
        # Load only the parser function; running the runtime script itself would start a check.
        script = self.root / 'reserved.ps1'
        script.write_text('param($Runtime, $Netsh)\n'
                          '$ast = [Management.Automation.Language.Parser]::ParseFile($Runtime, [ref]$null, [ref]$null)\n'
                          "$found = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Find-ReservedPorts' }, $true)\n"
                          '. ([scriptblock]::Create($found.Extent.Text))\n'
                          '$ports = @(36000,1020,1011,32001)\n'
                          '(Find-ReservedPorts ($Netsh | ConvertFrom-Json)) -join ","\n')
        result = subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(ROOT / 'tools/d1a/community-runtime.ps1'), json.dumps(netsh)],
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), '1011,32001')

    def test_settings_saved_before_install_do_not_fail_the_package_check(self):
        config = 'candidate/xenia-canary-netplay.config.toml'
        manifest = json.loads((self.root / 'package-manifest.json').read_text())
        manifest['files'].append({'path': config, 'bytes': 1, 'sha256': 'packaged'})
        manifest['mutableAfterInstall'] = [config]
        (self.root / 'package-manifest.json').write_text(json.dumps(manifest))
        setup.verify_package(lambda _: None)
        (self.root / config).write_text('[broken')
        with self.assertRaisesRegex(ValueError, 'missing or damaged: ' + config):
            setup.verify_package(lambda _: None)

    def test_setup_creates_one_signed_in_profile_xenia_can_read(self):
        setup.create_default_profile(lambda _: None)
        setup.create_default_profile(lambda _: None)
        accounts = list((setup.CANDIDATE / 'content').glob('E0*/FFFE07D1/00010000/E0*/Account'))
        self.assertEqual(len(accounts), 1)
        xuid = accounts[0].parent.name
        self.assertRegex(xuid, r'^E0[0-9A-F]{14}$')
        # Decrypt the way Xenia's ProfileManager::DecryptAccountFile does.
        data = accounts[0].read_bytes()
        self.assertEqual(len(data), 0x194)
        key = hmac.new(setup.ACCOUNT_KEY, data[:16], hashlib.sha1).digest()[:16]
        plain = setup.rc4(key, data[16:])
        self.assertEqual(hmac.new(setup.ACCOUNT_KEY, plain, hashlib.sha1).digest()[:16], data[:16])
        self.assertEqual(plain[16:48].decode('utf-16-be').rstrip('\0'), 'Guardian')
        self.assertEqual(struct.unpack('>I', plain[8:12])[0], setup.LIVE_ENABLED)
        config = (setup.CANDIDATE / 'xenia-canary-netplay.config.toml').read_text()
        self.assertIn(f'logged_profile_slot_0_xuid = "{xuid}"', config)
        self.assertIn('d1a_auto_confirm_single_profile_signin = true # comment', config)

    def test_base_ranges_reject_escape_and_truncation(self):
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            setup.copy_base_file(self.source, [['../private.txt', 0, 1]], self.root / 'target', None)
        with self.assertRaisesRegex(ValueError, 'Invalid base import range'):
            setup.copy_base_file(self.source, [['package.pkg', 0, 100]], self.root / 'target', None)
        setup.copy_base_file(self.source, [['package.pkg', 0, 8], ['package.pkg', 9, 7]], self.root / 'target', None)
        self.assertEqual((self.root / 'target').read_bytes(), b'originalpackage')

if __name__ == '__main__':
    unittest.main()
