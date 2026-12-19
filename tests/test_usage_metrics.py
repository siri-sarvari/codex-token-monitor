import json
import tempfile
import unittest
from pathlib import Path
from codex_parser import Monitor, Session, project_totals
from usage_metrics import metrics, combine
from test_parser import event, message, explicit, snapshot, record, u


class MetricsTests(unittest.TestCase):
    def session(self, *records):
        session=Session('test')
        for entry in records:session.consume(entry)
        return session.export()

    def start(self):
        return [event('task_started',turn_id='a'),message()]

    def test_multiple_calls_and_mirrors_are_counted_once(self):
        call=explicit()
        d=self.session(*self.start(),call,call,snapshot(),explicit(rid='r2',usage=u(300,120,30,6),cumulative=u(400,160,40,8)),snapshot(u(400,160,40,8)),event('task_complete',turn_id='a'))
        a=d['prompts'][0]['analytics']
        self.assertEqual(a['model_calls'],2)
        self.assertEqual(a['sampled_calls'],2)
        self.assertEqual(a['average_input_tokens'],200)
        self.assertTrue(a['calls_complete'])
        self.assertEqual(d['analytics']['model_calls'],2)

    def test_legacy_counters_do_not_invent_call_counts(self):
        d=self.session(*self.start(),snapshot(),snapshot(u(200,80,20,4)),event('task_complete',turn_id='a'))
        self.assertEqual(d['analytics']['model_calls'],0)
        self.assertIsNone(d['analytics']['average_input_tokens'])
        self.assertFalse(d['analytics']['calls_complete'])

    def test_cumulative_usage_gap_marks_call_samples_incomplete(self):
        d=self.session(*self.start(),explicit(usage=u(),cumulative=u(200,80,20,4)),event('task_complete',turn_id='a'))
        self.assertEqual(d['analytics']['model_calls'],1)
        self.assertEqual(d['analytics']['average_input_tokens'],100)
        self.assertFalse(d['analytics']['calls_complete'])

    def test_missing_per_response_usage_and_interruption(self):
        call=explicit();call['payload'].pop('usage')
        d=self.session(*self.start(),call,event('turn_aborted',turn_id='a'))
        self.assertEqual(d['analytics']['model_calls'],1)
        self.assertEqual(d['analytics']['sampled_calls'],0)
        self.assertFalse(d['analytics']['calls_complete'])
        self.assertIsNone(d['analytics']['average_input_tokens'])

    def test_compaction_representations_and_replayed_usage(self):
        call=explicit()
        compact=record('compacted',dict(window_id='window-1',latest_token_usage_record=call['payload']))
        d=self.session(*self.start(),call,record('response_item',dict(type='compaction',id='representation')),event('item_completed',turn_id='a',item=dict(type='ContextCompaction',id='item')),compact,compact,record('compacted',dict(window_id='window-2')),event('task_complete',turn_id='a'))
        self.assertEqual(d['analytics']['compactions'],2)
        self.assertEqual(d['prompts'][0]['analytics']['compactions'],2)
        self.assertEqual(d['analytics']['model_calls'],1)
        self.assertEqual(d['usage']['total_tokens'],110)

    def test_shared_turn_does_not_assign_calls_to_individual_prompts(self):
        d=self.session(*self.start(),message('Steering','a','m2'),explicit(),event('task_complete',turn_id='a'))
        self.assertTrue(all(p['analytics'] is None for p in d['prompts']))
        self.assertEqual(d['analytics']['model_calls'],1)

    def test_agent_without_usage_is_not_labelled_recorded(self):
        d=self.session(*self.start(),event('task_complete',turn_id='a'))
        self.assertEqual(d['agents'][0]['usage_quality'],'unavailable')

    def test_weighted_average_not_average_of_averages(self):
        a=combine([metrics(1,1,100),metrics(3,3,900)])
        self.assertEqual(a['average_input_tokens'],250)
        rows=project_totals([dict(cwd='/project',turn_count=1,updated_at='',usage=u(),analytics=metrics(1,1,100,2)),dict(cwd='/project',turn_count=2,updated_at='',usage=u(),analytics=metrics(3,3,900,1))])
        self.assertEqual(rows[0]['analytics']['average_input_tokens'],250)
        self.assertEqual(rows[0]['analytics']['compactions'],3)

    def test_agent_breakdown_and_linked_calls_reconcile(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            parent=[record('session_meta',dict(id='parent',cwd='/project')),*self.start(),explicit(),event('task_complete',turn_id='a')]
            call=explicit(tid='child',usage=u(300,240,30,0));call['payload']['root_turn_id']='a'
            child=[record('session_meta',dict(id='agent',session_id='parent',source={'subagent':{'other':'guardian'}})),event('task_started',turn_id='child'),message('Agent task','child'),call,record('compacted',dict(window_id='child-window')),event('task_complete',turn_id='child')]
            for name,records in [('parent',parent),('agent',child)]:
                (root/(name+'.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in records))
            m=Monitor([root]);d=m.refresh();c=d['conversations'][0]
            self.assertEqual(len(c['agents']),2)
            agents={a['name']:a for a in c['agents']}
            self.assertEqual(agents['Main agent']['usage']['non_cached_input_tokens'],60)
            self.assertEqual(agents['guardian']['usage']['cached_input_tokens'],240)
            self.assertEqual(agents['guardian']['usage']['non_cached_input_tokens'],60)
            self.assertEqual(sum(a['usage']['total_tokens'] for a in c['agents']),c['usage']['total_tokens'])
            self.assertEqual(c['prompts'][0]['analytics']['model_calls'],2)
            self.assertEqual(c['prompts'][0]['analytics']['average_input_tokens'],200)
            self.assertEqual(d['analytics']['compactions'],1)
            self.assertEqual(d['projects'][0]['analytics']['compactions'],1)
            self.assertEqual(m.refresh()['analytics']['model_calls'],2)
            self.assertNotIn('agents',m.snapshot()['conversations'][0])
