import json
import tempfile
import unittest
from pathlib import Path
from codex_parser import Monitor, Session
from rate_limits import parse_snapshot, allowance_snapshot, timestamp

STAMP = '2026-10-22T12:00:00Z'
TIME = timestamp(STAMP)


def limits(used=25, minutes=300, reset=TIME + 3600):
    return {'limit_id': 'codex', 'primary': {'used_percent': used, 'window_minutes': minutes, 'resets_at': reset},
            'secondary': {'used_percent': 60, 'window_minutes': 10080, 'resets_at': TIME + 86400}}


def event(value, stamp=STAMP):
    return {'type': 'event_msg', 'timestamp': stamp, 'payload': {'type': 'token_count', 'rate_limits': value, 'info': None}}


class AllowanceTests(unittest.TestCase):
    def test_windows_and_remaining(self):
        result=allowance_snapshot([parse_snapshot(limits(), STAMP)], TIME)
        self.assertEqual(result['status'], 'fresh')
        self.assertEqual([w['label'] for w in result['windows']], ['5-hour','Weekly'])
        self.assertEqual([w['remaining_percent'] for w in result['windows']], [75,40])
        self.assertEqual(result['observed_at'], STAMP)

    def test_clamping_zero_and_full(self):
        for used, expected in [(-3,100),(102,0),(0,100),(100,0),(7.25,92.75)]:
            result=allowance_snapshot([parse_snapshot(limits(used),STAMP)],TIME)
            self.assertEqual(result['windows'][0]['remaining_percent'],expected)

    def test_newest_timestamp_wins_not_scan_order(self):
        old=parse_snapshot(limits(80),'2026-10-22T11:00:00Z')
        new=parse_snapshot(limits(5),STAMP)
        for snapshots in ([new,old],[old,new]):
            self.assertEqual(allowance_snapshot(snapshots,TIME)['windows'][0]['remaining_percent'],95)

    def test_stale_and_reset_without_inventing_refill(self):
        snapshot=parse_snapshot(limits(),STAMP)
        stale=allowance_snapshot([snapshot],TIME+901)
        self.assertEqual(stale['windows'][0]['status'],'stale')
        self.assertEqual(stale['windows'][0]['remaining_percent'],75)
        expired=allowance_snapshot([snapshot],TIME+3600)
        self.assertEqual(expired['windows'][0]['status'],'expired')
        self.assertEqual(expired['windows'][0]['remaining_percent'],75)
        self.assertEqual(expired['windows'][1]['status'],'stale')
        renewed=allowance_snapshot([snapshot,parse_snapshot(limits(2,reset=TIME+7200),'2026-10-22T13:00:00Z')],TIME+3601)
        self.assertEqual(renewed['windows'][0]['status'],'fresh')
        self.assertEqual(renewed['windows'][0]['remaining_percent'],98)

    def test_missing_invalid_and_model_specific(self):
        self.assertEqual(allowance_snapshot([],TIME)['status'],'unavailable')
        for data in (None,[],{'limit_id':'different-model'},limits(float('nan')),limits(float('inf')),limits(10**400),limits(True),limits('25'),limits(25,0),limits(25,True)):
            parsed=parse_snapshot(data,STAMP)
            # Valid secondary windows survive an invalid primary window.
            self.assertFalse(parsed and any(w['label']=='5-hour' for w in parsed['windows']))
        for stamp in ('bad','2026-10-22T12:00:00',None):
            self.assertIsNone(parse_snapshot(limits(),stamp))

    def test_missing_reset_and_recorded_window_label(self):
        parsed=parse_snapshot(limits(10,90,None),STAMP)
        self.assertEqual(parsed['windows'][0]['label'],'90-minute')
        self.assertIsNone(parsed['windows'][0]['resets_at'])
        self.assertEqual(allowance_snapshot([parsed],TIME)['windows'][0]['status'],'fresh')
        self.assertIsNone(parse_snapshot(limits(reset=1e100),STAMP)['windows'][0]['resets_at'])

    def test_empty_latest_snapshot_does_not_reuse_older_values(self):
        old=parse_snapshot(limits(),'2026-10-22T11:00:00Z')
        new=parse_snapshot({'primary':None,'secondary':None},STAMP)
        self.assertEqual(allowance_snapshot([old,new],TIME)['status'],'unavailable')

    def test_parser_reads_limits_without_token_info(self):
        session=Session('test');session.consume(event(limits()))
        session.consume(event(limits(90),'2026-10-22T11:00:00Z'))
        self.assertEqual(session.rate_limits['observed_at'],STAMP)
        self.assertEqual(session.rate_limits['windows'][0]['remaining_percent'],75)
        self.assertEqual(session.export()['usage']['total_tokens'],0)

    def test_multiple_files_incremental_and_archived_snapshots(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);active=root/'sessions';archived=root/'archived_sessions'
            active.mkdir();archived.mkdir()
            p=active/'a.jsonl';p.write_text(json.dumps(event(limits(80),'2026-10-22T11:00:00Z'))+'\n')
            (archived/'b.jsonl').write_text(json.dumps(event(limits(3)))+'\n')
            monitor=Monitor([active,archived]);monitor.refresh()
            self.assertEqual(monitor.snapshot()['rate_limits']['windows'][0]['remaining_percent'],97)
            reads={path:cache.reads for path,cache in monitor.files.items()}
            monitor.refresh();self.assertEqual(reads,{path:cache.reads for path,cache in monitor.files.items()})
            with p.open('a') as file:file.write(json.dumps(event(limits(8),'2026-10-22T12:01:00Z'))+'\n')
            monitor.refresh()
            self.assertEqual(monitor.snapshot()['rate_limits']['windows'][0]['remaining_percent'],92)
