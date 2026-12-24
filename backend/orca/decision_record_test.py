"""F07. Isolated synthetic decisions. No provider or channel writes."""
from pathlib import Path
import tempfile
import unittest

from decision_record import feedback, outcomes, seal


class DecisionRecord(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.db = Path(home.name) / 'channel.db'
        self.ids = dict(subject='甲', project='甲项目', request_id='同名', version='1')
        self.proposal = dict(input_version='request-v1', policy_version='v1',
                             samples=(('evidence', 1),), options=['A', 'B'],
                             risks=['维护'], recommendation='A', action_allowed=False,
                             stop_reason='只讨论', reopen='新委托', now=10)
        self.event = dict(event_id='event', source='user', choice='B', scope='once', now=11)

    def test_f07_correction(self):
        first = seal(self.db, **self.ids, **self.proposal)
        self.assertTrue(feedback(self.db, **self.ids, **self.event))
        for change in ({}, {'now': 20}, {'source': 'model', 'event_id': 'e2'},
                       {'choice': None, 'event_id': 'e3'}):
            self.assertFalse(feedback(self.db, **self.ids, **(self.event | change)))
        events = outcomes(self.db, **self.ids)
        self.assertEqual([(e['choice'], e['scope']) for e in events], [('B', 'once')])
        self.assertEqual(outcomes(self.db, **self.ids, learnable=True), [])
        self.assertEqual(first, seal(self.db, **self.ids, **(self.proposal | {'now': 30})))
        self.assertEqual((first['recommendation'], first['sealed_at']), ('A', 10))
        other = self.ids | {'project': '乙项目'}
        self.assertEqual(outcomes(self.db, **other), [])
        self.assertEqual(seal(self.db, **other, **self.proposal)['recommendation'], 'A')
        self.assertFalse(self.db.exists())

    def test_isolation_and_order(self):
        with self.assertRaises(ValueError):
            feedback(self.db, **self.ids, **self.event)
        seal(self.db, **self.ids, **self.proposal)
        with self.assertRaises(ValueError):
            feedback(self.db, **self.ids, **(self.event | {'now': 9}))
        with self.assertRaises(ValueError):
            feedback(self.db, **(self.ids | {'subject': '乙'}), **self.event)
        with self.assertRaises(ValueError):
            feedback(self.db.with_name('other'), **self.ids, **self.event)
        with self.assertRaises(ValueError):
            seal(self.db, **self.ids, **(self.proposal | {'action_allowed': True}))
        self.assertEqual(outcomes(self.db, **self.ids), [])

    def test_event_conflict_and_exposure(self):
        seal(self.db, **self.ids, **self.proposal)
        event = self.event | {'scope': 'project', 'shown': ('A',)}
        self.assertTrue(feedback(self.db, **self.ids, **event))
        self.assertEqual(outcomes(self.db, **self.ids, learnable=True), [])
        with self.assertRaises(ValueError):
            feedback(self.db, **self.ids, **(event | {'choice': 'A'}))
        self.assertEqual(outcomes(self.db, **self.ids)[0]['shown'], ['A'])

    def test_revealing_advice_only_affects_later_events(self):
        from decision_record import advice_seen
        seal(self.db, **self.ids, **self.proposal)
        before = dict(self.event, scope="project")
        after = dict(before, event_id="after", now=12)
        self.assertTrue(feedback(self.db, **self.ids, **before))
        advice_seen(self.db, **self.ids, mark=True)
        self.assertTrue(feedback(self.db, **self.ids, **after))
        for event in (before, after):
            self.assertFalse(feedback(self.db, **self.ids, **event))
        independent = outcomes(self.db, **self.ids, learnable=True)
        self.assertEqual([e["event_id"] for e in independent], ["event"])
