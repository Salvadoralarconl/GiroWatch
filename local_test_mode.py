"""Fictional data only; no production profiles, folders, or Windows controls."""
from datetime import datetime

from demo_data import demo_fixture
from web_service import WatchStore, write_json
from simulator_controls import SimulatorControls, TEST_APPS
from monitoring_service import Monitor


class TestMonitor(Monitor):
    def status(self):
        result = super().status()
        for app in result['applications']:
            app.update(self.store.simulators.status(app['name']))
            if app.get('process_running') and app.get('message', '').startswith('No dated logs found'):
                app['message'] = 'Waiting for first run'
        return result


def allow_test_request(method, path):
    # Allowlist: new API endpoints stay blocked until explicitly reviewed.
    allowed = {
        'GET': {'/api/state', '/api/contacts', '/api/monitoring', '/api/home-errors',
                '/api/profile', '/api/search', '/api/search-log', '/api/payers', '/api/application-log',
                '/api/services', '/api/service', '/api/service-log', '/api/log-library', '/api/log-library-view'},
        # Service and log-library routes are confined to the session's fictional logs by allowed_roots.
        'POST': {'/api/home-error-status', '/api/payers', '/api/application-action', '/api/monitoring-scan', '/api/monitoring-settings', '/api/contacts',
                 '/api/service-profile', '/api/service-discover', '/api/service-add', '/api/service-scan',
                 '/api/service-finding-status', '/api/service-settings', '/api/log-library'},
    }
    if path.startswith('/api/') and path not in allowed.get(method, set()):
        raise ValueError('Local test mode: server access, folder access, scanning, and application controls are disabled.')


class LocalTestStore(WatchStore):
    local_test_mode = True

    def __init__(self, root):
        super().__init__(root)
        self.simulators = SimulatorControls(self.root / 'simulators')
        self.monitor = TestMonitor(self)
        fixture = demo_fixture()
        folders = {}
        today = datetime.now()
        for number, name in enumerate(TEST_APPS, 1):
            log_folder = self.simulators.root / name / 'logs'
            log_folder.mkdir(parents=True, exist_ok=True)
            # A fictional sample beside the simulator's own log, so Search has something to find.
            text = fixture['text'].replace('10/16/2026', today.strftime('%m/%d/%Y')).replace('PAYERCODE', f'T{number}00')
            (log_folder / f'sample-{today:%Y%m%d}.log').write_text(text + '\n', encoding='utf-8')
            folders[name] = {'path': str(log_folder), 'recursive': False, 'extension': '.log'}
        write_json(self.root / 'folder_profiles.json', folders)
        write_json(self.root / 'web_data' / 'payers.json', {'payers': [
            {'main_payer': f'TEST PAYER {number}', 'py_code': f'T{number}00', 'destin_country': 'Testland',
             'currency': 'TST', 'delivery': 'Bank deposit', 'name': f'Fictional payer {number}',
             'order_distribution': 'Automatic', 'interface_name': name, 'interface_type': 'REST',
             'partner_name': 'Fictional partner', 'partner_distribution': 'Direct', 'phone': '', 'email': ''}
            for number, name in enumerate(TEST_APPS, 1)], 'updated_at': None})
        self.monitor.restore_settings()

    def service_options(self):
        from service_fixtures import write_service_fixtures
        logs = write_service_fixtures(self.root / 'service_logs')
        return {'allowed_roots': [logs], 'settings': {'webmonitor_path': str(logs / 'WEBMONITOR')}}

    def application_action(self, payload):
        return self.simulators.action(payload)

    def open_simulators(self):
        for name in TEST_APPS:
            self.simulators.action({'application': name, 'action': 'restart'})
        self.monitor.start()

    def close(self):
        self.monitor.stop()
        if self.monitor.thread:
            self.monitor.thread.join(timeout=10)
        self.simulators.close()

    def profiles(self):
        rules = demo_fixture()['rules'] + [
            {'match': 'SIMULATED WARNING', 'severity': 'Warning', 'message': 'TEST warning: order needs review'},
            {'match': 'SIMULATED ERROR', 'severity': 'Critical', 'message': 'TEST error: simulated processing failure'}]
        return {n: {'rules': rules} for n in TEST_APPS}

    def state(self):
        with self.lock:
            state = {'local_test_mode': True}
            state['applications'] = [dict(name=name, error_profile=True, folder_profile=True, control_profile=False)
                                     for name in TEST_APPS]
            return state
