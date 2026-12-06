"""Offline portable setup. Import only hash-identified game files; never import saves."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import gzip
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tomllib
import uuid

ROOT = Path(__file__).resolve().parents[2]
CANDIDATE = ROOT / 'runtime/candidate-community-r576-20260921'
RUNTIME_RESERVE = 20 * 1024**3
HASH_WORKERS = min(8, os.cpu_count() or 4)


class InstallCancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise InstallCancelled('Installation cancelled. Run Setup again to resume verified files.')


def ignore(*_):
    pass


@contextmanager
def install_lock():
    # Windows releases this lock even if the installer process crashes.
    import msvcrt
    with (ROOT / 'installation.lock').open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise ValueError('Another setup is running in this folder.') from error
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def safe_child(root, relative):
    value = (root / relative).resolve()
    if not value.is_relative_to(root.resolve()) or value == root.resolve():
        raise ValueError(f'Unsafe package path: {relative}')
    return value


def first_mismatch(rows, check, cancel=None, progress=ignore):
    """Run check(row) -> bool across a thread pool; return the first failing row in manifest order."""
    rows = list(rows)
    done = 0
    pool = ThreadPoolExecutor(HASH_WORKERS)
    def run(row):
        check_cancel(cancel)
        return check(row)
    try:
        # hashlib releases the GIL while hashing, so reads and hashes overlap.
        for row, ok in zip(rows, pool.map(run, rows)):
            done += 1
            if done % 64 == 0 or done == len(rows):
                progress(done, len(rows))
            if not ok:
                return row
        return None
    finally:
        # Stop at the first bad file instead of hashing the rest of the queue.
        pool.shutdown(cancel_futures=True)


def install_location_problem(root, longest_path):
    """Why this folder cannot hold the package, or None. Checked before anything reads package files."""
    text = str(root)
    folded = text.casefold()
    protected = [os.environ.get(name) for name in ('ProgramFiles', 'ProgramFiles(x86)', 'SystemRoot')]
    if any(folder and (folded + '\\').startswith(folder.casefold().rstrip('\\') + '\\') for folder in protected):
        return f'This package is in {text}, which Windows protects from changes. Extract it to a folder you own, such as C:\\Games\\D1Alpha.'
    synced = [os.environ.get(name) for name in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial')]
    if any(folder and (folded + '\\').startswith(folder.casefold().rstrip('\\') + '\\') for folder in synced):
        return f'This package is in a OneDrive folder ({text}). OneDrive syncing breaks the game files. Extract it to a local folder such as C:\\Games\\D1Alpha.'
    # Windows tools, Python and the emulator stop working past 259 characters without long-path support.
    if len(text) + 1 + longest_path > 259:
        return (f'The folder path is too long ({len(text)} characters), so Windows cannot reach every file. '
                f'Extract the ZIP into a shorter folder (at most {258 - longest_path} characters), such as C:\\Games\\D1Alpha.')
    return None


def prepare_location(manifest):
    """Refuse folders the package cannot run from, then clear the "downloaded from the internet" mark that
    Explorer copies onto extracted files (same as Unblock-File; file content is unchanged)."""
    game = json.loads((ROOT / 'game-import.json').read_text())
    game_root = len((CANDIDATE / 'game').relative_to(ROOT).as_posix()) + 1
    longest = max([len(row['path']) for row in manifest['files']] + [game_root + len(row['path']) for row in game['files']])
    problem = install_location_problem(ROOT, longest)
    if problem:
        raise ValueError(problem)
    for relative in ['package-manifest.json', *(row['path'] for row in manifest['files'])]:
        try:
            os.remove(str(ROOT / relative) + ':Zone.Identifier')
        except OSError:
            pass


def verify_package(report=print, cancel=None, progress=ignore):
    manifest = json.loads((ROOT / 'package-manifest.json').read_text())
    prepare_location(manifest)
    report('Checking package files...')
    # The emulator config changes whenever the player saves Settings, even before installing,
    # so it is checked for readability rather than against its packaged hash.
    mutable = set(manifest.get('mutableAfterInstall', []))
    for relative in mutable:
        try:
            tomllib.loads(re.sub(r'(?m)^\[D1 Alpha\](?=\r?$)', '["D1 Alpha"]',
                                 safe_child(ROOT, relative).read_text(encoding='utf-8-sig')))
        except (OSError, ValueError) as error:
            raise ValueError(f'Package is missing or damaged: {relative}. Extract a fresh copy of the ZIP.') from error
    rows = [row for row in manifest['files'] if row['path'] not in mutable]

    def intact(row):
        path = safe_child(ROOT, row['path'])
        return path.is_file() and path.stat().st_size == row['bytes'] and digest(path) == row['sha256']
    bad = first_mismatch(rows, intact, cancel, progress)
    if bad:
        raise ValueError(f'Package is missing or damaged: {bad["path"]}. Extract a fresh copy of the ZIP.')
    report(f'Package integrity verified ({len(rows)} files).')


def verify_installed_game(report=print, cancel=None, progress=ignore):
    manifest = json.loads((ROOT / 'game-import.json').read_text())
    destination = CANDIDATE / 'game'
    report('Checking installed game files...')

    def intact(row):
        path = safe_child(destination, row['path'])
        return path.is_file() and path.stat().st_size == row['targetBytes'] and digest(path) == row['targetSha256']
    if first_mismatch(manifest['files'], intact, cancel, progress):
        raise ValueError('The installed game differs from this package. Use a new extracted package folder; existing files were preserved.')
    if not (ROOT / 'installation.json').is_file():
        write_installation_receipt(len(manifest['files']))
    report(f'Game files verified ({len(manifest["files"])} files). Profiles are unchanged.')


def import_game(source, report=print, cancel=None, progress=ignore):
    with install_lock():
        _import_game(source, report, cancel, progress)


def check_machine(report=print):
    report('Checking this PC and the bundled tools...')
    if (ROOT / 'package-manifest.json').is_file():  # absent when run from the development workspace
        prepare_location(json.loads((ROOT / 'package-manifest.json').read_text()))
    # Bypass: a browser download marks the extracted scripts as from the internet, and the bundled
    # PowerShell's RemoteSigned policy would then refuse to run them.
    result = subprocess.run([str(ROOT / 'runtimes/powershell/pwsh.exe'), '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                             str(ROOT / 'tools/d1a/community-preflight.ps1')], capture_output=True,
                            text=True, encoding='utf-8', errors='replace', timeout=90,
                            env={key: value for key, value in os.environ.items()
                                 if key.upper() not in ('NODE_OPTIONS', 'NODE_PATH', 'NODE_ENV')},
                            stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError(preflight_error(result.stderr))
    checks = json.loads(result.stdout)['checks']
    for line in checks:
        report(line)
    return checks


def preflight_error(stderr):
    """The preflight reports a failure as one JSON line on stderr: {"error": ...}."""
    for line in reversed(stderr.splitlines()):
        if line.startswith('{'):
            try:
                return json.loads(line)['error']
            except (ValueError, KeyError):
                pass
    lines = stderr.strip().splitlines()
    return 'The machine check failed: ' + (lines[-1] if lines else 'no details')


def base_source(source, report, cancel):
    """Accept the original archive or its untouched extracted folder."""
    manifest_path = ROOT / 'base-import.json'
    if not manifest_path.is_file():
        return source, None
    manifest = json.loads(manifest_path.read_text())
    if source.is_file():
        check_cancel(cancel)
        game = json.loads((ROOT / 'game-import.json').read_text())
        required = sum(row['bytes'] for row in manifest['sources']) + sum(row['targetBytes'] for row in game['files']) + RUNTIME_RESERVE
        free = shutil.disk_usage(ROOT).free
        if free < required:
            raise ValueError(f'Free at least {required / 1024**3:.1f} GB on this drive for extraction, installation and runtime caches '
                             f'({free / 1024**3:.1f} GB is free now).')
        stage = ROOT / 'base.importing'
        stage.mkdir(exist_ok=True)
        report('Unpacking the original download with bundled 7-Zip...')
        result = subprocess.run([str(ROOT / 'runtimes/7zip/7z.exe'), 'x', str(source),
                                 '-o' + str(stage), '-y', '-bsp0', '-bso0', '--',
                                 *[row['path'] for row in manifest['sources']]],
                                capture_output=True, text=True, errors='replace', stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError('Could not unpack this download: ' + result.stderr[-600:])
        source = stage
    if (source / 'default.xex').is_file():
        return source, None
    roots = [source, *[p for p in source.iterdir() if p.is_dir()]]
    matches = [p for p in roots if all(safe_child(p, r['path']).is_file() for r in manifest['sources'])]
    if len(matches) != 1:
        raise ValueError('Choose the original Dec 3, 2013 prototype archive, or its full extracted folder containing tiger_release_internal_unlock.xex. No manual edits are needed.')
    source = matches[0]
    report('Checking the untouched base download...')

    def intact(row):
        path = safe_child(source, row['path'])
        return path.stat().st_size == row['bytes'] and digest(path) == row['sha256']
    bad = first_mismatch(manifest['sources'], intact, cancel)
    if bad:
        raise ValueError(f'The base download is incomplete or changed: {bad["path"]}')
    return source, manifest


def copy_base_file(source, chunks, target, cancel):
    with target.open('wb') as output:
        for relative, offset, size in chunks:
            check_cancel(cancel)
            path = safe_child(source, relative)
            if offset < 0 or size < 0 or offset + size > path.stat().st_size:
                raise ValueError('Invalid base import range')
            with path.open('rb') as stream:
                stream.seek(offset)
                while size:
                    data = stream.read(min(size, 1024 * 1024))
                    if not data:
                        raise ValueError('Truncated base download')
                    output.write(data)
                    size -= len(data)


def apply_patch(patch, target, target_bytes):
    with gzip.open(patch, 'rb') as changes, target.open('r+b') as output:
        if changes.read(8) != b'D1APATCH':
            raise ValueError('Invalid game patch header')
        while header := changes.read(12):
            if len(header) != 12:
                raise ValueError('Truncated game patch header')
            offset, size = struct.unpack('>QI', header)
            if not 0 < size <= 4096 or offset + size > target_bytes:
                raise ValueError('Invalid game patch range')
            payload = changes.read(size)
            if len(payload) != size:
                raise ValueError('Invalid game patch range')
            output.seek(offset)
            output.write(payload)
        output.truncate(target_bytes)


def write_installation_receipt(count):
    temporary = ROOT / ('installation.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps({'schema': 1, 'gameFiles': count, 'gameplayVerified': False}, indent=2), encoding='utf-8')
    os.replace(temporary, ROOT / 'installation.json')


def _import_game(source, report, cancel, progress):
    verify_package(report, cancel)
    manifest = json.loads((ROOT / 'game-import.json').read_text())
    destination = CANDIDATE / 'game'
    if destination.exists():
        verify_installed_game(report, cancel, progress)
        create_default_profile(report)
        report('This game is already installed and verified.')
        return
    if source is None:
        raise ValueError('The game is not installed. Run Setup and choose the original base download.')
    source = Path(source).resolve()
    if source == destination.resolve() or not source.exists():
        raise ValueError('Choose the original download or its extracted folder.')
    source, base = base_source(source, report, cancel)
    stage = safe_child(CANDIDATE, 'game.importing')
    # Keep and reuse only files whose final bytes have already been verified.
    def verified_stage(row):
        existing = safe_child(stage, row['path'])
        return existing.is_file() and existing.stat().st_size == row['targetBytes'] and digest(existing) == row['targetSha256']
    reusable = set()
    if stage.is_dir():
        with ThreadPoolExecutor(HASH_WORKERS) as pool:
            reusable = {row['path'] for row, ok in zip(manifest['files'], pool.map(verified_stage, manifest['files'])) if ok}
    required = sum(row['targetBytes'] for row in manifest['files'] if row['path'] not in reusable)
    if shutil.disk_usage(CANDIDATE).free < required + RUNTIME_RESERVE:
        raise ValueError(f'The installation drive needs space for the game plus {RUNTIME_RESERVE // 1024**3} GB free for runtime caches.')
    validated = []
    for row in manifest['files']:
        check_cancel(cancel)
        if base:
            validated.append((row, None, row['sourceSha256']))
            continue
        path = safe_child(source, row['path'])
        if not path.is_file():
            raise ValueError(f'Missing game file: {row["path"]}. Select the extracted 36735 prealpha folder.')
        checksum = digest(path)
        if checksum not in (row['sourceSha256'], row['targetSha256']):
            raise ValueError(f'Unsupported game file: {row["path"]}. Choose the original Dec 3, 2013 prototype download instead. Setup applies the changes for you.')
        validated.append((row, path, checksum))
    report(f'Validated {len(validated)} game files. Copying into this installation...')
    stage.mkdir(exist_ok=True)
    try:
        for index, (row, source_path, checksum) in enumerate(validated, 1):
            check_cancel(cancel)
            if row['path'] not in reusable:
                target = safe_child(stage, row['path'])
                target.parent.mkdir(parents=True, exist_ok=True)
                if base:
                    copy_base_file(source, base['files'][row['path']], target, cancel)
                    if digest(target) != row['sourceSha256']:
                        raise ValueError(f'Base import verification failed: {row["path"]}')
                else:
                    shutil.copyfile(source_path, target)
                if checksum != row['targetSha256']:
                    apply_patch(safe_child(ROOT, row['patch']), target, row['targetBytes'])
                if digest(target) != row['targetSha256']:
                    raise ValueError(f'Import verification failed: {row["path"]}')
            progress(index, len(validated))
            if index % 15 == 0 or index == len(validated):
                report(f'Imported {index}/{len(validated)} files')
        check_cancel(cancel)
        os.rename(stage, destination)
    except Exception:
        report(f'Incomplete import retained for inspection: {stage}')
        raise
    write_installation_receipt(len(validated))
    if base:
        # Setup's own unpacked copy of the download (~1.9 GB); the user's original is untouched.
        shutil.rmtree(ROOT / 'base.importing', ignore_errors=True)
    create_default_profile(report)
    report('Game import complete. Your source files and all existing profiles were preserved.')


# Xenia's retail key for profile Account files (public; util::GetXeKey(0x19) in the Xenia source).
ACCOUNT_KEY = bytes.fromhex('E1BC159C73B1EAE9AB3170F3AD47EBF3')
LIVE_ENABLED = 0x20000000
# The values Xenia's "Create profile" dialog writes for a live-enabled profile on this build:
# English, Gold tier, United States, and the production network id 'PROD'.
CACHED_USER_FLAGS = 0x02606700
NETWORK_PROD = 0x50524F44
ACCOUNT_SIZE = 0x17C


def rc4(key, data):
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) & 255
        state[i], state[j] = state[j], state[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) & 255
        j = (j + state[i]) & 255
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) & 255])
    return bytes(out)


def encrypt_account(gamertag, xuid_online):
    """Same layout and encryption as Xenia's ProfileManager::EncryptAccountFile."""
    account = struct.pack('>II32sQII', LIVE_ENABLED, 0, gamertag.encode('utf-16-be')[:30],
                          xuid_online, CACHED_USER_FLAGS, NETWORK_PROD).ljust(ACCOUNT_SIZE, b'\0')
    plain = b'\xFD' * 8 + account
    checksum = hmac.new(ACCOUNT_KEY, plain, hashlib.sha1).digest()[:16]
    return checksum + rc4(hmac.new(ACCOUNT_KEY, checksum, hashlib.sha1).digest()[:16], plain)


