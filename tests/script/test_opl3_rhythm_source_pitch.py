"""The OPL3 rhythm kit tracks the source's channel pitches.

These pin the property, not the kit's calibration values: a hit
writes the whole ch6/ch7/ch8 snapshot the driver had in place,
shared channels get one value, and the two kinds of missing
observation stay distinct.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'py')]
from native_music import (NativeControl, NativeDevice, NativePercussion,
                          NativePerformance)
from musical_opl3_target import (_RHYTHM_DEFAULT_PITCH_HZ, _RHYTHM_KEYOFF_RR,
                                  _RHYTHM_KIT, project_opl3_rhythm)

CLOCK = 3579545


def pitch_controls(sample, channels):
    controls = []
    for ch, (fnum, block) in channels.items():
        controls.append(NativeControl(
            f'lo{ch}@{sample}', 'opll:0', 'fm', ch, sample, len(controls),
            'opll_pitch_low', (('fnum_low', fnum & 255),)))
        controls.append(NativeControl(
            f'hi{ch}@{sample}', 'opll:0', 'fm', ch, sample, len(controls),
            'opll_pitch_high', (('fnum_high', fnum >> 8), ('block', block),
                                ('key_on', 0), ('sustain', 0))))
    return controls


def performance(controls, hits):
    device = NativeDevice('opll:0', 'opll', 0, CLOCK)
    percussion = tuple(
        NativePercussion(f'{name}@{at}', 'opll:0', '0', name, at, at + 4000,
                         ((at, 0),))
        for name, at in hits)
    return NativePerformance((device,), (), tuple(controls), (), percussion,
                             (), 88200, '', '')


def written_hz(rows, sample):
    """{channel: [Hz, ...]} from the per-hit pitch rows at a sample."""
    low, high = {}, {}
    for row in rows:
        if row['reason'] != 'OPL3 rhythm pitch' or row['sample'] != sample:
            continue
        register, value = row['command'][1], row['command'][2]
        if 0xa6 <= register <= 0xa8:
            low.setdefault(register - 0xa0, []).append(value)
        elif 0xb6 <= register <= 0xb8:
            high.setdefault(register - 0xb0, []).append(value)
    result = {}
    for ch in low:
        result[ch] = []
        for lo, hi in zip(low[ch], high[ch]):
            fnum, block = lo | ((hi & 3) << 8), (hi >> 2) & 7
            result[ch].append(fnum * 14318180 / (288 * 2 ** (20 - block)))
    return result


def source_hz(fnum, block):
    return fnum * CLOCK / 72 * 2 ** block / 2 ** 19


class Opl3RhythmSourcePitchTests(unittest.TestCase):
    def test_hit_writes_the_whole_snapshot_once(self):
        # TOM and CYM share ch8 and strike together; the snapshot
        # is written once, so ch8 cannot end up with two values.
        # BD strikes again after the driver moved ch6, and the
        # second hit follows the move.
        controls = (pitch_controls(0, {6: (288, 2), 7: (336, 2),
                                       8: (448, 0)})
                    + pitch_controls(20000, {6: (192, 2)}))
        rows, losses = project_opl3_rhythm(performance(
            controls, (('TOM', 1000), ('CYM', 1000), ('BD', 30000))))
        first = written_hz(rows, 1000)
        self.assertEqual({ch: len(v) for ch, v in first.items()},
                         {6: 1, 7: 1, 8: 1})
        for ch, (fnum, block) in ((6, (288, 2)), (7, (336, 2)),
                                  (8, (448, 0))):
            self.assertAlmostEqual(first[ch][0], source_hz(fnum, block),
                                   delta=0.2)
        second = written_hz(rows, 30000)
        self.assertAlmostEqual(second[6][0], source_hz(192, 2), delta=0.2)
        self.assertAlmostEqual(second[7][0], source_hz(336, 2), delta=0.2)
        self.assertNotIn('opll_rhythm_pitch_unobserved', losses)

    def test_unwritten_channel_stays_at_fnum_zero(self):
        # A real song that never writes ch8: the source chip holds
        # fnum 0 there, and substituting a pitch would change the
        # CYM's noise colour away from the source's.
        controls = pitch_controls(0, {6: (288, 2), 7: (336, 2)})
        rows, losses = project_opl3_rhythm(performance(
            controls, (('CYM', 1000),)))
        written = written_hz(rows, 1000)
        self.assertEqual(written[8], [0.0])
        self.assertAlmostEqual(written[7][0], source_hz(336, 2), delta=0.2)
        self.assertEqual(losses['opll_rhythm_pitch_unobserved'], 1)

    def test_no_controls_at_all_takes_the_defaults(self):
        rows, _losses = project_opl3_rhythm(performance(
            (), (('BD', 1000), ('SD', 2000))))
        written = written_hz(rows, 1000)
        for ch, hz in _RHYTHM_DEFAULT_PITCH_HZ.items():
            self.assertAlmostEqual(written[ch][0], hz, delta=0.2)

    def test_keyoff_release_write_loses_to_a_same_sample_rehit(self):
        # The BD gate ends exactly where the next BD strikes.  In
        # writer order the kit's own RR has to be the last release
        # write before the key, or the new hit decays at the
        # key-off speed.  Values come from the kit tables; only
        # the ordering is pinned.
        slot, register, rr = _RHYTHM_KEYOFF_RR['BD']
        fields = _RHYTHM_KIT[slot]
        rows, _losses = project_opl3_rhythm(performance(
            (), (('BD', 1000), ('BD', 5000))))
        at_rehit = sorted(
            (row for row in rows if row['sample'] == 5000
             and row['command'][1] == register),
            key=lambda row: row['order'])
        self.assertEqual([row['command'][2] for row in at_rehit],
                         [(fields['sl'] << 4) | rr,
                          (fields['sl'] << 4) | fields['rr']])


if __name__ == '__main__':
    unittest.main()
