"""Read and edit the emulator config in place: only whitelisted keys change, everything else is kept."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tomllib
import uuid

# (config key suffix, label, group). Labels describe the default game action.
BINDINGS = [
    ('left_thumb_up', 'Move forward', 'Movement'), ('left_thumb_down', 'Move back', 'Movement'),
    ('left_thumb_left', 'Move left', 'Movement'), ('left_thumb_right', 'Move right', 'Movement'),
    ('right_thumb_up', 'Look up', 'Movement'), ('right_thumb_down', 'Look down', 'Movement'),
    ('right_thumb_left', 'Look left', 'Movement'), ('right_thumb_right', 'Look right', 'Movement'),
    ('left_thumb', 'Sprint (left stick)', 'Movement'), ('right_thumb', 'Melee (right stick)', 'Movement'),
    ('right_trigger', 'Fire', 'Combat'), ('left_trigger', 'Aim', 'Combat'),
    ('x', 'Reload / interact (X)', 'Combat'), ('y', 'Switch weapon (Y)', 'Combat'),
    ('a', 'Jump / confirm (A)', 'Combat'), ('b', 'Crouch / back (B)', 'Combat'),
    ('left_shoulder', 'Grenade / previous tab', 'Combat'), ('right_shoulder', 'Ability / next tab', 'Combat'),
    ('back', 'Ghost / activity map', 'Menus'), ('start', 'Character menu', 'Menus'),
    ('dpad_up', 'D-pad up', 'Menus'), ('dpad_down', 'D-pad down', 'Menus'),
    ('dpad_left', 'D-pad left', 'Menus'), ('dpad_right', 'D-pad right', 'Menus'),
]
# Shipped keyboard layout, used by "Reset to defaults".
DEFAULT_BINDINGS = {
    'left_thumb_up': '_W', 'left_thumb_down': '_S', 'left_thumb_left': '_A', 'left_thumb_right': '_D',
    'right_thumb_up': '0x26', 'right_thumb_down': '0x28', 'right_thumb_left': '0x25', 'right_thumb_right': '0x27',
    'left_thumb': 'F', 'right_thumb': 'K', 'right_trigger': 'E O', 'left_trigger': 'Q I',
    'x': 'L', 'y': 'P', 'a': '0xBA', 'b': '0xDE', 'left_shoulder': '1', 'right_shoulder': '3',
    'back': 'Z', 'start': 'X', 'dpad_up': '^W', 'dpad_down': '^S', 'dpad_left': '^A', 'dpad_right': '^D',
}
KEY_NAMES = {
    0x08: 'Backspace', 0x09: 'Tab', 0x0D: 'Enter', 0x10: 'Shift', 0x11: 'Ctrl', 0x12: 'Alt', 0x14: 'Caps Lock',
    0x1B: 'Esc', 0x20: 'Space', 0x21: 'Page Up', 0x22: 'Page Down', 0x23: 'End', 0x24: 'Home',
    0x25: 'Left', 0x26: 'Up', 0x27: 'Right', 0x28: 'Down', 0x2D: 'Insert', 0x2E: 'Delete',
    0x6A: 'Num *', 0x6B: 'Num +', 0x6D: 'Num -', 0x6E: 'Num .', 0x6F: 'Num /',
    0xBA: ';', 0xBB: '=', 0xBC: ',', 0xBD: '-', 0xBE: '.', 0xBF: '/', 0xC0: '`',
    0xDB: '[', 0xDC: '\\', 0xDD: ']', 0xDE: "'",
    **{0x60 + n: f'Num {n}' for n in range(10)}, **{0x70 + n: f'F{n + 1}' for n in range(12)},
}
TOKEN = re.compile(r'[_^]?(?:[A-Z0-9]|0x[0-9A-Fa-f]{2})')
BINDING_VALUE = re.compile(rf'{TOKEN.pattern}(?: {TOKEN.pattern})*')
XUID = re.compile(r'E0[0-9A-F]{14}')
WINDOW_SIZES = [(1280, 720), (1600, 900), (1920, 1080), (2560, 1440)]
SIGNIN_SECTION = 'D1 Alpha'
VISUAL_DEFAULTS = {
    ('GPU', 'anisotropic_override'): -1,
    ('Display', 'postprocess_antialiasing'): '',
    ('Display', 'postprocess_scaling_and_sharpening'): '',
    ('Display', 'postprocess_ffx_cas_additional_sharpness'): 0,
}


def binding_prefix(name):
    """Movement ignores Shift so Shift+WASD can drive the D-pad."""
    if name.startswith('dpad_'):
        return '^'
    if name in ('left_thumb_up', 'left_thumb_down', 'left_thumb_left', 'left_thumb_right'):
        return '_'
    return ''


def token_for_key(vk, prefix=''):
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return prefix + chr(vk)
    return f'{prefix}0x{vk:02X}'


def key_name(token):
    body = token.lstrip('_^')
    if body.startswith('0x'):
        vk = int(body, 16)
        return KEY_NAMES.get(vk, f'Key {body.upper()}')
    return body


def token_label(token):
    return ('Shift + ' if token.startswith('^') else '') + key_name(token)


def binding_label(value):
    return ' / '.join(token_label(token) for token in value.split())


def token_identity(token):
    """(virtual key, shift mode) for conflict checks; mode is '_', '^' or '' for either."""
    mode = token[0] if token[0] in '_^' else ''
    body = token.lstrip('_^')
    return (int(body[2:], 16) if body.startswith('0x') else ord(body)), mode


def conflicts(bindings):
    """Binding names whose keys collide with another binding under the same Shift state."""
    seen = {}
    for name, value in bindings.items():
        for token in value.split():
            seen.setdefault(token_identity(token)[0], []).append((name, token_identity(token)[1]))
    clashing = set()
    for uses in seen.values():
        for index, (name, mode) in enumerate(uses):
            for other, other_mode in uses[index + 1:]:
                if other != name and (not mode or not other_mode or mode == other_mode):
                    clashing.update((name, other))
    return clashing


def section_header(section):
    return re.compile(r'(?m)^\[(?:' + re.escape(section) + r'|"' + re.escape(section) + r'")\][^\n]*\n')


def read_config(path):
    original = Path(path).read_text(encoding='utf-8-sig')
    # This emulator writes an unquoted header. Repair in memory, then atomically on save.
    text = re.sub(r'(?m)^\[D1 Alpha\](?=\r?$)', '["D1 Alpha"]', original)
    return original, text, tomllib.loads(text)


def settings_from(data):
    """Current values for everything the launcher edits."""
    winkey = data.get('HID', {}).get('WinKey', {})
    return {
        'fullscreen': data['Display']['fullscreen'], 'vsync': data['GPU']['vsync'], 'mute': data['APU']['mute'],
        'scale': (data['GPU']['draw_resolution_scale_x'], data['GPU']['draw_resolution_scale_y']),
        'window': (data['UI']['window_size_x'], data['UI']['window_size_y']),
        'signin': data.get('Profiles', {}).get('logged_profile_slot_0_xuid', ''),
        'bindings': {name: winkey.get('keybind_' + name, '') for name, _, _ in BINDINGS},
        **{key: data[section].get(key, default) for (section, key), default in VISUAL_DEFAULTS.items()},
    }


def validate(section, key, value):
    if section == 'HID.WinKey':
        if key not in {'keybind_' + name for name, _, _ in BINDINGS} or not isinstance(value, str) or not BINDING_VALUE.fullmatch(value):
            raise ValueError('Unsupported keyboard binding')
    elif (section, key) in {('APU', 'mute'), ('Display', 'fullscreen'), ('GPU', 'vsync'),
                            (SIGNIN_SECTION, 'd1a_auto_confirm_single_profile_signin')}:
        if type(value) is not bool:
            raise ValueError('Expected an on/off setting')
    elif section == 'GPU' and key in ('draw_resolution_scale_x', 'draw_resolution_scale_y'):
        if type(value) is not int or value not in (1, 2, 3):
            raise ValueError('Resolution scale must be 1, 2 or 3')
    elif (section, key) == ('GPU', 'anisotropic_override'):
        if type(value) is not int or not -1 <= value <= 5:
            raise ValueError('Texture filtering override must be an integer from -1 to 5')
    elif (section, key) == ('Display', 'postprocess_antialiasing'):
        if not isinstance(value, str) or value not in ('', 'none', 'fxaa', 'fxaa_extreme'):
            raise ValueError('Unsupported anti-aliasing mode')
    elif (section, key) == ('Display', 'postprocess_scaling_and_sharpening'):
        if not isinstance(value, str) or value not in ('', 'bilinear', 'cas', 'fsr'):
            raise ValueError('Unsupported sharpening or upscaling mode')
    elif (section, key) == ('Display', 'postprocess_ffx_cas_additional_sharpness'):
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise ValueError('CAS sharpness must be between 0 and 1')
    elif section == 'UI' and key in ('window_size_x', 'window_size_y'):
        if type(value) is not int or not 640 <= value <= 7680:
            raise ValueError('Unsupported window size')
    elif (section, key) == ('Profiles', 'logged_profile_slot_0_xuid'):
        if not isinstance(value, str) or (value and not XUID.fullmatch(value)):
            raise ValueError('Unsupported profile')
    else:
        raise ValueError('Unsupported setting')


def save_config(path, original, text, changes):
    path = Path(path)
    if path.read_text(encoding='utf-8-sig') != original:
        raise ValueError('The configuration changed while Settings was open. Reopen Settings and try again.')
    for (section, key), value in changes.items():
        validate(section, key, value)
        # Replace only the selected keys, preserving comments and unrelated settings.
        header = section_header(section).search(text)
        if not header:
            raise ValueError(f'Missing configuration section: {section}')
        end = re.search(r'(?m)^\[', text[header.end():])
        stop = header.end() + end.start() if end else len(text)
        body, count = re.subn(r'(?m)^(' + re.escape(key) + r'\s*=\s*)(?:"[^"\n]*"|[^\s#]+)',
                              lambda m: m[1] + json.dumps(value), text[header.end():stop])
        if count == 0 and (section, key) in VISUAL_DEFAULTS:
            body = f'{key} = {json.dumps(value)}\n' + body
        elif count != 1:
            raise ValueError(f'Missing or duplicate setting: {key}')
        text = text[:header.end()] + body + text[stop:]
    tomllib.loads(text)
    backup = path.with_name(path.name + '.' + hashlib.sha256(original.encode()).hexdigest()[:16] + '.settings.bak')
    if not backup.exists():
        backup.write_text(original, encoding='utf-8')
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(text, encoding='utf-8')
    os.replace(temporary, path)
    return text


def changes_between(before, after):
    """Config edits needed to go from one settings_from() dict to another."""
    changes = {}
    for key, section, name in (('fullscreen', 'Display', 'fullscreen'), ('vsync', 'GPU', 'vsync'), ('mute', 'APU', 'mute')):
        if after[key] != before[key]:
            changes[(section, name)] = after[key]
    for section, key in VISUAL_DEFAULTS:
        if after[key] != before[key]:
            changes[(section, key)] = after[key]
    for key, section, names in (('scale', 'GPU', ('draw_resolution_scale_x', 'draw_resolution_scale_y')),
                                ('window', 'UI', ('window_size_x', 'window_size_y'))):
        # A custom asymmetric value stays untouched unless it was changed here.
        if after[key] != before[key]:
            changes.update({(section, name): value for name, value in zip(names, after[key])})
    if after['signin'] != before['signin']:
        changes[('Profiles', 'logged_profile_slot_0_xuid')] = after['signin']
        # Confirm the sign-in prompt only when a profile is loaded automatically.
        changes[(SIGNIN_SECTION, 'd1a_auto_confirm_single_profile_signin')] = bool(after['signin'])
    for name, value in after['bindings'].items():
        if value != before['bindings'].get(name):
            changes[('HID.WinKey', 'keybind_' + name)] = value
    return changes
