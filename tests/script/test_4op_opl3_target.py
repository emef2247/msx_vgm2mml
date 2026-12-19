"""OPM/OPNA four-op FM on the YMF262: the shared projection.

The algorithms 1-3 candidates live on separate branches and have
their own test; everything here holds on all of them.
"""
import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
from native_music import NativeDevice, NativeVoice, NativeUnit, NativePerformance
from musical_4op_opl3_target import PAIRS, project_4op_opl3
from musical_variants import _is_init, project_variant


def voice(identity='v', algorithm=0, feedback=5, tls=(36, 50, 19, 0),
          muls=(1, 3, 5, 1), dt2=(0, 0, 0, 0)):
    # Register banks M1, M2, C1, C2, as the musical layer holds them.
    operators = tuple(tuple(dict(dt1=0, dt2=dt2[i], mul=muls[i], tl=tls[i],
        ks=0, ar=31, am_enabled=0, d1r=10, d2r=0, d1l=4, rr=7).items())
        for i in range(4))
    return NativeVoice(identity, 'source', 'fm', tuple(dict(
        algorithm=algorithm, feedback=feedback, operators=operators,
        ams=0, pms=0, left=1, right=1).items()))


def unit(channel=0, start=10, end=90, identity=None, voice_id='v', **changes):
    base = NativeUnit(identity or f'u{channel}-{start}', 'source', 'fm',
        channel, start, end, ((start, 440.),), ((start, 10),),
        ((start, voice_id),), source_indices=(3,))
    return replace(base, **changes)


def performance(units, voices=None, chip='opm'):
    return NativePerformance((NativeDevice('source', chip, 0, 3579545),),
        tuple(units), (), tuple(voices or (voice(),)), (), (), 1000, '', '')


def registers(rows, sample=None):
    return {(r['command'][0], r['command'][1]): r['command'][2]
            for r in rows if sample is None or r['sample'] == sample}


