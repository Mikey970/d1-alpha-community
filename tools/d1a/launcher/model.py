"""Installed-package inspection: paths, bundled tools, saves, rosters, Xenia profiles and preferences."""
from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / 'tools/d1a'
CANDIDATE = ROOT / 'runtime/candidate-community-r576-20260921'
CONFIG = CANDIDATE / 'xenia-canary-netplay.config.toml'
PREFERENCES = CANDIDATE / 'launcher-preferences.json'
LOGS = ROOT / 'runtime/launcher-logs'
ORIGINAL_CHARACTER = '0000000200000002'
NO_WINDOW = subprocess.CREATE_NO_WINDOW


@dataclass(frozen=True)
class Save:
    id: str
    title: str
    subtitle: str
    glyph: str


# Each save is a separate profile folder with its own roster and equipment.
SAVES = [
    Save('hunter-arc', 'Hunter', 'Arc', 'hunter'),
    Save('hunter-ghost', 'Hunter', 'Ghost Gun', 'hunter'),
    Save('warlock-nova', 'Warlock', 'Nova Bomb', 'warlock'),
    Save('warlock-radiance', 'Warlock', 'Radiance', 'warlock'),
    Save('titan-arc', 'Titan', 'Fist of Havoc', 'titan'),
    *[Save(f'e3-{n}', 'E3 test character', str(n), 'e3') for n in range(18, 26)],
]
SAVE_IDS = {save.id for save in SAVES}


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, TOOLS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tool(relative, fallback=None):
    bundled = ROOT / relative
    if bundled.is_file():
        return str(bundled)
    return shutil.which(fallback) if fallback else None


def powershell():
    found = tool('runtimes/powershell/pwsh.exe', 'pwsh')
    if found:
        return found
    installed = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'PowerShell/7/pwsh.exe'
    return str(installed) if installed.is_file() else None


def node():
    return tool('runtimes/node/node.exe', 'node')


def clean_environment():
    # Inherited Node options can change module loading in the bundled runtime.
    return {key: value for key, value in os.environ.items() if key.upper() not in ('NODE_OPTIONS', 'NODE_PATH', 'NODE_ENV')}


def is_installed():
    return (CANDIDATE / 'game/default.xex').is_file()


def is_package():
    return (ROOT / 'package-manifest.json').is_file()


def release():
    try:
        return json.loads((ROOT / 'release.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'version': 'r576', 'candidate': None}


def release_label():
    info = release()
    return f'Candidate {info["candidate"]}' if info.get('candidate') else 'Development build'


def read_catalog(save_id, character=ORIGINAL_CHARACTER, timeout=60):
    """Roster and owned primary/special/heavy weapons for one save. Read-only."""
    executable = node()
    if not executable:
        raise ValueError('Bundled Node is missing. Extract a fresh copy of the package.')
    result = subprocess.run([executable, str(TOOLS / 'community-loadout.cjs'), str(CANDIDATE), save_id, 'catalog', '{}', character],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
                            cwd=ROOT, env=clean_environment(), stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if result.returncode:
        message = next((line for line in reversed(result.stderr.splitlines()) if 'Error' in line), result.stderr.strip()[-300:])
        raise ValueError(message or 'The save could not be read.')
    data = json.loads(result.stdout)
    weapons = {slot: [(item['label'], item['soid']) for item in data['items'] if item['slot'] == slot] for slot in (7, 8, 9)}
    roster = [(item['label'], item['soid']) for item in data['roster']]
    return {'roster': roster, 'character': data['characterId'], 'weapons': weapons,
            'selected': {int(slot): soid for slot, soid in data.get('selected', {}).items()}}


@dataclass(frozen=True)
class Profile:
    xuid: str
    tile: Path | None


def xenia_profiles():
    """Local Xenia profiles created in this install (content/<XUID>/FFFE07D1/00010000/<XUID>/Account)."""
    profiles = []
    content = CANDIDATE / 'content'
    try:
        folders = sorted(content.iterdir(), key=lambda path: path.stat().st_mtime)
    except OSError:
        return profiles
    for folder in folders:
        if not re.fullmatch(r'E0[0-9A-F]{14}', folder.name):
            continue
        home = folder / 'FFFE07D1/00010000' / folder.name
        if (home / 'Account').is_file():
            tile = home / 'tile_64.png'
            profiles.append(Profile(folder.name, tile if tile.is_file() else None))
    return profiles


def profile_label(xuid):
    return f'Local profile {xuid[-4:]}'


def load_preferences():
    try:
        value = json.loads(PREFERENCES.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_preferences(values):
    PREFERENCES.parent.mkdir(parents=True, exist_ok=True)
    temporary = PREFERENCES.with_name(PREFERENCES.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(values, indent=2), encoding='utf-8')
    os.replace(temporary, PREFERENCES)


def open_path(path):
    path = Path(path)
    if path.exists():
        os.startfile(path)
        return True
    return False
