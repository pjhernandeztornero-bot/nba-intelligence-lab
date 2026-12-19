import unittest
from audit_integrity import annotate_game_audit, rescheduled_games

class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.old = '2026-12-08|Celtics|Hawks'
        self.new = '2026-12-09|Celtics|Hawks'
        self.data = {'games': [['2026-12-08','Celtics','Hawks',None,None],
                               ['2026-12-09','Celtics','Hawks',111,97]],
                     'event_ids': {self.old:'401937079', self.new:'401937079'}}
    def test_exact_event_id(self):
        self.assertEqual(rescheduled_games(self.data), {self.old:self.new})
        self.data['event_ids'][self.new]='different'
        self.assertEqual(rescheduled_games(self.data), {})
    def test_preserve_history(self):
        pending = {'game':self.old,'projection':12,'target':10}
        evaluated = {'game':self.old,'hit':True,'actual':13,'status':'evaluated'}
        latest = {'game':self.new,'hit':False,'actual':9}
        out = {'games':{self.old:{'rows':[pending,evaluated]}},
               'rankings':{'2026-12-08':{'groups':{'all':[pending,evaluated,latest]}}}}
        annotate_game_audit(out,self.data)
        self.assertEqual(pending['status'],'rescheduled')
        self.assertEqual(pending['rescheduled_to'],self.new)
        self.assertIsNone(pending['hit'])
        self.assertEqual(pending['projection'],12)
        self.assertTrue(evaluated['hit'])
        self.assertFalse(latest['hit'])
        self.assertEqual(out['games'][self.old]['rescheduled_to'],self.new)
    def test_ambiguity_not_matched(self):
        self.data['games'].append(['2026-12-10','Celtics','Hawks',99,98])
        self.data['event_ids']['2026-12-10|Celtics|Hawks']='401937079'
        self.assertEqual(rescheduled_games(self.data), {})
if __name__ == '__main__': unittest.main()
