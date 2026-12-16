import unittest
import dispatch

class DispatchSafety(unittest.TestCase):
    def test_sensitive_never_falls_back_to_unverified_retention(self):
        state={'parked':{},'usage':{}}
        self.assertIsNone(dispatch.pick(['unknown-free'],state,True))
        self.assertEqual(dispatch.pick(['unknown-free'],state,False),'unknown-free')
        verified=next(iter(dispatch.ZERO_RETENTION))
        self.assertEqual(dispatch.pick(['unknown-free',verified],state,True),verified)
if __name__=='__main__': unittest.main()
