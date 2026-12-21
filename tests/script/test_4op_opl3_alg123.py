"""Integrated algorithms 1-3: serial by default, the stronger chain when it is the body.

The three candidate branches keep their own version of this test.
Everything shared is covered by test_4op_opl3_target.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
sys.path.insert(0, str(ROOT / 'tests' / 'script'))
from musical_4op_opl3_target import (VARIANT, _front_chain_wins,
                                      _law_dr, _law_sl, project_4op_opl3)
from test_4op_opl3_target import performance, registers, unit, voice

OFFSETS = (0, 3, 8, 11)


def ops(*tls):
    return [{'tl': tl} for tl in tls]


class Algorithms123Tests(unittest.TestCase):
    def test_comparable_inputs_stay_on_the_serial_shape(self):
        self.assertEqual(VARIANT, 'integrated')
        # GENPEI's own close cases: a step apart, and both alive.
        self.assertFalse(_front_chain_wins(2, ops(34, 74, 35, 0)))
        self.assertFalse(_front_chain_wins(2, ops(27, 43, 34, 0)))
        self.assertFalse(_front_chain_wins(3, ops(46, 37, 19, 0)))
        for algorithm in (1, 2, 3):
            rows, losses, _ = project_4op_opl3(performance(
                [unit()], [voice(algorithm=algorithm, tls=(34, 35, 40, 0))]))
            at = registers(rows, 10)
            shape = ((at[(0x5e, 0xc0)] & 1) << 1) | (at[(0x5e, 0xc3)] & 1)
            self.assertEqual(shape, 0)
            # Nothing mutes, and the feedback survives on op1.
            for offset in OFFSETS:
                self.assertNotEqual(at[(0x5e, 0x60 + offset)], 0)
            self.assertEqual(at[(0x5e, 0xc0)], 0x30 | (5 << 1))
            self.assertEqual(losses['opl3_4op_serial_alg13_units'], 1)

    def test_a_front_body_stands_alone_with_its_feedback(self):
        # GENPEI05/09's main voice: M1 TL28 direct, M2 TL50 behind it.
        self.assertTrue(_front_chain_wins(2, ops(28, 19, 50, 0)))
        self.assertTrue(_front_chain_wins(3, ops(40, 38, 58, 0)))
        self.assertTrue(_front_chain_wins(3, ops(58, 60, 126, 0)))
        # Register banks are M1, M2, C1, C2, so the TLs go in that order.
        rows, losses, _ = project_4op_opl3(performance(
            [unit()], [voice(algorithm=2, tls=(28, 50, 19, 0))]))
        at = registers(rows, 10)
        shape = ((at[(0x5e, 0xc0)] & 1) << 1) | (at[(0x5e, 0xc3)] & 1)
        self.assertEqual(shape, 1)  # M1 into C2, the other stack muted
        self.assertEqual(at[(0x5e, 0xc0)] & 0x0e, 5 << 1)
        self.assertEqual(at[(0x5e, 0x40 + 8)], 63)
        self.assertEqual(at[(0x5e, 0x40 + 11)], 63)
        self.assertEqual(losses['opl3_4op_front_chain_units'], 1)

    def test_decay_rates_never_land_on_zero_and_the_floor_is_d1l(self):
        self.assertEqual(_law_dr(0, 0), 0)
        for ks in range(4):
            self.assertEqual(_law_dr(1, ks), 1 if ks < 3 else 1)
            self.assertGreaterEqual(_law_dr(31, ks), 12)
        self.assertEqual((_law_dr(10, 0), _law_dr(13, 0), _law_dr(7, 0)),
                         (4, 5, 2))
        self.assertEqual(_law_dr(3, 3), 2)
        self.assertEqual((_law_sl(0), _law_sl(4), _law_sl(15)), (0, 4, 15))


if __name__ == '__main__':
    unittest.main()
