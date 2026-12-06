"""Session state machine and run control. No Tk here: workers report back through `post`."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

from . import model

START_TIMEOUT = 180
STOP_TIMEOUT = 120
CHECK_TIMEOUT = 120
CANCEL_GRACE = 20
DEAD_GAME_GRACE = 10
DEADLINE_GRACE = 20


class State(Enum):
    UNINSTALLED = 'not installed'
    INSTALLING = 'installing'
    CHECKING = 'checking'
    READY = 'ready'
    FAILED = 'failed'
    STARTING = 'starting'
    RUNNING = 'running'
    STOPPING = 'stopping'


S = State
TRANSITIONS = {
    S.UNINSTALLED: {S.INSTALLING, S.CHECKING},
    S.INSTALLING: {S.READY, S.UNINSTALLED, S.FAILED},
    S.CHECKING: {S.READY, S.FAILED, S.RUNNING, S.UNINSTALLED},
    S.READY: {S.STARTING, S.CHECKING, S.RUNNING},
    S.FAILED: {S.STARTING, S.CHECKING, S.RUNNING, S.INSTALLING},
    S.STARTING: {S.RUNNING, S.FAILED, S.READY},
    S.RUNNING: {S.STOPPING, S.READY},
    S.STOPPING: {S.READY, S.RUNNING},
}


@dataclass
class Notice:
    level: str  # info, ok, warn, error
    text: str
    detail: str = ''
    actions: tuple = ()


@dataclass
class Run:
    root: Path
    receipt: dict
    started: datetime | None = None
    deadline: datetime | None = None

    @classmethod
    def load(cls, root):
        receipt = json.loads((root / 'launch.json').read_text(encoding='utf-8-sig'))
        started = parse_utc(receipt.get('startUtc'))
        minutes = receipt.get('boundedMinutes')
        deadline = started + timedelta(minutes=minutes) if started and type(minutes) is int and minutes > 0 else None
        return cls(root, receipt, started, deadline)

    def identities(self, role=None):
        return [row for row in self.receipt.get('processIdentities') or []
                if isinstance(row, dict) and (role is None or row.get('role') == role)]

    def stop_reason(self):
        try:
            return json.loads((self.root / 'stop.json').read_text(encoding='utf-8-sig')).get('reason', '')
        except (OSError, ValueError):
            return None


@dataclass
class StartRequest:
    save: str
    character: str = model.ORIGINAL_CHARACTER
    loadout: dict = field(default_factory=dict)
    minutes: int = 0  # 0 = no time limit
    allowance: bool = False


FAILURES = {
    'ports-busy': ('Another program is using the game\'s local ports.', 'Close it (or restart the PC), then press Play again.', ('retry', 'logs')),
    'ports-reserved': ('Windows has reserved the game\'s local ports.', '', ('retry',)),
    'xenia-running': ('Another Xenia window is already open.', 'Close it, then press Play again.', ('retry',)),
    'disk-space': ('Not enough free space on this drive.', 'The emulator needs 20 GB free for its caches.', ('retry',)),
    'missing-file': ('Installation files are missing.', 'Run Check setup, or extract a fresh copy of the package.', ('check',)),
    'provenance': ('Installation files were changed.', 'Run Check setup, or extract a fresh copy of the package.', ('check',)),
    'loadout': ('That loadout could not be applied.', 'Your save is unchanged. Pick different weapons or keep the saved ones.', ('retry',)),
    'startup-exit': ('A local server stopped while starting.', 'Open the logs for details, then try again.', ('logs', 'retry')),
    'startup-timeout': ('A local server did not start in time.', 'Try again. If it keeps happening, open the logs.', ('retry', 'logs')),
    'guard': ('The session guard did not start.', 'Nothing was left running. Try again.', ('retry', 'logs')),
    'timeout': ('Starting took too long and was cancelled.', 'Everything started for this attempt was stopped. Try again.', ('retry', 'logs')),
    'stop-failed': ('Some game processes could not be stopped.', 'Press Stop again. Nothing else was touched.', ('stop', 'logs')),
}


def parse_utc(value):
    """Parse PowerShell's round-trip UTC strings (7 fractional digits) to an aware datetime."""
    if not isinstance(value, str) or not value.endswith('Z'):
        return None
    main, _, fraction = value[:-1].partition('.')
    try:
        stamp = datetime.strptime(main, '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    ticks = int((fraction + '0000000')[:7]) if fraction.isdigit() else 0
    return stamp + timedelta(microseconds=ticks / 10)


# --- exact process identity (PID + creation time + executable path) -------------------------

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
EPOCH_1601 = datetime(1601, 1, 1, tzinfo=timezone.utc)


def process_alive(identity):
    """True only if the PID is running and still has the recorded creation time and executable."""
    try:
        pid = int(identity['ProcessId'])
        created = parse_utc(identity['CreationUtc'])
        path = str(identity['ExecutablePath'])
    except (KeyError, TypeError, ValueError):
        return False
    if not created:
        return False
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != STILL_ACTIVE:
            return False
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return False
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        actual = EPOCH_1601 + timedelta(microseconds=ticks // 10)
        if abs((actual - created).total_seconds()) > 0.01:
            return False
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return False
        return buffer.value.casefold() == path.casefold()
    finally:
        kernel32.CloseHandle(handle)


def find_live_run():
    """Newest receipt without stop.json that still owns a live process. Dead receipts are ignored."""
    runs = model.CANDIDATE / 'runs'
    try:
        folders = sorted((p for p in runs.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for folder in folders:
        if (folder / 'stop.json').exists() or not (folder / 'launch.json').is_file():
            continue
        try:
            run = Run.load(folder)
        except (OSError, ValueError):
            continue
        if run.receipt.get('schema') != 1 or run.receipt.get('owner') != 'd1a-community':
            continue
        if any(process_alive(identity) for identity in run.identities()):
            return run
    return None


# --- runtime invocation ----------------------------------------------------------------------

@dataclass
class RuntimeResult:
    code: int
    output: str
    error_code: str = ''
    error: str = ''


def run_runtime(arguments, log, timeout=None, on_timeout=None):
    """Run community-runtime.ps1. Output goes to temp files: the game inherits handles, pipes would hang."""
    shell = model.powershell()
    if not shell:
        return RuntimeResult(1, '', 'missing-file', 'Bundled PowerShell is missing. Extract a fresh copy of the package.')
    # Bypass: a browser download marks the extracted scripts as from the internet, and the bundled
    # PowerShell's RemoteSigned policy would then refuse to run them.
    command = [shell, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(model.TOOLS / 'community-runtime.ps1'), *arguments]
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(command, cwd=model.ROOT, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   env=model.clean_environment(), creationflags=model.NO_WINDOW)
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            if on_timeout:
                code = on_timeout(process)
            else:
                process.kill()  # our own PowerShell child; anything it started is stopped by receipt
                code = process.wait()
        output.seek(0)
        text = output.read().decode('utf-8', errors='replace')
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(text, encoding='utf-8')
    except OSError:
        pass  # a log we cannot write must not hide the result
    result = RuntimeResult(code, text)
    if code:
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith('{') and '"code"' in line:
                try:
                    data = json.loads(line)
                    result.error_code, result.error = data.get('code', ''), data.get('error', '')
                    break
                except ValueError:
                    pass
        if not result.error:
            lines = [line for line in text.splitlines() if line.strip()]
            result.error = lines[-1].strip() if lines else f'Exited with code {code}'
    return result


def run_name(action):
    return f'r576-{action}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}'


def failure_notice(result, fallback='The game could not start.'):
    text, hint, actions = FAILURES.get(result.error_code, (fallback, 'Open the logs for details, or run Check setup.', ('logs', 'check')))
    detail = result.error if result.error and result.error_code in ('ports-busy', 'ports-reserved', 'xenia-running', 'disk-space', 'loadout', 'missing-file') else ''
    return Notice('error', text, ' '.join(part for part in (detail, hint) if part), actions)


class Session:
    """One authoritative state; every change goes through `_enter` on the UI thread."""

    def __init__(self, post):
        self.post = post  # schedule a callable on the UI thread
        self.state = S.CHECKING
        self.run: Run | None = None
        self.notice: Notice | None = None
        self.listeners = []
        self.last_log: Path | None = None
        self._pending_root: Path | None = None
        self._cancel_requested = False
        self._game_dead_since = None
        self._next_liveness = 0.0
        self._auto_stop = False
        self._auto_stop_failed = False  # stops retrying until the user presses Stop
        self._install_cancel = threading.Event()

    # -- plumbing
    def subscribe(self, callback):
        self.listeners.append(callback)

    def _enter(self, state, notice=None, keep_notice=False):
        if state is not self.state and state not in TRANSITIONS[self.state]:
            raise RuntimeError(f'Invalid session transition {self.state.name} -> {state.name}')
        self.state = state
        if not keep_notice:
            self.notice = notice
        for callback in self.listeners:
            callback()

    def _work(self, job, done):
        def body():
            try:
                value, error = job(), None
            except Exception as exc:  # reported on the UI thread
                value, error = None, exc
            self.post(lambda: done(value, error))
        threading.Thread(target=body, daemon=True).start()

    @property
    def can_play(self):
        return self.state in (S.READY, S.FAILED) and model.is_installed()

    @property
    def can_stop(self):
        return self.state is S.RUNNING or (self.state is S.STARTING and not self._cancel_requested)

    # -- startup / reconnect
    def startup(self):
        if not model.is_installed():
            self._enter(S.UNINSTALLED)
            return
        self._work(find_live_run, self._reconnected)

    def rescan(self):
        """Pick up a session started elsewhere (for example from the command line)."""
        if self.state in (S.READY, S.FAILED) and model.is_installed():
            self._work(find_live_run, lambda run, error: self._reconnected(run, error) if run and self.state in (S.READY, S.FAILED) else None)
        elif self.state is S.UNINSTALLED and model.is_installed():
            self._enter(S.CHECKING)
            self._work(find_live_run, self._reconnected)

    def _reconnected(self, run, error):
        if run:
            self.run = run
            self._game_dead_since = None
            self._enter(S.RUNNING, Notice('info', 'Reconnected to the running session.', 'Stop it here, or close the game to end it.'))
        elif self.state is S.CHECKING:
            self._enter(S.READY if model.is_installed() else S.UNINSTALLED)

    # -- play
    def play(self, request: StartRequest):
        if not self.can_play:
            return False
        name = run_name('start')
        root = model.CANDIDATE / 'runs' / name
        self._pending_root = root
        self._cancel_requested = False
        log = self.last_log = model.LOGS / f'{name}.log'
        arguments = ['-Action', 'Start', '-CandidateRoot', str(model.CANDIDATE), '-RunName', name,
                     '-Character', request.save, '-BoundedMinutes', str(request.minutes),
                     '-Loadout', json.dumps({str(slot): soid for slot, soid in request.loadout.items()}),
                     '-LoadoutCharacter', request.character]
        if request.allowance:
            arguments.append('-SandboxAllowance')
        self._enter(S.STARTING, Notice('info', 'Starting the local servers and the game…'))

        timed_out = threading.Event()

        def on_timeout(process):
            timed_out.set()
            self._request_cancel(root)
            try:
                return process.wait(CANCEL_GRACE)
            except subprocess.TimeoutExpired:
                process.kill()  # our own PowerShell child; owned game/servers are stopped below by receipt
                return process.wait()

        def job():
            result = run_runtime(arguments, log, START_TIMEOUT, on_timeout)
            rolled_back = True
            if result.code and (root / 'launch.json').is_file() and not (root / 'stop.json').is_file():
                # Rollback did not finish (timeout or killed runtime): stop exactly what the receipt owns.
                rollback = run_runtime(['-Action', 'Stop', '-RunRoot', str(root)], model.LOGS / f'{root.name}-rollback.log', STOP_TIMEOUT)
                rolled_back = rollback.code == 0
            return result, timed_out.is_set(), rolled_back
        self._work(job, self._started)
        return True

    def _request_cancel(self, root):
        # If the runtime has not created the run folder yet, creating it makes that Start refuse to begin.
        try:
            root.mkdir(parents=True, exist_ok=True)
            (root / 'cancel.json').write_text(json.dumps({'utc': datetime.now(timezone.utc).isoformat()}), encoding='utf-8')
        except OSError:
            pass

    def _started(self, value, error):
        root, self._pending_root = self._pending_root, None
        if error:
            self._enter(S.FAILED, Notice('error', 'The game could not start.', str(error), ('logs', 'check')))
            return
        result, timed_out, rolled_back = value
        if result.code == 0 or not rolled_back:
            try:
                self.run = Run.load(root)
            except (OSError, ValueError) as exc:
                self._enter(S.FAILED, Notice('error', 'The session started but its receipt could not be read.', str(exc), ('logs',)))
                return
            self._game_dead_since = None
            self._auto_stop_failed = False
            if not rolled_back:
                self._enter(S.RUNNING, Notice('error', *FAILURES['stop-failed']))
            elif self._cancel_requested:
                # Cancel arrived after the runtime had already finished starting everything.
                self._enter(S.RUNNING)
                self.stop()
            else:
                self._enter(S.RUNNING, Notice('ok', 'The game is running.', 'Pick a destination in the game\'s Director.'))
        elif self._cancel_requested:
            self._enter(S.READY, Notice('info', 'Start cancelled.', 'Everything started for this attempt was stopped.'))
        elif timed_out:
            self._enter(S.FAILED, failure_notice(RuntimeResult(1, '', 'timeout')))
        else:
            self._enter(S.FAILED, failure_notice(result))

    # -- stop
    def stop(self):
        if self.state is S.STARTING and self._pending_root and not self._cancel_requested:
            self._cancel_requested = True
            self._request_cancel(self._pending_root)
            self._enter(S.STARTING, Notice('info', 'Cancelling…', 'Stopping what has started so far.'))
            return True
        if self.state is not S.RUNNING or not self.run:
            return False
        if not self._auto_stop:
            self._auto_stop_failed = False
        root = self.run.root
        log = self.last_log = model.LOGS / f'{run_name("stop")}.log'
        self._enter(S.STOPPING, Notice('info', 'Stopping the game and local servers…'))
        self._work(lambda: run_runtime(['-Action', 'Stop', '-RunRoot', str(root)], log, STOP_TIMEOUT), self._stopped)
        return True

    def _stopped(self, result, error):
        automatic, self._auto_stop = self._auto_stop, False
        if error or result.code:
            self._auto_stop_failed = automatic
            title, hint, actions = FAILURES['stop-failed']
            self._enter(S.RUNNING, Notice('error', title, str(error) if error else hint, actions))
            return
        self.run = None
        text = 'Session ended; the game had closed.' if automatic else 'Session stopped.'
        self._enter(S.READY, Notice('ok', text, 'Saved equipment is kept.'))

    # -- periodic check while running (UI thread, cheap)
    def tick(self):
        if self.state is not S.RUNNING or not self.run:
            return
        reason = self.run.stop_reason()
        if reason is not None:
            self.run = None
            messages = {'game exited': 'The game was closed, so the session ended.',
                        'session deadline': 'The session time limit was reached.',
                        'requested stop': 'Session stopped.'}
            self._enter(S.READY, Notice('ok', messages.get(reason, 'Session ended.'), 'Saved equipment is kept.'))
            return
        now = time.monotonic()
        if now < self._next_liveness:
            return
        self._next_liveness = now + 2
        games = self.run.identities('game')
        alive = any(process_alive(identity) for identity in games) if games else any(process_alive(i) for i in self.run.identities())
        overdue = self.run.deadline and datetime.now(timezone.utc) > self.run.deadline + timedelta(seconds=DEADLINE_GRACE)
        if alive and not overdue:
            self._game_dead_since = None
            return
        self._game_dead_since = self._game_dead_since or now
        # The guard normally writes stop.json within a second or two; step in only if it has not.
        if not self._auto_stop_failed and (overdue or now - self._game_dead_since >= DEAD_GAME_GRACE):
            self._auto_stop = True
            self.stop()

    def remaining(self):
        if self.state is not S.RUNNING or not self.run or not self.run.deadline:
            return None
        return max(timedelta(0), self.run.deadline - datetime.now(timezone.utc))

    # -- setup check
    def check(self, setup, on_step):
        if self.state not in (S.READY, S.FAILED, S.UNINSTALLED):
            return False
        steps = ['machine', 'package', 'game', 'launch']
        installed = model.is_installed()
        self._enter(S.CHECKING, Notice('info', 'Checking setup…'))

        def report(step, status, detail='', fraction=None):
            self.post(lambda: on_step(step, status, detail, fraction))

        def job():
            failed = None
            for step in steps:
                if failed:
                    report(step, 'skipped')
                    continue
                report(step, 'running')
                try:
                    if step == 'machine':
                        report(step, 'ok', ' · '.join(setup.check_machine(lambda _: None)))
                    elif step == 'package':
                        if not model.is_package():
                            report(step, 'skipped', 'Development folder: no package manifest.')
                            continue
                        setup.verify_package(lambda text: None, None, lambda done, total: report(step, 'running', f'{done} of {total} files', done / total))
                        report(step, 'ok', 'Every packaged file matches its checksum.')
                    elif step == 'game':
                        if not installed:
                            report(step, 'skipped', 'The game is not installed yet.')
                            continue
                        setup.verify_installed_game(lambda text: None, None, lambda done, total: report(step, 'running', f'{done} of {total} files', done / total))
                        report(step, 'ok', 'All imported game files match.')
                    elif step == 'launch':
                        if not installed:
                            report(step, 'skipped')
                            continue
                        result = run_runtime(['-Action', 'Check', '-CandidateRoot', str(model.CANDIDATE)], model.LOGS / f'{run_name("check")}.log', CHECK_TIMEOUT)
                        if result.code:
                            raise ValueError(failure_notice(result).text + ' ' + (result.error or ''))
                        free = json.loads(result.output[result.output.index('{'):]).get('freeGiB')
                        report(step, 'ok', f'Ports free, no other Xenia running, {free} GB free.')
                except Exception as exc:
                    failed = str(exc)
                    report(step, 'failed', failed)
            return failed
        self._work(job, self._checked)
        return True

    def _checked(self, failed, error):
        failed = failed or (str(error) if error else None)
        if not model.is_installed():
            self._enter(S.UNINSTALLED, Notice('error', 'Setup check failed.', failed, ('setup',)) if failed else None)
        elif failed:
            self._enter(S.FAILED, Notice('error', 'Setup check found a problem.', failed, ('check',)))
        else:
            self._enter(S.READY, Notice('ok', 'Setup check passed.', 'Everything needed to play is in place.'))

    # -- install
    def install(self, setup, source, report, progress):
        if self.state not in (S.UNINSTALLED, S.FAILED):
            return False
        self._install_cancel.clear()
        self._enter(S.INSTALLING, Notice('info', 'Installing…'))

        def job():
            setup.check_machine(lambda text: self.post(lambda: report(text)))
            setup.import_game(source, lambda text: self.post(lambda: report(text)), self._install_cancel,
                              lambda done, total: self.post(lambda: progress(done / total)))
        self._work(job, self._installed)
        return True

    def cancel_install(self):
        self._install_cancel.set()

    def _installed(self, _, error):
        if error is None and model.is_installed():
            self._enter(S.READY, Notice('ok', 'Installation complete.', 'Choose your character and press Play.'))
        elif model.is_installed():
            self._enter(S.FAILED, Notice('error', 'Setup could not finish.', str(error), ('setup',)))
        else:
            self._enter(S.UNINSTALLED, Notice('error', 'Setup could not finish.', str(error) if error else '', ('setup',)))
