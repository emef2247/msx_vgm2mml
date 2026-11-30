"""SCC lanes project to OPL3 through the additive wave projection.

The OPL3 SCC route is the same algorithm as the OPM / OPNA bases:
one operator per spectrum partial (musical_wave_target's opl3
arm), with each voice's four partials on two YMF262 channels in
the parallel connection, both operators sounding as carriers.
An earlier fitted-4-op route was retired on 2026-11-28 by the
owner's direction.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
from musical_variants import project_variant
from test_musical_variants import performance


class Opl3SccProfileTests(unittest.TestCase):
    def test_opl3_profile_places_scc_lane_on_a_parallel_channel_pair(self):
        rows, prefix, losses, plan = project_variant(performance(), 'opl3')
        # No four-op pair enable: the voice's carriers are two
        # 2-op channels in the parallel connection.
        enables = [r for r in rows if r['command'][:2] == bytes((0x5f, 0x04))]
        self.assertEqual(enables, [])
        # The lane's voice keys on the two channels of its pair.
        keyon_regs = {r['command'][1] for r in rows
                      if r['command'][0] == 0x5e
                      and 0xb0 <= r['command'][1] <= 0xb8
                      and r['command'][2] & 0x20}
        self.assertEqual(keyon_regs, {0xb0, 0xb1})
        self.assertIn('waveform_allocation', plan)
        self.assertEqual(plan['waveform_allocation']["('scc:0', 0)"], 0)
        self.assertNotIn('scc_opl3_fits', plan)

    def test_layered_opl3_layer_carries_the_scc_projection(self):
        rows, prefix, losses, plan = project_variant(performance(), 'layered')
        layer = plan['fm_layers']['opl3']
        self.assertNotIn('unavailable', layer)
        self.assertIn('waveform_allocation', layer)
        self.assertIn("('scc:0', 0)", layer['waveform_allocation'])
        # The layer's SCC route is the same additive projection
        # as the base profile's: no fitted 4-op evidence in the
        # plan and no four-op pair enable in the writes.
        self.assertNotIn('scc_opl3_fits', layer)
        enables = [r for r in rows if r['command'][:2] == bytes((0x5f, 0x04))]
        self.assertEqual(enables, [])

    def test_projection_is_deterministic(self):
        first = project_variant(performance(), 'opl3')
        second = project_variant(performance(), 'opl3')
        self.assertEqual([r['command'] for r in first[0]],
                         [r['command'] for r in second[0]])


if __name__ == '__main__':
    unittest.main()
