r"""Run the local website: .\.venv\Scripts\python.exe web_app.py"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from web_service import WatchStore
from application_control import application_action
from accounts import Accounts, AccountError

ROOT = Path(__file__).resolve().parent
# Profiles and web_data live beside the code unless a server deployment points elsewhere.
DATA_ROOT = Path(os.environ.get('GIROWATCH_DATA_DIR') or ROOT)


def perform_application_action(store, payload):
    control = getattr(store, 'application_action', application_action)
    result = control(payload)
    if payload.get('action') == 'restart':
        control({**payload, 'action': 'run'})
    if payload.get('action') in ('run', 'restart'):
        store.monitor.scan_after_run(payload['application'])
    return result


def account_handler(host):
    """Accounts with sign-in, or none at all for the desktop copy (GIROWATCH_SIGN_IN=0).
    Without sign-in GiroWatch must listen on this PC only, so nobody else on the network can reach it."""
    if os.environ.get('GIROWATCH_SIGN_IN', '1').strip() == '0':
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise SystemExit('GiroWatch without sign-in only runs on 127.0.0.1. Turn sign-in on to serve other PCs.')
        from accounts import NoSignIn
        return NoSignIn(DATA_ROOT)
    return Accounts(DATA_ROOT)


def make_handler(store, accounts=None):
    accounts = accounts or Accounts(store.root)
    # Server names people may browse to, as an explicit list so DNS rebinding stays blocked.
    server_names = {name.strip().casefold() for name in os.environ.get('GIROWATCH_ALLOWED_HOSTS', '').split(',') if name.strip()}
    class Handler(BaseHTTPRequestHandler):
        def send(self, status, body, content_type='application/json; charset=utf-8', cookie=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            if cookie is not None:
                self.send_header('Set-Cookie', cookie)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def allowed_host(self):
            host = self.headers.get('Host') or ''
            return (host in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
                    or host.rsplit(':', 1)[0].casefold() in server_names)

        def do_GET(self):
            if not self.allowed_host():
                return self.send(403, {'error': 'Use the local GiroWatch address.'})
            path = urlparse(self.path).path
            try:
                if path == '/api/account':
                    return self.send(200, {'user': accounts.current_user(self.headers.get('Cookie')),
                                           'needsSetup': accounts.needs_setup()})
                if path.startswith('/api/') and not accounts.current_user(self.headers.get('Cookie')):
                    return self.send(401, {'error': 'Sign in to continue.'})
                if getattr(store, 'local_test_mode', False):
                    from local_test_mode import allow_test_request
                    allow_test_request('GET', path)
                if path == '/api/state':
                    return self.send(200, store.state())
                if path == '/api/contacts':
                    return self.send(200, store.contacts())
                if path == '/api/monitoring':
                    return self.send(200, store.monitor.status())
                if path == '/api/application-log':
                    query = parse_qs(urlparse(self.path).query)
                    return self.send(200, store.application_log(query.get('application', [''])[0]))
                if path == '/api/home-errors':
                    query = parse_qs(urlparse(self.path).query)
                    return self.send(200, store.home_errors.results(query.get('id', [''])[0]))
                if path == '/api/profile':
                    query = parse_qs(urlparse(self.path).query)
                    return self.send(200, store.profile(query.get('section', [''])[0], query.get('application', [''])[0]))
                if path == '/api/services':
                    return self.send(200, store.services.status())
                if path in ('/api/service', '/api/service-log'):
                    query = parse_qs(urlparse(self.path).query)
                    service_id = query.get('id', [''])[0]
                    if path == '/api/service':
                        return self.send(200, store.services.details(service_id))
                    return self.send(200, store.services.log_context(service_id, query.get('finding', [''])[0],
                                                                     query.get('source', [''])[0]))
                if path == '/api/log-library':
                    return self.send(200, store.log_library.library())
                if path == '/api/log-library-view':
                    query = parse_qs(urlparse(self.path).query)
                    return self.send(200, store.log_library.view(query.get('id', [''])[0]))
                if path == '/api/search':
                    query = parse_qs(urlparse(self.path).query)
                    return self.send(200, store.search(query.get('q', [''])[0], query.get('start', [''])[0], query.get('end', [''])[0],
                                                       query.get('mode', ['text'])[0]))
                if path == '/api/search-log':
                    query = parse_qs(urlparse(self.path).query)
                    return self.send(200, store.search_log(query.get('file', [''])[0]))
                if path == '/api/payers':
                    return self.send(200, store.payers())
                # Explicit asset list: profile files and arbitrary paths are never served.
                assets = {'/': ('design.html', 'text/html'), '/design.js': ('design.js', 'text/javascript'),
                          '/design.css': ('design.css', 'text/css'), '/theme.css': ('theme.css', 'text/css'),
                          '/services.js': ('services.js', 'text/javascript'), '/log-library.js': ('log-library.js', 'text/javascript'), '/services.css': ('services.css', 'text/css'),
                          '/account.js': ('account.js', 'text/javascript'), '/account.css': ('account.css', 'text/css'),
                          '/account-animation.js': ('account-animation.js', 'text/javascript'),
                          '/load-failure.js': ('load-failure.js', 'text/javascript'), '/load-failure.css': ('load-failure.css', 'text/css'),
                          '/offline.html': ('offline.html', 'text/html'), '/sw.js': ('sw.js', 'text/javascript'),
                          '/qrcode.min.js': ('qrcode.min.js', 'text/javascript')}
                if path in assets:
                    filename, kind = assets[path]
                    return self.send(200, (ROOT / 'web' / filename).read_bytes(), kind + '; charset=utf-8')
                if re.fullmatch(r'/assets/[A-Za-z0-9_-]+\.png', path):
                    asset = ROOT / 'web' / 'assets' / path.rsplit('/', 1)[1]
                    if asset.is_file():
                        return self.send(200, asset.read_bytes(), 'image/png')
                return self.send(404, {'error': 'Not found.'})
            except (ValueError, OSError) as error:
                return self.send(400, {'error': str(error)})

        def do_POST(self):
            # JSON-only and same-origin. Local log contents never leave this machine.
            origin = self.headers.get('Origin')
            if not self.allowed_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
                return self.send(403, {'error': 'Only the local GiroWatch page can make changes.'})
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                return self.send(415, {'error': 'Send JSON.'})
            try:
                path = urlparse(self.path).path
                if path != '/api/account' and not accounts.current_user(self.headers.get('Cookie')):
                    return self.send(401, {'error': 'Sign in to continue.'})
                size = int(self.headers.get('Content-Length', '0'))
                limit = 4096 if path == '/api/account' else 6 * 1024 * 1024
                if not 0 < size <= limit:
                    return self.send(413, {'error': 'Send less than 6 MB at a time.'})
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError('Expected a JSON object.')
                if path == '/api/account':
                    result, cookie = accounts.action(payload, self.headers.get('Cookie'))
                    return self.send(200, result, cookie=cookie)
                if getattr(store, 'local_test_mode', False):
                    from local_test_mode import allow_test_request
                    allow_test_request('POST', urlparse(self.path).path)
                routes = {'/api/configure': store.configure, '/api/payers': store.payers,
                          '/api/application-action': lambda payload: perform_application_action(store, payload),
                          '/api/contacts': store.contacts,
                          '/api/home-error-status': store.home_errors.set_status,
                          '/api/monitoring-scan': store.monitor.request_scan,
                          '/api/monitoring-settings': store.monitor.configure_scanning,
                          '/api/folder-profile': store.folder_profile,
                          '/api/service-profile': store.services.save_profile,
                          '/api/service-discover': store.services.discover,
                          '/api/service-add': store.services.add_candidates,
                          '/api/service-scan': store.services.request_scan,
                          '/api/service-finding-status': store.services.set_finding_status,
                          '/api/service-settings': store.services.configure,
                          '/api/log-library': store.log_library.save,
                          '/api/log-library-reveal': store.log_library.reveal}
                route = routes.get(urlparse(self.path).path)
                if not route:
                    return self.send(404, {'error': 'Not found.'})
                return self.send(200, route(payload))
            except AccountError as error:
                return self.send(error.status, {'error': str(error), **error.extra})
            except (ValueError, OSError, TypeError, KeyError) as error:
                return self.send(400, {'error': str(error)})

    return Handler


def main():
    parser = argparse.ArgumentParser(description='GiroWatch local browser interface')
    parser.add_argument('--host', default=os.environ.get('GIROWATCH_HOST', '127.0.0.1'), help='Address to listen on')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--local-test', action='store_true', help='Use fictional applications with server access and application controls blocked')
    parser.add_argument('--test-windows', action='store_true', help='Open desktop simulators (requires --local-test)')
    args = parser.parse_args()
    if args.test_windows and not args.local_test:
        parser.error('--test-windows requires --local-test')
    if args.local_test:
        import tempfile
        from local_test_mode import LocalTestStore
        test_session = tempfile.TemporaryDirectory(prefix='girowatch-local-test-')
        store = LocalTestStore(Path(test_session.name))
    else:
        store = WatchStore(DATA_ROOT)
        store.monitor.restore_settings()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(store, account_handler(args.host)))
    if args.local_test and args.test_windows:
        store.open_simulators()
    store.monitor.start()
    store.services.start()
    print(f'GiroWatch is ready at http://{args.host}:{args.port}', flush=True)
    print('LOCAL TEST MODE: only local TEST simulators and logs; production access blocked.' if args.local_test else 'Scanning controls are available in Settings. Press Ctrl+C to stop.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        store.monitor.stop()
        store.services.stop()
        server.server_close()
        if args.local_test:
            store.close()
            test_session.cleanup()


if __name__ == '__main__':
    main()
