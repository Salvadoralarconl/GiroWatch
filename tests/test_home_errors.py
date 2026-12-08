import unittest
from home_errors import build_incidents

class HomeErrorTests(unittest.TestCase):
    def test_each_rule_match_is_an_active_incident_with_surrounding_lines(self):
        lines=['10/17/2026 09:00:00 AM start','10/17/2026 09:00:01 AM FAIL','after','WARN','IGNORE']
        findings=[[],[{'alert':True,'severity':'Critical','message':'Failure'}],[],
                  [{'alert':True,'severity':'Warning','message':'Retry'}],
                  [{'alert':False,'severity':'Ignore','message':'Expected'}]]
        rows=build_incidents('Cam','SATURDAY/20261017.log',lines,findings)
        self.assertEqual([(r['line_number'],r['severity'],r['status']) for r in rows],[(2,'Error','Active'),(4,'Warning','Active')])
        self.assertEqual(rows[0]['time'],'2026-10-17T09:00:01')
        self.assertEqual(rows[0]['context'],lines)
        self.assertEqual(build_incidents('Other','today.log',['ok','fine'],[[],[]]),[])

    def test_incremental_today_scan_survives_restart_and_excludes_yesterday(self):
        import tempfile
        from pathlib import Path
        from datetime import datetime,timedelta
        from unittest.mock import patch
        from web_service import WatchStore
        with tempfile.TemporaryDirectory() as temp:
            store=WatchStore(Path(temp))
            rules=[{'match':'FAIL','severity':'Critical','message':'Request failed'}]
            store.configure({'action':'save','application':'Test','section':'errors','profile':{'rules':rules}})
            today=datetime.now().strftime('%Y%m%d')+'.log'
            path=Path(temp)/today
            path.write_text('start\nFAIL request\nend\n',encoding='utf-8')
            store.home_errors.update('Test',path,today,rules)
            self.assertEqual(store.home_errors.results()['incidents'][0]['status'],'Active')
            with patch('home_errors.review_lines',side_effect=AssertionError('Unchanged files must not be read again')):
                store.home_errors.update('Test',path,today,rules)
            path.write_text(path.read_text()+'ordinary work\n',encoding='utf-8')
            store.home_errors.update('Test',path,today,rules)
            reloaded=WatchStore(Path(temp)).home_errors.results()['incidents']
            self.assertEqual(len(reloaded),1)
            self.assertEqual(reloaded[0]['status'],'Active')
            self.assertEqual(store.home_errors.results(reloaded[0]['id'])['incident']['context'],['start','FAIL request','end','ordinary work'])
            store.home_errors.set_status({'id':reloaded[0]['id'],'status':'Resolved'})
            self.assertEqual(WatchStore(Path(temp)).home_errors.results()['incidents'][0]['status'],'Resolved')
            yesterday=(datetime.now()-timedelta(days=1)).strftime('%Y%m%d')+'.log'
            store.home_errors.update('Test',path,yesterday,rules)
            self.assertEqual(len(store.home_errors.results()['incidents']),1)

    def test_same_error_within_sixty_seconds_merges_without_hiding_other_errors(self):
        from home_errors import merge_incidents
        def row(identifier,stamp,app='Cam',match='LOCK',status='Resolved'):
            return {'id':identifier,'application':app,'filename':'today.log','time':'2026-10-17T'+stamp,
                    'line_number':int(identifier),'severity':'Warning','message':'Log locked','match':match,
                    'status':status,'line':identifier,'context':['original '+identifier]}
        rows=[row('1','08:40:33'),row('2','08:40:34',status='Active'),row('3','08:41:34'),
              row('4','08:40:35',match='OTHER'),row('5','08:40:35',app='Other')]
        result=merge_incidents(rows)
        self.assertEqual(len(result),4)
        merged=next(item for item in result if item['id']=='1')
        self.assertEqual(merged['occurrence_count'],2)
        self.assertEqual(merged['status'],'Active')
        self.assertEqual(merged['time'],'2026-10-17T08:40:34')
        self.assertIn('original 1',merged['context'])
        self.assertIn('original 2',merged['context'])
        self.assertEqual(len(merged['occurrences']),2)
        self.assertNotIn('occurrences',rows[0])
