"""D1 Alpha community launcher. Destinations are chosen in the game's own Director."""
import argparse
import ctypes
import hashlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I leaves the script folder off sys.path

from launcher.app import PAGES, TITLE, App  # noqa: E402


def single_instance():
    """Hold a per-install mutex; if another launcher owns it, bring that window forward instead."""
    name = 'Local\\D1AlphaLauncher-' + hashlib.sha1(str(HERE).casefold().encode()).hexdigest()[:16]
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return handle
    user32 = ctypes.windll.user32
    window = user32.FindWindowW(None, TITLE)
    if window:
        user32.ShowWindow(window, 9)  # SW_RESTORE
        user32.SetForegroundWindow(window)
    return None


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system aware; Tk scales fonts from the system DPI
    except (AttributeError, OSError):
        ctypes.windll.user32.SetProcessDPIAware()
    parser = argparse.ArgumentParser()
    parser.add_argument('--page', choices=[name for name, _ in PAGES])
    parser.add_argument('--setup', action='store_const', const='setup', dest='page', help='Open on the Setup page.')
    page = parser.parse_args().page
    mutex = single_instance()
    if mutex is None:
        return
    App(page).mainloop()


if __name__ == '__main__':
    main()
