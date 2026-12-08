"""Payer app colours come from today's unresolved rule matches; scanning follows log changes."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from web_service import WatchStore


class MonitoringTests(unittest.TestCase):
    def test_one_second_quiet_period_persists(self):
        monitor=self.store.monitor
        monitor.configure_scanning({'action':'preferences','quiet_seconds':1})
        restored=WatchStore(self.root).monitor
        restored.restore_settings()
        self.assertEqual(restored.quiet_seconds,1)
        self.assertEqual(restored.status()['automatic_mode'],'paused')
    def test_manual_scan_targets_and_queue_merging(self):
        monitor = self.store.monitor
        name = self.store.state()['applications'][0]['name']
        monitor.request_scan({'application': name})
        self.assertEqual(monitor.queued_applications, {name})
        monitor.request_scan({'application': name})
        self.assertEqual(monitor.queued_applications, {name})
        with self.assertRaises(ValueError):
            monitor.request_scan({'application': 'Unknown app'})
        monitor.request_scan({})
        self.assertIsNone(monitor.queued_applications)
        monitor.request_scan({'application': name})
        self.assertIsNone(monitor.queued_applications)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.logs = self.root / 'logs' / 'FRIDAY'
        self.logs.mkdir(parents=True)
        self.file = self.logs / datetime.now().strftime('%Y%m%d.log')
        self.store = WatchStore(self.root)
        for section, value in [('folders', {'path': str(self.logs.parent), 'recursive': True}),
                               ('errors', {'rules': [{'match': 'WARN', 'severity': 'Warning'},
                                                     {'match': 'FAIL', 'severity': 'Critical'},
                                                     {'match': 'IGNORE', 'severity': 'Ignore'}]})]:
            self.store.configure({'action': 'save', 'application': 'Monitor Test', 'section': section, 'profile': value})

    def tearDown(self):
        self.temp.cleanup()

    def test_preferences_persist_without_changing_scanning(self):
        monitor=self.store.monitor
        monitor.restore_settings()
        self.assertTrue(monitor.change_driven)  # automatic scanning is the default
        monitor.configure_scanning({'action':'preferences','quiet_seconds':20,'notifications':{'resolved':True,'sound':True}})
        self.assertTrue(monitor.change_driven)
        self.assertEqual(monitor.quiet_seconds,20)
        restored=WatchStore(self.root).monitor
        restored.restore_settings()
        self.assertTrue(restored.change_driven)
        self.assertEqual(restored.quiet_seconds,20)
        self.assertTrue(restored.notifications['resolved'])
        restored.configure_scanning({'action':'pause'})
        self.assertEqual(restored.quiet_seconds,20)
        self.assertTrue(restored.notifications['sound'])
        paused=WatchStore(self.root).monitor
        paused.restore_settings()
        self.assertFalse(paused.change_driven)  # a saved Pause is respected after a restart
        for invalid in (0,60,90,True,'20',120):
            with self.assertRaises(ValueError):
                restored.configure_scanning({'action':'preferences','quiet_seconds':invalid})
        with self.assertRaises(ValueError):
            restored.configure_scanning({'action':'preferences','notifications':{'sound':'yes'}})

    def scan(self, text):
        self.file.write_text(text + '\n', encoding='utf-8')
        self.store.monitor.scan_once()
        return next(app for app in self.store.monitor.status()['applications'] if app['name'] == 'Monitor Test')

    def test_rule_matches_set_the_colour(self):
        for text, expected in [('activity', 'green'), ('IGNORE expected', 'green'),
                               ('WARN retry', 'yellow'), ('WARN retry\nFAIL request', 'red')]:
            result = self.scan(text)
            self.assertEqual(result['color'], expected, text)
            self.assertFalse(result['pending'])

    def test_resolving_the_incident_turns_the_app_green(self):
        self.assertEqual(self.scan('activity\nFAIL request')['color'], 'red')
        incident = self.store.home_errors.results()['incidents'][0]
        self.assertEqual((incident['line_number'], incident['severity']), (2, 'Error'))
        self.assertIn('activity', self.store.home_errors.results(incident['id'])['incident']['context'])
        self.store.home_errors.set_status({'id': incident['id'], 'status': 'Resolved'})
        self.store.monitor.scan_once()
        self.assertEqual(next(a for a in self.store.monitor.status()['applications'] if a['name'] == 'Monitor Test')['color'], 'green')

    def test_only_todays_log_raises_incidents(self):
        yesterday = self.logs / (datetime.now() - timedelta(days=1)).strftime('%Y%m%d.log')
        yesterday.write_text('FAIL request\n', encoding='utf-8')
        self.store.monitor.scan_once()
        result = next(a for a in self.store.monitor.status()['applications'] if a['name'] == 'Monitor Test')
        self.assertEqual(result['color'], 'green')
        self.assertEqual(self.store.home_errors.results()['incidents'], [])

    def test_unavailable_folder_is_not_green(self):
        self.logs.rmdir()
        self.store.monitor.scan_once()
        result = next(a for a in self.store.monitor.status()['applications'] if a['name'] == 'Monitor Test')
        self.assertIsNone(result['color'])
        self.assertIn('No dated logs', result['message'])

    def test_missing_error_rules_means_setup_needed(self):
        self.store.configure({'action': 'delete', 'application': 'Monitor Test', 'section': 'errors'})
        self.store.monitor.scan_once()
        result = next(a for a in self.store.monitor.status()['applications'] if a['name'] == 'Monitor Test')
        self.assertIsNone(result['color'])
        self.assertTrue(result['message'].startswith('Setup needed'))

    def test_appended_lines_are_read_once_and_partial_lines_wait(self):
        self.scan('old activity\n' * 5000 + 'activity')
        with self.file.open('ab') as file:
            file.write(b'WAR')
        self.store.monitor.scan_once()
        self.assertEqual(self.store.home_errors.results()['incidents'], [])
        restarted = WatchStore(self.root)  # The offset and the partial line survive a restart.
        with self.file.open('ab') as file:
            file.write(b'N retry\n')
        restarted.monitor.scan_once()
        incidents = restarted.home_errors.results()['incidents']
        self.assertEqual([(i['line_number'], i['severity']) for i in incidents], [(5002, 'Warning')])

    def test_rule_change_rereads_the_log(self):
        self.assertEqual(self.scan('WARN retry')['color'], 'yellow')
        self.store.configure({'action': 'save', 'application': 'Monitor Test', 'section': 'errors',
                              'profile': {'rules': [{'match': 'WARN', 'severity': 'Ignore'}]}})
        self.store.monitor.scan_once()
        result = next(a for a in self.store.monitor.status()['applications'] if a['name'] == 'Monitor Test')
        self.assertEqual(result['color'], 'green')

    def test_unresolved_incident_stays_visible_across_restarted_runs(self):
        self.scan('BEGIN PROCESS\nactivity\nEND PROCESS\nBEGIN PROCESS\nactivity')
        incident={'application':'Monitor Test','severity':'Warning','status':'Active'}
        with patch.object(self.store.home_errors,'results',return_value={'incidents':[incident]}):
            result=next(a for a in self.store.monitor.status()['applications'] if a['name']=='Monitor Test')
            self.assertEqual(result['color'],'yellow')
            incident['severity']='Error'
            self.assertEqual(next(a for a in self.store.monitor.status()['applications'] if a['name']=='Monitor Test')['color'],'red')
            incident['status']='Resolved'
            self.assertEqual(next(a for a in self.store.monitor.status()['applications'] if a['name']=='Monitor Test')['color'],'green')

    def test_scheduler_waits_one_minute_between_scans_without_real_sleep(self):
        monitor = self.store.monitor
        with patch.object(monitor, 'scan_once') as scan, patch.object(monitor.wake, 'wait') as wait:
            wait.side_effect = lambda interval: monitor.stop_event.set()
            monitor._loop()
            scan.assert_called_once()
            wait.assert_called_once_with(60)

    def test_status_exposes_next_scan_and_queued_manual_request(self):
        monitor = self.store.monitor
        with patch.object(monitor, 'scan_once'), patch.object(monitor.wake, 'wait') as wait:
            wait.side_effect = lambda interval: monitor.stop_event.set()
            monitor._loop()
        status = monitor.status()
        self.assertIsNotNone(status['next_scan_at'])
        monitor.request_scan()
        self.assertTrue(monitor.status()['queued'])
        self.assertIsNone(monitor.status()['next_scan_at'])

    def test_change_watch_waits_for_thirty_quiet_seconds_and_targets_changed_app(self):
        monitor=self.store.monitor
        monitor.quiet_seconds=30
        self.file.write_text('BEGIN PROCESS\nactivity\nEND PROCESS\n',encoding='utf-8')
        with patch('monitoring_service.time.monotonic') as clock, patch.object(monitor,'application_waiting',return_value=True), patch.object(monitor,'scan_once') as scan:
            clock.return_value=0; monitor.watch_tick()
            clock.return_value=29; monitor.watch_tick();scan.assert_not_called()
            with self.file.open('a') as file:file.write('activity\n')
            clock.return_value=29; monitor.watch_tick()
            clock.return_value=58; monitor.watch_tick();scan.assert_not_called()
            clock.return_value=59; monitor.watch_tick();scan.assert_called_once_with({'Monitor Test'})
            clock.return_value=180; monitor.watch_tick();self.assertEqual(scan.call_count,1)
        self.assertIsNone(monitor.status()['next_scan_at'])

    def test_changed_log_requires_waiting_then_full_quiet_period(self):
        monitor=self.store.monitor
        monitor.quiet_seconds=10
        self.file.write_text('BEGIN PROCESS\nactivity\n',encoding='utf-8')
        with patch('monitoring_service.time.monotonic') as clock, patch.object(monitor,'application_waiting') as waiting, patch.object(monitor,'scan_once') as scan:
            waiting.return_value=False
            clock.return_value=0;monitor.watch_tick()
            clock.return_value=50;monitor.watch_tick();scan.assert_not_called()
            waiting.return_value=True
            clock.return_value=51;monitor.watch_tick();scan.assert_not_called()
            clock.return_value=60;monitor.watch_tick();scan.assert_not_called()
            clock.return_value=61;monitor.watch_tick();scan.assert_called_once_with({'Monitor Test'})
            clock.return_value=100;monitor.watch_tick();self.assertEqual(scan.call_count,1)

    def test_finished_run_is_scanned_immediately_once(self):
        monitor=self.store.monitor
        self.file.write_text('BEGIN PROCESS\nactivity\nEND PROCESS\n',encoding='utf-8')
        state={'value':'waiting'}
        with patch('monitoring_service.time.monotonic') as clock, \
             patch.object(monitor,'application_run_state',side_effect=lambda name:state['value']), \
             patch.object(monitor,'application_waiting',side_effect=lambda name:state['value']=='waiting'), \
             patch.object(monitor,'scan_once') as scan:
            clock.return_value=0;monitor.watch_tick();scan.assert_not_called()  # first sighting is not a finished run
            state['value']='running'
            with self.file.open('a') as file:file.write('BEGIN PROCESS\norder\n')
            clock.return_value=2;monitor.watch_tick();scan.assert_not_called()
            with self.file.open('a') as file:file.write('END PROCESS\n')
            state['value']='waiting'
            clock.return_value=4;monitor.watch_tick();scan.assert_called_once_with({'Monitor Test'})
            # No second scan once the quiet period passes: the run's output was already covered.
            clock.return_value=60;monitor.watch_tick();self.assertEqual(scan.call_count,1)
            state['value']='running';clock.return_value=62;monitor.watch_tick()
            state['value']='waiting';clock.return_value=64;monitor.watch_tick();self.assertEqual(scan.call_count,2)

    def test_status_shows_scanning_from_run_end_until_its_scan_finishes(self):
        monitor=self.store.monitor
        monitor.change_driven=True
        self.file.write_text('BEGIN PROCESS\nactivity\nEND PROCESS\n',encoding='utf-8')
        state={'value':'running'}
        scanning_flags=[]
        flag=lambda:next(row['scanning'] for row in monitor.status()['applications'] if row['name']=='Monitor Test')
        with patch.object(monitor,'application_run_state',side_effect=lambda name:state['value']), \
             patch.object(monitor,'application_waiting',side_effect=lambda name:state['value']=='waiting'), \
             patch.object(monitor,'scan_once',side_effect=lambda names:scanning_flags.append(flag())):
            monitor.watch_tick();self.assertFalse(flag())  # running, not scanning
            state['value']='waiting'
            self.assertTrue(flag())  # run just ended; the watcher hasn't picked it up yet
            monitor.watch_tick()
            self.assertEqual(scanning_flags,[True])  # still Scanning while its scan runs
            self.assertFalse(flag())  # cleared once the scan finished

    def test_queued_manual_scan_shows_as_scanning_while_paused(self):
        monitor=self.store.monitor
        monitor.change_driven=False
        flag=lambda:next(row['scanning'] for row in monitor.status()['applications'] if row['name']=='Monitor Test')
        self.assertFalse(flag())
        monitor.request_scan({'application':'Monitor Test'})  # what Scan, or Run/Restart's post-run step, does
        self.assertTrue(flag())
        with patch.object(monitor,'scan_once'), patch.object(monitor.wake,'wait',side_effect=lambda timeout:monitor.stop_event.set()):
            monitor._change_loop()  # one pass dequeues and scans it
        self.assertFalse(flag())

    def test_manual_run_leaves_the_post_run_scan_to_automatic_scanning(self):
        monitor=self.store.monitor
        monitor.change_driven=True
        with patch('monitoring_service.threading.Thread') as thread:
            monitor.scan_after_run('Monitor Test')
        thread.assert_not_called()

    def test_status_identifies_only_the_application_currently_scanning(self):
        self.file.write_text('BEGIN PROCESS\nactivity\nEND PROCESS\n',encoding='utf-8')
        observed=[]
        def during_scan(*args):
            rows=self.store.monitor.status()['applications']
            observed.append([row['name'] for row in rows if row['scanning']])
        with patch.object(self.store.home_errors,'update',side_effect=during_scan):
            self.store.monitor.scan_once({'Monitor Test'})
        self.assertEqual(observed,[['Monitor Test']])
        self.assertFalse(any(row['scanning'] for row in self.store.monitor.status()['applications']))

    def test_metadata_watch_never_opens_source_contents(self):
        self.file.write_text('activity\n',encoding='utf-8')
        original=Path.open
        def guarded(path,*args,**kwargs):
            if path.suffix.lower()=='.log':
                raise AssertionError('Metadata watcher opened a log')
            return original(path,*args,**kwargs)
        with patch('monitoring_service.time.monotonic',return_value=0), patch.object(Path,'open',guarded), patch.object(self.store.monitor,'scan_once'):
            self.store.monitor.watch_tick()
        self.assertEqual(self.store.monitor.watch_state['Monitor Test']['signature'][3],self.file.stat().st_size)

    def test_settings_pause_resume_persist_and_resume_waits_for_quiet_period(self):
        monitor=self.store.monitor
        with self.assertRaises(ValueError):monitor.configure_scanning({'action':'invalid'})
        monitor.configure_scanning({'action':'resume'})
        self.assertEqual(monitor.status()['automatic_mode'],'changes')
        self.assertTrue(monitor.wake.is_set())
        monitor.configure_scanning({'action':'pause'})
        self.assertEqual(monitor.status()['automatic_mode'],'paused')
        self.assertIsNone(monitor.next_scan_at)
        restored=WatchStore(self.root).monitor
        restored.restore_settings()
        self.assertEqual(restored.status()['automatic_mode'],'paused')
        monitor.configure_scanning({'action':'resume'})
        restored=WatchStore(self.root).monitor
        restored.restore_settings()
        self.assertEqual(restored.status()['automatic_mode'],'changes')
        self.assertEqual(restored.quiet_seconds,1)  # 1-second quiet period is the default
        monitor.configure_scanning({'action':'pause'})
        monitor.request_scan()
        self.assertTrue(monitor.queued)
        self.assertEqual(monitor.status()['automatic_mode'],'paused')
