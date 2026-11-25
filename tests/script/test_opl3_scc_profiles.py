"""SCC lanes project to OPL3 as fitted 4-op base voices plus extras."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
from musical_variants import project_variant
from musical_opl3_scc import fit_waveform
from test_musical_variants import performance


class Opl3SccProfileTests(unittest.TestCase):
    def test_opl3_profile_places_scc_lane_on_a_four_op_pair(self):
        rows, prefix, losses, plan = project_variant(performance(), 'opl3')
        enables = [r for r in rows if r['command'][:2] == bytes((0x5f, 0x04))]
        self.assertEqual(len(enables), 1)
        self.assertEqual(enables[0]['command'][2] & 1, 1)
        keyons = [r for r in rows if r['command'][0] in (0x5e, 0x5f)
                  and r['command'][1] == 0xb0 and r['command'][2] & 0x20]
        self.assertTrue(keyons)
        self.assertIn('scc_opl3_allocation', plan)
        self.assertIn('scc_opl3_fits', plan)

    def test_layered_opl3_layer_carries_the_scc_projection(self):
        rows, prefix, losses, plan = project_variant(performance(), 'layered')
        layer = plan['fm_layers']['opl3']
        self.assertNotIn('unavailable', layer)
        self.assertIn('scc_opl3_allocation', layer)

    def test_fit_is_deterministic(self):
        whex = '7f' * 16 + '80' * 16
        first = fit_waveform(whex)
        second = fit_waveform(whex)
        self.assertEqual(first, second)
        self.assertIn(first['alg'], (0, 1, 2, 3))
        self.assertTrue(all(1 <= k <= 15 for k in first['residual']))


if __name__ == '__main__':
    unittest.main()