def create_default_profile(report=print, gamertag='Guardian'):
    """Create a local Xenia profile and sign it in on boot, so a new install never stops at Xenia's
    profile prompt. Leaves installs that already have a profile alone."""
    content = CANDIDATE / 'content'
    if content.is_dir() and any((folder / 'FFFE07D1/00010000' / folder.name / 'Account').is_file()
                                for folder in content.iterdir() if folder.name.startswith('E0')):
        return
    xuid = 'E000' + secrets.token_hex(6).upper()
    spec = importlib.util.spec_from_file_location('launcher_config', Path(__file__).with_name('launcher') / 'config.py')
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    path = CANDIDATE / 'xenia-canary-netplay.config.toml'
    original, text, _ = config.read_config(path)
    # Config first: if writing the Account fails, the next run finds no profile and starts over.
    config.save_config(path, original, text, {('Profiles', 'logged_profile_slot_0_xuid'): xuid,
                                              (config.SIGNIN_SECTION, 'd1a_auto_confirm_single_profile_signin'): True})
    home = content / xuid / 'FFFE07D1/00010000' / xuid
    home.mkdir(parents=True)
    temporary = home / 'Account.tmp'
    temporary.write_bytes(encrypt_account(gamertag, (0x9 << 48) + secrets.randbelow(1 << 31)))
    os.replace(temporary, home / 'Account')
    report(f'Created the local profile "{gamertag}" and set it to sign in automatically.')


def open_setup_window():
    launcher = ROOT / 'tools/d1a/community-launcher.pyw'
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    subprocess.Popen([str(pythonw if pythonw.is_file() else sys.executable), '-I', str(launcher), '--setup'], cwd=ROOT)


if __name__ == '__main__':
    if sys.stdout is not None:
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser()
    parser.add_argument('--game', type=Path)
    parser.add_argument('--verify-only', action='store_true')
    parser.add_argument('--check-installed', action='store_true')
    args = parser.parse_args()
    if args.verify_only:
        verify_package()
    elif args.check_installed:
        check_machine()
        import_game(None)
    elif args.game:
        check_machine()
        import_game(args.game)
    else:
        open_setup_window()
