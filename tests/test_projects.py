import unittest
from codex_parser import project_totals
from token_accounting import breakdown, counter


def conversation(cwd, inputs=100, cached=40, outputs=10, turns=2, updated='2026-10-22T12:00:00Z'):
    return dict(cwd=cwd, usage=breakdown(counter(dict(input_tokens=inputs, cached_input_tokens=cached, output_tokens=outputs))), turn_count=turns, updated_at=updated)


class ProjectTests(unittest.TestCase):
    def test_group_totals_and_weighted_cache_rate(self):
        rows=project_totals([conversation('/projects/app'),conversation('/projects/app/',300,240,30,3)])
        self.assertEqual(len(rows),1)
        project=rows[0]
        self.assertEqual(project['conversation_count'],2)
        self.assertEqual(project['turn_count'],5)
        self.assertEqual(project['usage']['total_tokens'],440)
        self.assertEqual(project['usage']['non_cached_input_tokens'],120)
        self.assertEqual(project['usage']['cache_hit_percentage'],70)

    def test_identical_names_at_different_paths_stay_separate(self):
        rows=project_totals([conversation('/personal/app'),conversation('/work/app')])
        self.assertEqual(len(rows),2)
        self.assertEqual({p['id'] for p in rows},{'/personal/app','/work/app'})
        self.assertEqual({p['project'] for p in rows},{'app'})

    def test_unknown_project_preserves_usage(self):
        rows=project_totals([conversation(''),conversation(None)])
        self.assertEqual(rows[0]['project'],'Unknown project')
        self.assertEqual(rows[0]['id'],'')
        self.assertEqual(rows[0]['usage']['total_tokens'],220)

    def test_project_totals_reconcile_with_all_conversations(self):
        conversations=[conversation('/a'),conversation('/b',10,0,1),conversation(''),conversation('/a',0,0,0)]
        rows=project_totals(conversations)
        for field in ('input_tokens','cached_input_tokens','output_tokens','total_tokens'):
            self.assertEqual(sum(p['usage'][field] for p in rows),sum(c['usage'][field] for c in conversations))
        self.assertEqual(sum(p['conversation_count'] for p in rows),len(conversations))

    def test_latest_activity_default_and_empty_state(self):
        rows=project_totals([conversation('/older'),conversation('/latest',updated='2026-10-23T12:00:00Z')])
        self.assertEqual(rows[0]['id'],'/latest')
        self.assertEqual(project_totals([]),[])
