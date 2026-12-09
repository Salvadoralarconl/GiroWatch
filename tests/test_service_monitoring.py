"""Services monitoring with fictional logs in temporary folders (no real logs or services)."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

import service_logs as logs
from service_monitoring import ServiceMonitor, BoundedWorkers, DriveTimeout, read_webmonitor
from service_profiles import validate_service_profile, discover


class Clock:
    def __init__(self, value=None):
        self.value = value or time.time()

    def __call__(self):
        return self.value


def log4j(stamp, level, message):
    return f'2026-10-29 {stamp},000 {level} [http-nio-1-exec-1][Fake] {message}\n'


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='girowatch-services-')
        self.root = Path(self.temp.name)
        self.logs = self.root / 'logs'
        self.logs.mkdir()
        self.clock = Clock()
        self.monitor = self.make_monitor()

    def tearDown(self):
        self.monitor.stop()
        self.temp.cleanup()

    def make_monitor(self, **settings):
        monitor = ServiceMonitor(self.root, clock=self.clock, settings={'webmonitor_path': '', **settings})
        monitor.FLUSH_SECONDS = 0
        return monitor

    def write(self, relative, text, mode='a'):
        path = self.logs / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, mode + 'b') as handle:
            handle.write(text.encode('utf-8') if isinstance(text, str) else text)
        return path

    def add(self, **overrides):
        profile = {'name': 'Fake Agent', 'root': str(self.logs), 'files': [{'folder': '', 'selection': 'fixed', 'name': 'Agent.log'}],
                   'format': 'log4j', 'rules': [], 'level_rules': True, **overrides}
        return self.monitor.save_profile({'action': 'save', 'profile': profile})['profile']

    def scan(self, profile=None):
        self.monitor.scan_once({profile['id']} if profile else None)
        return self.monitor.details(profile['id']) if profile else None


class ParsingTests(unittest.TestCase):
    def cursor(self):
        stat = os.stat(__file__)
        return logs.new_cursor('x.log', stat, 0, reason='test')

    def test_stack_trace_split_across_reads_is_one_entry(self):
        cursor = self.cursor()
        first = logs.consume(cursor, log4j('10:00:00', 'ERROR', 'Failed').encode() + b'java.io.IOException: boom\n\tat a.b(C.java:1)\n', 'log4j')
        self.assertEqual(first, [])
        second = logs.consume(cursor, b'\tat d.e(F.java:2)\n' + log4j('10:00:01', 'INFO', 'next').encode(), 'log4j')
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]['level'], 'ERROR')
        self.assertEqual(len(second[0]['lines']), 4)

    def test_partial_line_and_split_utf8_wait_for_newline(self):
        cursor = self.cursor()
        text = log4j('10:00:00', 'WARN', 'Ñandú café').encode('utf-8')
        cut = text.index('ú'.encode()) + 1
        self.assertEqual(logs.consume(cursor, text[:cut], 'log4j'), [])
        logs.consume(cursor, text[cut:] + log4j('10:00:01', 'INFO', 'x').encode(), 'log4j')
        events = logs.flush_pending(cursor)
        self.assertEqual(cursor['offset'], len(text) + len(log4j('10:00:01', 'INFO', 'x').encode()))
        self.assertIn('x', events[0]['lines'][0])

    def test_oversized_line_and_entry_are_bounded_and_marked(self):
        cursor = self.cursor()
        logs.consume(cursor, b'2026-10-29 10:00:00,000 ERROR [t][L] ' + b'a' * (logs.MAX_LINE_BYTES + 50), 'log4j')
        logs.consume(cursor, b'b' * 100 + b'\n' + log4j('10:00:01', 'INFO', 'after').encode(), 'log4j')
        pending = logs.flush_pending(cursor)[0]
        self.assertIn('after', pending['lines'][0])
        cursor = self.cursor()
        trace = log4j('10:00:00', 'ERROR', 'big') + '\tat x\n' * (logs.MAX_EVENT_LINES + 20)
        events = logs.consume(cursor, trace.encode(), 'log4j', final=True)
        self.assertTrue(events[0]['truncated'])
        self.assertIn('[entry truncated]', logs.event_text(events[0]))

    def test_presets_find_entry_starts(self):
        samples = {'dotted': '2026.10.29  13:13:51  Process-G1  begin process file',
                   'us_time': '10/29/2026 9:31:38 AM [Order Approval] Corrected amount',
                   'errstop': 'ErrStop - 10/28/2026 04:16:07 PM User: X "Could not get file, BtrErr: 84"',
                   'quoted': '"10/29/2026  13:13:38  Generated item"'}
        for preset, line in samples.items():
            self.assertIsNotNone(logs.entry_start(line, preset), preset)
        self.assertEqual(logs.entry_start(samples['errstop'], 'errstop')[1], 'ERROR')

    def test_redaction_covers_credentials_tokens_and_phones(self):
        text = ('Executing Login, userName: DEMO password: Secret123 Payer Ip Adress:1.2.3.4 '
                'Authorization: Bearer abc.def.ghi "token":"202G634364T8U4323LGH4421E348034413B6QIQK" '
                'JSESSIONID=ABCDEF123456 "phone_number":"2675550100" mobile 7865550100 '
                '"challenge":"ew88sFZaAVKrLNMd9ZgYO3ZxPc7p_HP6FlSt8aG94xQ"')
        redacted = logs.redact(text)
        for secret in ('Secret123', 'abc.def.ghi', '202G634364T8', 'ABCDEF123456', '2675550100', '7865550100', 'ew88sFZa'):
            self.assertNotIn(secret, redacted)
        self.assertIn('userName: DEMO', redacted)

    def test_signature_keeps_error_codes_and_masks_identifiers(self):
        a = logs.signature('User: AAA "Could not get the file, BtrErr: 84" order 20000505003002695C00')
        b = logs.signature('User: BBB "Could not get the file, BtrErr: 84" order 20000505003005635C00')
        c = logs.signature('User: AAA "Could not get the file, BtrErr: 3" order 20000505003002695C00')
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class MonitorTests(ServiceTestCase):
    def test_first_scan_reads_bounded_tail_and_reports_coverage(self):
        self.monitor.INITIAL_TAIL = 2000
        self.write('Agent.log', ''.join(log4j(f'09:{i // 60:02d}:{i % 60:02d}', 'INFO', f'line {i}') for i in range(200)))
        profile = self.add()
        details = self.scan(profile)
        coverage = details['sources'][0]['coverage']
        self.assertTrue(coverage['partial'])
        self.assertGreater(coverage['start_offset'], 0)
        self.assertIn('256 KB', coverage['reason'])
        self.assertEqual(details['service']['condition']['state'], 'readable')

    def test_web_service_colour_follows_only_the_newest_run(self):
        from datetime import datetime
        day = datetime.fromtimestamp(self.clock()).strftime('%Y-%m-%d')
        line = lambda stamp, level, message: f'{day} {stamp}.000 {level}  [http-nio-8092-exec-1] - {message}\n'
        self.write('user.log', line('09:00:00', 'INFO', 'Executing Login, userName: TEST') +
                   line('09:00:01', 'ERROR', 'Names verification failed (301) - order: 1') +
                   line('09:00:02', 'INFO', 'TEST Executing Logout'))
        profile = self.add(name='TEST - Web service', category='webservices',
                           files=[{'folder': '', 'selection': 'fixed', 'name': 'user.log'}])
        self.assertEqual(profile['run_start'], 'Executing Login')
        alert = self.scan(profile)['service']['alert']
        self.assertEqual((alert['window'], alert['errors']), ('newest run', 1))
        # View log on a finding shows the whole file with the finding's line marked.
        finding = self.monitor.details(profile['id'])['findings'][0]
        view = self.monitor.log_context(profile['id'], finding['id'])
        self.assertEqual(len(view['lines']), 3)
        self.assertEqual([index for index, row in enumerate(view['lines']) if row['target']], [1])
        self.assertFalse(view['truncated_before'] or view['truncated_after'])
        # A quiet scan keeps the newest run's error; it is not just the latest scan.
        self.assertEqual(self.scan(profile)['service']['alert']['errors'], 1)
        # The next run without errors turns it green, while the finding stays listed for today.
        self.write('user.log', line('09:10:00', 'INFO', 'Executing Login, userName: TEST') + line('09:10:01', 'INFO', 'TEST Executing Logout'))
        details = self.scan(profile)
        self.assertEqual(details['service']['alert']['errors'], 0)
        self.assertEqual(len(details['findings']), 1)
        # A warning in the newest run counts as a warning, and Resolved errors stop counting.
        self.write('user.log', line('09:20:00', 'INFO', 'Executing Login, userName: TEST') + line('09:20:01', 'WARN', 'Slow payer') +
                   line('09:20:02', 'ERROR', 'Names verification failed (301) - order: 2'))
        alert = self.scan(profile)['service']['alert']
        self.assertEqual((alert['errors'], alert['warnings']), (1, 1))
        error = next(item for item in self.monitor.details(profile['id'])['findings'] if 'order: 2' in item['excerpt'])
        self.monitor.set_finding_status({'id': error['id'], 'status': 'Resolved'})
        self.assertEqual(self.monitor.details(profile['id'])['service']['alert']['errors'], 0)

    def test_log_from_actions_shows_the_whole_file_and_cuts_only_very_large_ones(self):
        self.write('Agent.log', ''.join(log4j(f'09:{i // 60 % 60:02d}:{i % 60:02d}', 'INFO', f'line {i}') for i in range(3000)))
        profile = self.add()
        source = self.scan(profile)['sources'][0]['id']
        result = self.monitor.log_context(profile['id'], source_id=source)
        self.assertEqual(len(result['lines']), 3000)
        self.assertIn('line 0', result['lines'][0]['text'])
        self.assertIn('line 2999', result['lines'][-1]['text'])
        self.assertFalse(result['truncated_before'])
        self.monitor.FULL_LOG_BYTES = 4096
        result = self.monitor.log_context(profile['id'], source_id=source)
        self.assertTrue(result['truncated_before'])
        self.assertIn('line 2999', result['lines'][-1]['text'])
        self.assertLess(len(result['lines']), 100)

    def test_first_scan_does_not_raise_entries_older_than_backfill_window(self):
        self.write('Agent.log', '2026-01-02 10:00:00,000 ERROR [t][L] Months old\n' + log4j('10:00:00', 'ERROR', 'Today') +
                   log4j('10:00:01', 'INFO', 'x'))
        profile = self.add()
        findings = self.scan(profile)['findings']
        self.assertEqual([item['message'] for item in findings], ['[Fake] Today'])

    def test_incremental_reads_count_once_and_survive_restart(self):
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'Database timeout code 504'))
        profile = self.add()
        self.scan(profile)
        self.write('Agent.log', log4j('10:00:05', 'ERROR', 'Database timeout code 504') + log4j('10:00:06', 'INFO', 'ok'))
        details = self.scan(profile)
        self.assertEqual(len(details['findings']), 1)
        self.assertEqual(details['findings'][0]['count'], 2)
        restarted = self.make_monitor()
        restarted.scan_once({profile['id']})
        restarted.scan_once({profile['id']})
        self.assertEqual(restarted.details(profile['id'])['findings'][0]['count'], 2)
        saved = (self.root / 'web_data' / 'service_monitoring.json').read_text(encoding='utf-8')
        self.assertNotIn('"buffer": "', saved.replace('"buffer": ""', ''))

    def test_colour_window_counts_only_the_latest_scan(self):
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'boom') + log4j('10:00:01', 'INFO', 'x'))
        profile = self.add()
        self.assertEqual(self.scan(profile)['service']['last_window']['errors'], 1)
        self.write('Agent.log', log4j('10:01:00', 'INFO', 'all good'))
        details = self.scan(profile)
        self.assertEqual(details['service']['last_window']['errors'], 0)
        self.assertEqual(details['service']['findings']['errors'], 1)  # still listed as a finding

    def test_alert_window_keeps_red_for_recent_errors_until_resolved(self):
        from datetime import datetime
        self.clock.value = datetime(2026, 10, 29, 12, 0).timestamp()
        self.monitor = self.make_monitor()
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'boom') + log4j('10:00:01', 'INFO', 'x'))
        profile = self.add(alert_minutes=1440)
        self.scan(profile)
        self.write('Agent.log', log4j('11:59:00', 'INFO', 'quiet'))
        details = self.scan(profile)
        self.assertEqual(details['service']['last_window']['errors'], 0)
        self.assertEqual(details['service']['alert'], {'errors': 1, 'window': 'last 24 hours'})
        self.monitor.set_finding_status({'id': details['findings'][0]['id'], 'status': 'Resolved'})
        self.assertEqual(self.monitor.details(profile['id'])['service']['alert']['errors'], 0)
        self.clock.value += 25 * 3600
        profile = self.monitor.profile(profile['id'])
        profile['alert_minutes'] = 0
        self.monitor.save_profile({'action': 'save', 'profile': profile})
        self.assertEqual(self.monitor.details(profile['id'])['service']['alert']['window'], 'latest scan')

    def test_today_window_counts_errors_since_midnight_only(self):
        from datetime import datetime
        self.clock.value = datetime(2026, 10, 29, 12, 0).timestamp()
        self.monitor = self.make_monitor()
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'boom') + log4j('10:00:01', 'INFO', 'x'))
        profile = self.add(alert_minutes=-1)
        self.scan(profile)
        self.write('Agent.log', log4j('11:59:00', 'INFO', 'quiet'))
        details = self.scan(profile)
        self.assertEqual(details['service']['alert'], {'errors': 1, 'window': 'day so far (since 12:00 AM)'})
        self.clock.value = datetime(2026, 10, 30, 0, 5).timestamp()  # yesterday's error no longer counts
        self.assertEqual(self.monitor.details(profile['id'])['service']['alert']['errors'], 0)

    def test_resolved_finding_reopens_with_history(self):
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'Queue failed'))
        profile = self.add()
        finding = self.scan(profile)['findings'][0]
        self.monitor.set_finding_status({'id': finding['id'], 'status': 'Resolved'})
        self.write('Agent.log', log4j('10:01:00', 'ERROR', 'Queue failed') + log4j('10:01:01', 'INFO', 'x'))
        reopened = self.scan(profile)['findings'][0]
        self.assertEqual(reopened['status'], 'Active')
        self.assertEqual([item['status'] for item in reopened['history']][-2:], ['Resolved', 'Active'])

    def test_ignore_rule_silences_level_finding_and_explicit_rule_wins(self):
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'Names verification failed') +
                   log4j('10:00:01', 'ERROR', 'BtrErr: 84 while saving') + log4j('10:00:02', 'INFO', 'x'))
        profile = self.add(rules=[{'match': 'Names verification failed', 'severity': 'Ignore'},
                                  {'match': 'BtrErr', 'severity': 'Warning', 'message': 'Btrieve error'}])
        findings = self.scan(profile)['findings']
        self.assertEqual([(item['severity'], item['message']) for item in findings], [('Warning', 'Btrieve error')])

    def test_threshold_counts_across_scans_and_restarts(self):
        profile = self.add(level_rules=False, rules=[{'match': 'timeout', 'severity': 'Critical', 'message': 'Timeouts',
                                                      'threshold': {'count': 3, 'minutes': 10}}])
        for second in range(2):
            self.write('Agent.log', log4j(f'10:00:0{second}', 'ERROR', 'timeout'))
        self.write('Agent.log', log4j('10:00:09', 'INFO', 'x'))
        self.assertEqual(self.scan(profile)['findings'], [])
        restarted = self.make_monitor()
        self.write('Agent.log', log4j('10:00:10', 'ERROR', 'timeout') + log4j('10:00:11', 'INFO', 'x'))
        restarted.scan_once({profile['id']})
        findings = restarted.details(profile['id'])['findings']
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]['count'], 3)

    def test_multiple_sources_stay_distinct(self):
        for payer in ('PAYERA', 'PAYERB'):
            self.write(f'{payer}/{payer}-2026-10-29.log', log4j('10:00:00', 'ERROR', 'Names verification failed') + log4j('10:00:01', 'INFO', 'x'))
        self.write('payer-2026-10-29.log', log4j('10:00:00', 'INFO', 'root ok'))
        profile = self.add(name='Fake WebServ', files=[{'folder': '', 'selection': 'dated', 'name': 'payer-{date}.log'},
                                                       {'folder': '*', 'selection': 'dated', 'name': '{folder}-{date}.log'}])
        details = self.scan(profile)
        self.assertEqual(sorted(item['label'] for item in details['sources'])[:2], ['PAYERA', 'PAYERB'])
        self.assertEqual(sorted(item['source'] for item in details['findings']), ['PAYERA', 'PAYERB'])
        context = self.monitor.log_context(profile['id'], details['findings'][0]['id'])
        self.assertTrue(any(line['target'] for line in context['lines']))

    def test_fixed_file_rotation_reads_rest_of_renamed_file(self):
        self.write('Agent.log', log4j('23:59:00', 'INFO', 'start'))
        profile = self.add()
        self.scan(profile)
        self.write('Agent.log', log4j('23:59:58', 'ERROR', 'Written just before midnight') + log4j('23:59:59', 'INFO', 'x'))
        os.replace(self.logs / 'Agent.log', self.logs / 'app-20261029.log')
        self.write('Agent.log', log4j('00:00:01', 'ERROR', 'After midnight') + log4j('00:00:02', 'INFO', 'x'))
        details = self.scan(profile)
        messages = sorted(item['message'] for item in details['findings'])
        self.assertEqual(len(messages), 2, details)
        self.assertEqual(details['sources'][0]['gaps'], [])

    def test_dot_one_rotation_and_truncation_report_gaps_only_when_content_is_lost(self):
        self.write('FAX.LOG', log4j('10:00:00', 'INFO', 'a'))
        profile = self.add(name='Fax', files=[{'folder': '', 'selection': 'fixed', 'name': 'FAX.LOG'}])
        self.scan(profile)
        self.write('FAX.LOG', log4j('10:00:01', 'ERROR', 'before rotate') + log4j('10:00:02', 'INFO', 'x'))
        os.replace(self.logs / 'FAX.LOG', self.logs / 'FAX.LOG.1')
        self.write('FAX.LOG', log4j('10:00:03', 'INFO', 'new'))
        details = self.scan(profile)
        self.assertEqual(len(details['findings']), 1)
        # Truncation after unread growth loses those bytes: that is a gap.
        self.write('FAX.LOG', log4j('10:00:04', 'INFO', 'grow' * 50))
        self.monitor.SCAN_BYTES = 10
        self.scan(profile)
        self.monitor.SCAN_BYTES = 16 * 1024 * 1024
        self.write('FAX.LOG', log4j('10:00:05', 'INFO', 'restart'), mode='w')
        details = self.scan(profile)
        self.assertTrue(any('rotated, truncated or replaced' in gap['reason'] for gap in details['sources'][0]['gaps']))

    def test_dated_handoff_finishes_previous_day_and_late_writes(self):
        self.write('svc-2026-10-28.log', log4j('23:00:00', 'INFO', 'old day'))
        profile = self.add(name='Dated', files=[{'folder': '', 'selection': 'dated', 'name': 'svc-{date}.log'}])
        self.scan(profile)
        self.write('svc-2026-10-28.log', log4j('23:59:59', 'ERROR', 'late write') + log4j('23:59:59', 'INFO', 'x'))
        self.write('svc-2026-10-29.log', log4j('00:00:01', 'ERROR', 'new day') + log4j('00:00:02', 'INFO', 'x'))
        details = self.scan(profile)
        self.assertEqual(sorted(item['message'].split('] ')[-1] for item in details['findings']), ['late write', 'new day'])
        self.assertEqual(details['sources'][0]['active_file'], 'svc-2026-10-29.log')

    def test_budget_and_fair_catch_up(self):
        for name in ('A', 'B', 'C'):
            self.write(f'{name}/{name}.log', ''.join(log4j('10:00:00', 'INFO', f'{name} {i:04d} ' + 'x' * 80) for i in range(300)))
        profile = self.add(name='Busy', files=[{'folder': '*', 'selection': 'fixed', 'name': '{folder}.log'}])
        self.monitor.INITIAL_TAIL = 10 ** 9
        self.monitor.SLICE_BYTES = 4000
        self.monitor.SCAN_BYTES = 9000
        details = self.scan(profile)
        read = [item['files'][0]['offset'] for item in details['sources']]
        self.assertTrue(all(offset > 0 for offset in read), read)
        self.assertEqual(details['service']['condition']['state'], 'catching_up')
        for _ in range(20):
            details = self.scan(profile)
        self.assertEqual(details['service']['condition']['state'], 'readable')

    def test_locked_file_keeps_cursor_and_unavailable_folder_keeps_findings(self):
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'boom') + log4j('10:00:01', 'INFO', 'x'))
        profile = self.add()
        self.scan(profile)
        self.write('Agent.log', log4j('10:00:02', 'INFO', 'more'))
        original = logs.read_range

        def locked(*args, **kwargs):
            raise logs.LockedError(13, 'The file is locked by another program', 'Agent.log')
        try:
            logs.read_range = locked
            details = self.scan(profile)
        finally:
            logs.read_range = original
        self.assertEqual(details['service']['condition']['state'], 'locked')
        self.assertEqual(len(details['findings']), 1)
        os.replace(self.logs, self.root / 'moved')
        details = self.scan(profile)
        self.assertEqual(details['service']['condition']['state'], 'unavailable')
        self.assertEqual(details['service']['availability']['label'], 'Not checked')
        self.assertEqual(len(details['findings']), 1)
        self.assertIsNotNone(details['service']['last_success_at'])

    def test_named_file_is_exact_and_missing_file_is_unavailable_until_it_returns(self):
        dotted = lambda second, text: f'2026.10.29  10:00:{second:02d}  Process-G1  {text}\n'
        self.write('IncomingJobDistProcess.log', dotted(0, 'begin process file'))
        self.write('IncomingJobDistProcessBkp.log', dotted(1, 'backup copy') * 50)
        profile = self.add(name='IncomingJobDistProcess', category='operations', format='dotted',
                           files=[{'folder': '', 'selection': 'fixed', 'name': 'IncomingJobDistProcess.log'}],
                           rules=[{'match': 'failed', 'severity': 'Critical'}])
        details = self.scan(profile)
        self.assertEqual(details['sources'][0]['active_file'], 'IncomingJobDistProcess.log')
        self.assertEqual(details['sources'][0]['active_path'], str(self.logs / 'IncomingJobDistProcess.log'))
        self.write('IncomingJobDistProcess.log', dotted(2, 'job failed') + dotted(3, 'next'))
        self.assertEqual(len(self.scan(profile)['findings']), 1)
        os.replace(self.logs / 'IncomingJobDistProcess.log', self.root / 'away.log')
        details = self.scan(profile)
        self.assertEqual(details['service']['condition']['state'], 'unavailable')
        self.assertIn('File not found', details['sources'][0]['condition']['detail'])
        self.assertEqual(len(details['findings']), 1)
        self.assertEqual(len(details['sources'][0]['files']), 1)  # scan progress kept
        os.replace(self.root / 'away.log', self.logs / 'IncomingJobDistProcess.log')
        self.write('IncomingJobDistProcess.log', dotted(4, 'still running'))
        details = self.scan(profile)
        self.assertEqual(details['service']['condition']['state'], 'readable')
        self.assertEqual(details['findings'][0]['count'], 1)
        self.assertEqual(details['service']['category'], 'operations')

    def test_levelless_log_without_rules_shows_rules_needed_and_refs_are_kept(self):
        dotted = lambda second, text: f'2026.10.29  10:00:{second:02d}  Process-G1  {text}\n'
        self.write('Incoming.log', dotted(0, 'Bar code incomplete, doc type is missing - file name:US6456238.jpg'))
        profile = self.add(name='Incoming', format='dotted', category='operations',
                           files=[{'folder': '', 'selection': 'fixed', 'name': 'Incoming.log'}])
        self.assertEqual(self.scan(profile)['service']['findings']['label'], 'Rules needed')
        profile['rules'] = [{'match': 'Bar code incomplete', 'severity': 'Warning', 'message': 'Document needs manual review'}]
        self.monitor.save_profile({'action': 'save', 'profile': profile})
        self.write('Incoming.log', dotted(1, 'Bar code incomplete, doc type is missing - file name:US6456239.jpg') +
                   dotted(2, 'Bar code incomplete, doc type is missing - file name:US6456240.jpg') + dotted(3, 'next'))
        details = self.scan(profile)
        self.assertEqual(len(details['findings']), 1)
        self.assertEqual(details['findings'][0]['count'], 2)
        self.assertEqual(details['findings'][0]['refs'], ['US6456239.jpg', 'US6456240.jpg'])
        self.assertEqual(details['service']['findings']['label'], '1 warning')

    def test_expected_document_messages_are_ignored_but_real_errors_still_raise(self):
        from datetime import datetime
        self.clock.value = datetime(2026, 10, 29, 12, 0).timestamp()
        self.monitor = self.make_monitor()
        dotted = lambda second, text: f'2026.10.29  10:00:{second:02d}  Process-G1  {text}\n'
        expected = ['Bar code incomplete, doc type is missing', 'Application cannot identify this image',
                    'Application cannot handle barcode on read file']
        rules = [{'match': text, 'severity': 'Ignore', 'message': ''} for text in expected] + [
            {'match': 'status was changed to fail', 'severity': 'Critical', 'message': 'Job marked failed'},
            {'match': 'SQLException', 'severity': 'Critical', 'message': 'SQL failure'}]
        self.write('Incoming.log', dotted(0, 'begin process file US1.jpg') +
                   ''.join(dotted(index + 1, f'{text} - file name:US1.jpg') for index, text in enumerate(expected)) +
                   dotted(5, 'job complete US1.jpg') + dotted(6, 'next'))
        profile = self.add(name='Incoming', format='dotted', category='operations', rules=rules, alert_minutes=-1,
                           files=[{'folder': '', 'selection': 'fixed', 'name': 'Incoming.log'}])
        details = self.scan(profile)
        self.assertEqual(details['findings'], [])
        self.assertEqual(details['service']['alert']['errors'], 0)
        self.assertEqual(details['service']['findings']['label'], 'No matching errors in scanned entries')
        # An independent failure in the same job is still reported, even beside an expected message.
        self.write('Incoming.log', dotted(7, 'Bar code incomplete, doc type is missing - file name:US2.jpg') +
                   dotted(8, 'java.sql.SQLException: connection refused') +
                   dotted(9, 'job US2.jpg status was changed to fail') + dotted(10, 'next'))
        details = self.scan(profile)
        self.assertEqual(sorted(item['message'] for item in details['findings']), ['Job marked failed', 'SQL failure'])
        self.assertEqual(details['service']['alert']['errors'], 2)
        self.assertIn('Bar code incomplete', (self.logs / 'Incoming.log').read_text(encoding='utf-8'))  # log untouched

    def test_error_only_log_preset_raises_each_entry(self):
        self.write('OdMgrSrv_ERRORS.LOG', '10/29/2026 10:00:00,ORDMGR: Something went wrong\n10/29/2026 10:00:01, Order: 123 failed\n')
        profile = self.add(name='OdMgrSrv', format='us_24h_errors', category='operations',
                           files=[{'folder': '', 'selection': 'fixed', 'name': 'OdMgrSrv_ERRORS.LOG'}])
        self.assertEqual(len(self.scan(profile)['findings']), 2)

    def test_discovery_does_not_enable_or_save(self):
        self.write('AgentService/AgentService.log', log4j('10:00:00', 'INFO', 'x'))
        self.write('AgentService/app-20261028.log', log4j('10:00:00', 'INFO', 'x'))
        self.write('Signature/signature-2026-10-29.log', log4j('10:00:00', 'INFO', 'x'))
        self.write('FAXJOBPROCESS.LOG', '2026-10-29 13:14:13,865 INFO -> PRFAX - PROCESS - Running\n')
        self.write('FAXJOBPROCESS.LOG.1', 'old\n')
        self.write('ACCTING.LOG', 'ErrStop - 10/28/2026 04:16:07 PM User: X "BtrErr: 84"\n')
        result = self.monitor.discover({'root': str(self.logs)})
        names = {item['profile']['name']: item for item in result['candidates']}
        self.assertEqual(names['AgentService']['profile']['files'], [{'folder': '', 'selection': 'fixed', 'name': 'AgentService.log'}])
        self.assertEqual(names['Signature']['profile']['files'][0]['name'], 'signature-{date}.log')
        self.assertEqual(names['Signature']['profile']['webmonitor'], 'Signature')
        self.assertEqual(names['FAXJOBPROCESS']['profile']['format'], 'log4j')
        self.assertEqual(names['ACCTING']['profile']['format'], 'errstop')
        self.assertTrue(names['AgentService']['recommended'])
        self.assertEqual(self.monitor.profiles(), [])
        self.monitor.add_candidates({'profiles': [names['ACCTING']['profile']]})
        self.assertEqual([item['name'] for item in self.monitor.profiles()], ['ACCTING'])


class AvailabilityTests(ServiceTestCase):
    def webmonitor(self, lines):
        folder = self.root / 'WEBMONITOR' / 'THURSDAY'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / '20261029.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        return self.root / 'WEBMONITOR'

    def test_mapping_freshness_and_missing_mapping(self):
        path = self.webmonitor(['10/29/2026 12:49:58 PM Signature status change \t-    OK    -\t [VS: 200]',
                                '10/29/2026 01:01:22 PM EPayer status change \t-  ERROR   -\t [VS: 408]',
                                '10/29/2026 01:02:00 PM Restarting app service: tomcat.service on server 10.0.0.1'])
        from datetime import datetime
        self.clock.value = datetime(2026, 10, 29, 13, 30).timestamp()
        self.monitor = self.make_monitor(webmonitor_path=str(path))
        self.write('Agent.log', log4j('10:00:00', 'INFO', 'x'))
        signature = self.add(name='Signature', webmonitor='Signature')
        epayer = self.add(name='Epayer', webmonitor='epayer')
        unmapped = self.add(name='Agent', webmonitor='')
        self.monitor.scan_once()
        rows = {row['name']: row['availability'] for row in self.monitor.status()['services']}
        self.assertEqual(rows['Signature']['label'], 'WEBMONITOR reports OK')
        self.assertEqual(rows['Signature']['reported_at'], '2026-10-29T12:49:58')
        self.assertEqual(rows['Epayer']['label'], 'WEBMONITOR reports ERROR')
        self.assertEqual(rows['Agent']['label'], 'Not checked')
        self.clock.value += 7 * 3600
        rows = {row['name']: row['availability'] for row in self.monitor.status()['services']}
        self.assertEqual(rows['Signature']['label'], 'Stale')
        self.assertIn('reported_at', rows['Signature'])
        # Availability never comes from the log itself.
        self.assertEqual(rows['Agent']['state'], 'not_checked')


class WorkerTests(unittest.TestCase):
    def test_hung_calls_are_bounded_and_overlaps_rejected(self):
        workers = BoundedWorkers(limit=2)
        release = threading.Event()
        for index in range(2):
            with self.assertRaises(DriveTimeout):
                workers.call(release.wait, timeout=0.05, key=('source', index))
        started = time.monotonic()
        with self.assertRaises(DriveTimeout):
            workers.call(lambda: 1, timeout=5)
        self.assertLess(time.monotonic() - started, 1)
        self.assertTrue(workers.busy(('source', 0)))
        release.set()
        time.sleep(0.2)
        self.assertEqual(workers.call(lambda: 7, timeout=1), 7)


class PayerIsolationTests(ServiceTestCase):
    def test_services_never_touch_payer_files(self):
        payer_files = ['folder_profiles.json', 'error_profiles.json', 'girosol_profiles.json',
                       'web_data/monitoring.json', 'web_data/home_errors.json', 'web_data/monitoring_settings.json']
        for name in payer_files:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text('{"sentinel": true}', encoding='utf-8')
        self.write('Agent.log', log4j('10:00:00', 'ERROR', 'boom') + log4j('10:00:01', 'INFO', 'x'))
        profile = self.add()
        self.scan(profile)
        self.monitor.configure({'automatic': True, 'poll_seconds': 60})
        for name in payer_files:
            self.assertEqual(json.loads((self.root / name).read_text(encoding='utf-8')), {'sentinel': True})


class ProfileValidationTests(unittest.TestCase):
    def test_rejects_paths_outside_root_and_bad_patterns(self):
        base = {'name': 'X', 'root': 'C:\\logs' if os.name == 'nt' else '/logs', 'format': 'log4j'}
        with self.assertRaises(ValueError):
            validate_service_profile({**base, 'files': [{'folder': '..', 'selection': 'fixed', 'name': 'a.log'}]})
        with self.assertRaises(ValueError):
            validate_service_profile({**base, 'files': [{'folder': '', 'selection': 'dated', 'name': 'a.log'}]})
        profile = validate_service_profile({**base, 'files': [{'folder': '*', 'selection': 'dated', 'name': '{folder}-{date}.log'}]})
        self.assertTrue(profile['id'].startswith('svc-'))
        self.assertEqual((profile['category'], profile['group']), ('systems', 'Service'))

    def test_category_boxes_and_systems_labels(self):
        base = {'name': 'X', 'root': 'C:\\logs' if os.name == 'nt' else '/logs', 'format': 'log4j',
                'files': [{'folder': '', 'selection': 'fixed', 'name': 'a.log'}]}
        self.assertEqual(validate_service_profile({**base, 'category': 'systems', 'group': 'Office'})['group'], 'Office')
        self.assertEqual(validate_service_profile({**base, 'category': 'agencies', 'group': 'Office'})['group'], '')
        for bad in ({'category': 'services'}, {'category': 'payers'}, {'group': 'Server'}):
            with self.assertRaises(ValueError):
                validate_service_profile({**base, **bad})


if __name__ == '__main__':
    unittest.main()