class FourOpOpl3Tests(unittest.TestCase):
    def test_algorithm0_is_the_serial_chain_in_logical_order(self):
        rows, _, plan = project_4op_opl3(performance([unit()]))
        self.assertEqual(plan["('source', 0)"]['channels'], [0, 3])
        at = registers(rows, 10)
        # Multipliers tell the operators apart: logical M1, C1, M2,
        # C2 carry 1, 5, 3, 1, where register order would have
        # put 3 before 5 -- the December builds' C1/M2 swap.
        self.assertEqual([at[(0x5e, 0x20 + off)] & 15
                          for off in (0, 3, 8, 11)], [1, 5, 3, 1])
        self.assertEqual(at[(0x5e, 0xc0)], 0x30 | (5 << 1))
        self.assertEqual(at[(0x5e, 0xc3)], 0x30)
        # Only the carrier takes the volume curve, before the law.
        self.assertEqual(at[(0x5e, 0x40)], 38)
        self.assertEqual(at[(0x5e, 0x4b)], 10)
        self.assertIn(bytes((0x5f, 0x04, 1)), [r['command'] for r in rows])

    def test_algorithms5_and6_keep_carriers_and_lose_feedback(self):
        for algorithm in (5, 6):
            rows, losses, _ = project_4op_opl3(performance(
                [unit()], [voice(algorithm=algorithm)]))
            at = registers(rows, 10)
            # Shape 3, M2 first, so no feedback field anywhere.
            self.assertEqual(at[(0x5e, 0xc0)], 0x31)
            self.assertEqual(at[(0x5e, 0xc3)], 0x31)
            self.assertEqual([at[(0x5e, 0x20 + off)] & 15
                              for off in (0, 3, 8, 11)], [3, 1, 5, 1])
            self.assertEqual(losses['opl3_4op_feedback_lost_units'], 1)

    def test_secondaries_never_take_pitch_or_keys(self):
        rows, _, _ = project_4op_opl3(performance(
            [unit(channel=ch) for ch in range(6)]))
        keyed = {(r['command'][0], r['command'][1]) for r in rows
                 if 0xa0 <= r['command'][1] <= 0xb8}
        primaries = {channel for pair in PAIRS for channel in pair[:1]}
        for command, register in keyed:
            channel = (register & 15) + (9 if command == 0x5f else 0)
            self.assertIn(channel, primaries)

    def test_carrier_dt2_folds_into_the_channel_pitch(self):
        rows, losses, _ = project_4op_opl3(performance(
            [unit()], [voice(dt2=(1, 0, 0, 2))]))
        at = registers(rows, 10)
        fnum = ((at[(0x5e, 0xb0)] & 3) << 8) | at[(0x5e, 0xa0)]
        block = (at[(0x5e, 0xb0)] >> 2) & 7
        hz = fnum * 14318180 / (288 * 2 ** (20 - block))
        expected = 440 * 2 ** (781 / 1200)
        self.assertLess(abs(1200 * math.log2(hz / expected)), 3)
        self.assertEqual(losses['opl3_4op_dt2_carrier_folded_units'], 1)

    def test_overflow_moves_exact_lanes_first_then_demotes(self):
        # Eight lanes: one never leaves 6, one never leaves 4, and
        # the rest need groups, so both exact lanes move and
        # nothing demotes.
        voices = [voice('a0'), voice('a6', algorithm=6),
                  voice('a4', algorithm=4)]
        units = [unit(channel=0, voice_id='a6'),
                 unit(channel=1, voice_id='a4')]
        units += [unit(channel=ch, voice_id='a0') for ch in range(2, 8)]
        _, _, plan = project_4op_opl3(performance(units, voices))
        self.assertEqual(plan["('source', 0)"]['form'], '2op_exact')
        self.assertEqual(plan["('source', 1)"]['form'], '2op_exact')
        self.assertEqual(sum(p['form'] == '4op' for p in plan.values()), 6)
        # Eight lanes that all need groups: the two with the fewest
        # notes demote whole, and every lane still sounds.
        units = []
        for ch in range(8):
            units += [unit(channel=ch, start=10 + 100 * n, end=90 + 100 * n)
                      for n in range(8 - ch)]
        rows, losses, plan = project_4op_opl3(performance(units))
        demoted = [lane for lane, p in plan.items()
                   if p['form'] == '2op_last_stage']
        self.assertEqual(sorted(demoted),
                         ["('source', 6)", "('source', 7)"])
        self.assertEqual(len({r['unit_id'] for r in rows if r['unit_id']}),
                         len(units))
        self.assertEqual(losses['opl3_4op_lane_demoted_last_stage'], 2)

    def test_noise_lane_moves_before_a_demotion(self):
        units = [unit(channel=ch) for ch in range(7)]
        units.append(unit(channel=7,
                          parameters=(('noise_enabled_observed', True),)))
        units += [unit(channel=7, start=200 + 100 * n, end=280 + 100 * n)
                  for n in range(5)]
        _, _, plan = project_4op_opl3(performance(units))
        # The noise lane has the most notes and still goes first.
        self.assertEqual(plan["('source', 7)"]['form'], '2op_last_stage')

    def test_layered_gains_the_opl3_layer_and_plain_profile_sounds(self):
        p = performance([unit(channel=ch) for ch in range(6)], chip='opna')
        rows, _, _, plan = project_variant(p, 'layered', force=True)
        self.assertIn('four_op', plan['fm_layers']['opl3'])
        music = [r for r in rows if not _is_init(r)]
        self.assertTrue(any(r['command'][0] in (0x5e, 0x5f) for r in music))
        rows, _, _, plan = project_variant(p, 'opl3', force=True)
        self.assertEqual(len(plan['four_op']['lanes']), 6)
        keys = [r for r in rows if not _is_init(r)
                and 0xb0 <= r['command'][1] <= 0xb8 and r['command'][2] & 0x20]
        self.assertEqual(len(keys), 6)


if __name__ == '__main__':
    unittest.main()
