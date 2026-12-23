"""Synthetic data-only tests for offline reference attribution."""
import copy
import math
import unittest
from continuity_review import attributed, reference, residual


def fixture():
    row=dict(src='e2e',lead=False,stop=False,fcw=False,v0=22.,v=18.,a=-1.)
    trials=[dict(clear=True,wins=True,a=-1.,v=18.) for _ in range(3)]
    return row,trials


class Test(unittest.TestCase):
    def test_exact(self): self.assertTrue(attributed(*fixture()))
    def test_reference(self): self.assertEqual(reference(*fixture()),22.)
    def test_cruise(self):
        r,t=fixture();r['src']='cruise';self.assertEqual(reference(r,t),18.)
    def test_lead(self):
        r,t=fixture();r['lead']=True;self.assertFalse(attributed(r,t))
    def test_stop(self):
        r,t=fixture();r['stop']=True;self.assertFalse(attributed(r,t))
    def test_fcw(self):
        r,t=fixture();r['fcw']=True;self.assertFalse(attributed(r,t))
    def test_manual_or_inactive(self):
        r,t=fixture();t[0]['clear']=False;self.assertFalse(attributed(r,t))
    def test_missing_alignment(self):
        r,t=fixture();t[1]=None;self.assertFalse(attributed(r,t))
    def test_two_alignments(self):
        r,t=fixture();self.assertFalse(attributed(r,t[:2]))
    def test_non_winner(self):
        r,t=fixture();t[2]['wins']=False;self.assertFalse(attributed(r,t))
    def test_acceleration_mismatch(self):
        r,t=fixture();t[0]['a']=-.8;self.assertFalse(attributed(r,t))
    def test_velocity_mismatch(self):
        r,t=fixture();t[1]['v']=18.5;self.assertFalse(attributed(r,t))
    def test_nan_mpc_reference(self):
        r,t=fixture();r['v0']=float('nan');self.assertFalse(attributed(r,t))
    def test_negative_mpc_reference(self):
        r,t=fixture();r['v0']=-1.;self.assertFalse(attributed(r,t))
    def test_consistent_pair(self): self.assertAlmostEqual(residual(20.,19.9,-2.,-2.,.05),0.)
    def test_large_jump(self): self.assertGreater(abs(residual(20.,15.,-.5,-.5,.05)),10.)
    def test_real_strong_braking_not_flagged_solely_for_magnitude(self):
        self.assertAlmostEqual(residual(20.,19.6,-8.,-8.,.05),0.)
    def test_stale_pair(self): self.assertIsNone(residual(20.,19.9,-1.,-1.,.5))
    def test_reverse_pair(self): self.assertIsNone(residual(20.,19.9,-1.,-1.,-.05))
    def test_nonfinite_pair(self): self.assertIsNone(residual(math.nan,19.9,-1.,-1.,.05))


if __name__=='__main__': unittest.main()
