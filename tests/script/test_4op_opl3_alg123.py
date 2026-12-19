"""Candidate 2 through: the unmatched input drops and the source chain remains.

This is the one test that differs between the three candidate
branches, because the ALG_1_3 table is the one thing they differ
in.  The shared projection is covered by test_4op_opl3_target.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
sys.path.insert(0, str(ROOT / 'tests' / 'script'))
from musical_4op_opl3_target import ALG_1_3, VARIANT, project_4op_opl3
from test_4op_opl3_target import performance, registers, unit, voice

SHAPES = {1: 0, 2: 0, 3: 0}
MUTED = {1: (0,), 2: (0,), 3: (0, 1)}
# Operator register offsets for a group on channels 0 and 3, in
# op1..op4 order, which is logical M1, C1, M2, C2 on every branch.
OFFSETS = (0, 3, 8, 11)


class Algorithms123Tests(unittest.TestCase):
    def test_the_candidate_table_and_what_the_chip_receives(self):
        self.assertEqual(VARIANT, 'cand2_through')
        self.assertEqual({a: shape for a, (shape, _) in ALG_1_3.items()},
                         SHAPES)
        for algorithm in (1, 2, 3):
            rows, _, _ = project_4op_opl3(performance(
                [unit()], [voice(algorithm=algorithm)]))
            at = registers(rows, 10)
            shape = ((at[(0x5e, 0xc0)] & 1) << 1) | (at[(0x5e, 0xc3)] & 1)
            self.assertEqual(shape, SHAPES[algorithm])
            for logical, offset in enumerate(OFFSETS):
                level = at[(0x5e, 0x40 + offset)]
                if logical in MUTED[algorithm]:
                    self.assertEqual(level, 63)
                    self.assertEqual(at[(0x5e, 0x60 + offset)], 0)
                else:
                    self.assertLess(level, 63)
            # Feedback survives only while M1 sounds on op1.
            self.assertEqual((at[(0x5e, 0xc0)] >> 1) & 7,
                             0 if 0 in MUTED[algorithm] else 5)
            # C2 keys on the primary whatever the candidate does.
            self.assertTrue(at[(0x5e, 0xb0)] & 0x20)


if __name__ == '__main__':
    unittest.main()
