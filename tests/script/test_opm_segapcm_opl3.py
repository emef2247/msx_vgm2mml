"""OPM + SegaPCM sources on the OPL3 profiles.

The four-operator OPM projection was established in v2.7.0, but the
README matrix and the variants doc left this source family out of
the opl3 row: the plain profile was documented as not generated.
The OPM part projects through the same four-op route as an OPM-only
source; the decoded SegaPCM content follows the standing PCM policy
for a profile with no PCM unit (explicit omission under --force,
as with plain sfg01 and misato), and the paired compositions
(opl3_makoto, opl3_msxaudio) carry it on their PCM cartridge.
"""
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
from native_music import (NativeDevice, NativePacket, NativePCM,
                          NativePerformance, NativeUnit, NativeVoice)
from musical_variants import export_variants, project_variant


def voice():
    operators = tuple(tuple(dict(
        dt1=0, dt2=0, mul=mul, tl=tl, ks=0, ar=31, am_enabled=0,
        d1r=10, d2r=0, d1l=4, rr=7).items())
        for mul, tl in ((1, 36), (3, 50), (5, 19), (1, 0)))
    return NativeVoice('v', 'opm:0', 'fm', tuple(dict(
        algorithm=0, feedback=5, operators=operators,
        ams=0, pms=0, left=1, right=1).items()))


def performance():
    devices = (NativeDevice('opm:0', 'opm', 0, 3579545),
               NativeDevice('segapcm:0', 'segapcm', 0, 16000000))
    unit = NativeUnit('u0', 'opm:0', 'fm', 0, 10, 90,
                      ((10, 440.),), ((10, 10),), ((10, 'v'),),
                      source_indices=(3,))
    asset = NativePCM('a1', 'segapcm:0', 10, 90, 16000,
                      tuple(round(10000 * math.sin(j * math.tau / 32))
                            for j in range(64)), (1,), ())
    packet = NativePacket('p1', 0, 0, '67668008', 'segapcm', 'rom_block')
    return NativePerformance(devices, (unit,), (), (voice(),), (),
                             (packet,), 1000, '', '', pcm_assets=(asset,))


class OpmSegaPcmOpl3Tests(unittest.TestCase):
    def test_plain_opl3_projects_the_opm_part_and_counts_the_pcm_omission(self):
        rows, prefix, losses, plan = project_variant(
            performance(), 'opl3', force=True)
        self.assertIn('four_op', plan)
        self.assertTrue(any(row['command'][0] in (0x5e, 0x5f)
                            for row in rows))
        self.assertEqual(
            losses['pcm_content_omitted_no_opl3_destination'], 1)
        self.assertEqual(prefix, b'')

    def test_plain_opl3_without_force_stays_an_explicit_refusal(self):
        with self.assertRaisesRegex(ValueError, 'OPL3 has no PCM destination'):
            project_variant(performance(), 'opl3')

    def test_opl3_makoto_carries_the_segapcm_content(self):
        rows, prefix, losses, plan = project_variant(
            performance(), 'opl3_makoto')
        self.assertIn('pcm', plan)
        self.assertTrue(prefix)
        self.assertNotIn('pcm_content_omitted_no_opl3_destination', losses)

    def test_layered_keeps_its_opl3_layer_for_this_family(self):
        _, _, _, plan = project_variant(performance(), 'layered', force=True)
        self.assertNotIn('unavailable', plan['fm_layers']['opl3'])
        self.assertIn('four_op', plan['fm_layers']['opl3'])

    def test_export_publishes_the_opl3_file(self):
        with tempfile.TemporaryDirectory() as td:
            results = export_variants(performance(), Path(td), 'song',
                                      force=True)
            self.assertEqual(results['opl3']['status'], 'success')
            self.assertTrue((Path(td) / 'opl3' / 'song.vgm').is_file())
            self.assertEqual(results['opl3_makoto']['status'], 'success')


if __name__ == '__main__':
    unittest.main()
