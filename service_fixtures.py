"""Fictional service logs for local test mode. No real names, hosts, credentials or customers."""
from datetime import datetime, timedelta
from pathlib import Path


def write_service_fixtures(folder, now=None):
    now = now or datetime.now()
    day = now.strftime('%Y-%m-%d')
    folder = Path(folder)

    def stamp(minutes):
        return (now - timedelta(minutes=minutes)).strftime('%Y-%m-%d %H:%M:%S,000')

    def put(relative, text):
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    put('TestAgentService/TestAgentService.log', ''.join([
        f'{stamp(30)} INFO  [http-nio-1-exec-1][AgentController] [TEST1] Request received, Remote URI: /Agent/tier.\n',
        f'{stamp(25)} ERROR [http-nio-1-exec-2][TableAccess] No specific record found for state \'XX\'.\n',
        f'{stamp(20)} ERROR [http-nio-1-exec-3][TransferService] Could not create order 90000000001C00\n',
        'java.sql.SQLException: Test database timeout\n\tat test.Dao.save(Dao.java:10)\n\tat test.Service.run(Service.java:20)\n',
        f'{stamp(18)} INFO  [http-nio-1-exec-4][LoginService] Executing Login, userName: TESTUSER password: NotARealPassword1\n',
        f'{stamp(15)} WARN  [http-nio-1-exec-5][AgentController] Slow response from test backend\n',
        f'{stamp(10)} INFO  [http-nio-1-exec-6][AgentController] Returning HttpStatus: 200\n']))
    put(f'TestAgentService/app-{(now - timedelta(days=1)).strftime("%Y%m%d")}.log',
        f'{stamp(1500)} INFO  [main][Startup] Yesterday\'s file\n')
    for payer in ('TESTPAYA', 'TESTPAYB'):
        put(f'TestWebServ/{payer}/{payer}-{day}.log', ''.join([
            f'{stamp(12)} INFO  [http-nio-2-exec-1][{payer}] Executing getMessage\n',
            f'{stamp(11)} ERROR [http-nio-2-exec-2][TableAccess] Names verification failed\n',
            f'{stamp(9)} INFO  [http-nio-2-exec-3][{payer}] Executing Logout\n']))
    put(f'TestWebServ/payer-{day}.log', f'{stamp(5)} INFO  [http-nio-2-exec-9][ServiceImpl] Root service log\n')
    put('TESTFAXJOB.LOG', ''.join(f'{stamp(minutes)} INFO -> TESTFAX - PROCESS - Running\n' for minutes in (8, 6, 4)))
    put('TESTFAXJOB.LOG.1', f'{stamp(600)} INFO -> TESTFAX - PROCESS - Running\n')
    us = (now - timedelta(minutes=40)).strftime('%m/%d/%Y %I:%M:%S %p')
    put('TESTACCT.LOG', f'ErrStop - {us} User: TESTER "Could not get the test receipt file, BtrErr: 84"\n')
    report = (now - timedelta(minutes=20)).strftime('%m/%d/%Y %I:%M:%S %p')
    put(f'WEBMONITOR/{now.strftime("%A").upper()}/{now.strftime("%Y%m%d")}.log',
        f'{report} TestAgent status change \t-    OK    -\t [VS: 200, WEB1: 200]\n'
        f'{report} TestWebServ status change \t-  ERROR   -\t [VS: 408, WEB1: 200]\n')
    return folder
