"""OPL3 A0/B0 pairs survive the variant writer's state dedup.

On real OPL3 hardware a key-on whose F-number LSB partner was dropped
as a duplicate can sound at a stale pitch (the failure behind
eseopl3patcher's A0/B0 alignment).  The writer must emit every A0 row
that stands next to a same-sample B0 row for its channel, while still
deduplicating unpaired repeats.
"""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
from musical_variants import _write


class Perf:
    song_loop_sample = None
    end_sample = 400
    metadata = {}


def row(sample, order, reg, val):
    return {'sample': sample, 'order': order,
            'command': bytes((0x5e, reg, val))}


class Opl3FnumPairingTest(unittest.TestCase):
    def test_paired_a0_rows_are_emitted(self):
        rows = [
            row(0, 0, 0x20, 0x01),            # operator setup
            row(0, 1, 0xa0, 0x10),            # A0
            row(0, 2, 0xb0, 0x34),            # B0 key-on
            row(100, 0, 0xb0, 0x14),          # B0 key-off
            row(100, 1, 0xa0, 0x10),          # A0 after key-off (B->A)
            row(200, 0, 0xa0, 0x10),          # A0 before key-on (A->B)
            row(200, 1, 0xb0, 0x34),          # B0 key-on, same pitch
            row(300, 0, 0xa0, 0x10),          # unpaired repeat
            row(300, 1, 0x20, 0x01),          # unpaired operator repeat
        ]
        with tempfile.TemporaryDirectory() as tmp:
            _write(Perf(), rows, b'', Path(tmp) / 'out.vgm')
        emitted = [(r['sample'], r['command'][1]) for r in rows if r['emitted']]
        self.assertEqual(emitted, [
            (0, 0x20), (0, 0xa0), (0, 0xb0),
            (100, 0xb0), (100, 0xa0),
            (200, 0xa0), (200, 0xb0),
        ])


if __name__ == '__main__':
    unittest.main()
