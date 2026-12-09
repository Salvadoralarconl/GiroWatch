r"""Open GiroWatch on this PC (the desktop shortcut runs this with pythonw, so no console window appears).

Starts GiroWatch in the background if it is not already running, waits until it answers, then opens it
in its own app window (Microsoft Edge or Chrome in app mode, falling back to the default browser).
The background program keeps scanning after the window is closed; "Stop GiroWatch" in the Start menu
(desktop_launcher.py --stop) ends it.

Data lives in %LOCALAPPDATA%\GiroWatch\data; settings are in server_settings.json there.
"""
import ctypes
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

APP = Path(__file__).resolve().parent
DATA = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'GiroWatch' / 'data'
SETTINGS = DATA / 'server_settings.json'
BROWSERS = (r'Microsoft\Edge\Application\msedge.exe', r'Google\Chrome\Application\chrome.exe')


def message(text):
    ctypes.windll.user32.MessageBoxW(None, text, 'GiroWatch', 0x10)


def is_girowatch(port):
    """True only when this person's desktop GiroWatch (no sign-in) answers on this port. Another program,
    or another GiroWatch such as a development or server copy with sign-in, does not count."""
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/account', timeout=2) as response:
            account = json.loads(response.read().decode('utf-8'))
        return bool((account.get('user') or {}).get('local'))
    except Exception:
        return False


def port_free(port):
    with socket.socket() as probe:
        return probe.connect_ex(('127.0.0.1', port)) != 0


def settings():
    return json.loads(SETTINGS.read_text(encoding='utf-8-sig'))


def save_settings(values):
    SETTINGS.write_text(json.dumps(values, indent=2), encoding='utf-8')


def start(values):
    """Start the background program, moving to the next free port if another program has GiroWatch's."""
    port = values['port']
    while not port_free(port) and not is_girowatch(port):
        port += 1
    if port != values['port']:
        values['port'] = port
        save_settings(values)
    if is_girowatch(port):
        return port
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    flags = 0x00000008 | 0x00000200 | 0x08000000  # Detached, own process group, no window.
    subprocess.Popen([str(pythonw if pythonw.exists() else sys.executable), str(APP / 'run_server.py'), str(DATA)],
                     cwd=str(APP), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        if is_girowatch(port):
            return port
        time.sleep(0.5)
    message(f'GiroWatch did not start.\n\nDetails are in:\n{DATA / "logs" / "girowatch.log"}')
    raise SystemExit(1)


def open_window(url):
    """An app window (no tabs or address bar) in Edge or Chrome; the default browser otherwise."""
    roots = [os.environ.get(name) for name in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA')]
    for relative in BROWSERS:
        for root in filter(None, roots):
            browser = Path(root) / relative
            if browser.exists():
                subprocess.Popen([str(browser), f'--app={url}'], close_fds=True)
                return
    webbrowser.open(url)


def stop(values):
    """End the background program that serves this user's GiroWatch."""
    port = values['port']
    if not is_girowatch(port):
        return
    script = (f"Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | "
              "ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }")
    subprocess.run(['powershell.exe', '-NoProfile', '-Command', script], creationflags=0x08000000)


def main():
    if not SETTINGS.exists():
        message(f'GiroWatch is not set up for this user.\n\nRun Install.cmd from the GiroWatch package again.\n\n({SETTINGS})')
        raise SystemExit(1)
    values = settings()
    if '--stop' in sys.argv:
        stop(values)
        return
    port = start(values)
    open_window(f'http://127.0.0.1:{port}/')


if __name__ == '__main__':
    main()
