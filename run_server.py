r"""Start GiroWatch as a background program: python run_server.py <data folder>

The Windows Server installer runs this at startup. Settings come from
server_settings.json in the data folder, and output goes to logs\girowatch.log.
"""
import json
import os
from pathlib import Path
import sys
import threading

LOG_LIMIT = 20 * 1024 * 1024


class RotatingLog:
    """A stdout/stderr stand-in that keeps one older file, so logs cannot fill the disk."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.stream = self.path.open('a', encoding='utf-8', errors='replace')

    def write(self, text):
        with self.lock:
            self.stream.write(text)
            self.stream.flush()
            if self.stream.tell() > LOG_LIMIT:
                self.stream.close()
                self.path.replace(self.path.with_suffix('.old.log'))
                self.stream = self.path.open('a', encoding='utf-8', errors='replace')
        return len(text)

    def flush(self):
        pass


def main():
    data = Path(sys.argv[1]).resolve()
    settings = json.loads((data / 'server_settings.json').read_text(encoding='utf-8-sig'))
    (data / 'logs').mkdir(exist_ok=True)
    sys.stdout = sys.stderr = RotatingLog(data / 'logs' / 'girowatch.log')
    os.environ.update(GIROWATCH_DATA_DIR=str(data), GIROWATCH_HOST=settings['host'],
                      GIROWATCH_ALLOWED_HOSTS=settings['allowed_hosts'], GIROWATCH_WEBMONITOR=settings['webmonitor'],
                      # The desktop copy turns sign-in off ("sign_in": false); the server keeps it on.
                      GIROWATCH_SIGN_IN='1' if settings.get('sign_in', True) else '0')
    sys.argv = [sys.argv[0], '--port', str(settings['port'])]
    import web_app  # Imported after the settings above, which it reads on import.
    web_app.main()


if __name__ == '__main__':
    main()
