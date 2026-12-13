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


def emitted_events(path):
    """(sample, reg, val) for every OPL3 write in a written variant."""
    data = Path(path).read_bytes()
    pos = 256
    sample = 0
    events = []
    while pos < len(data):
        cmd = data[pos]
        pos += 1
        if cmd == 0x66:
            break
        if cmd in (0x5e, 0x5f):
            events.append((sample, data[pos], data[pos + 1]))
            pos += 2
        elif cmd == 0x61:
            sample += int.from_bytes(data[pos:pos + 2], 'little')
            pos += 2
        elif cmd == 0x62:
            sample += 735
        elif cmd == 0x63:
            sample += 882
        elif 0x70 <= cmd <= 0x7f:
            sample += (cmd & 0xf) + 1
        else:
            raise AssertionError(f'unexpected command {cmd:#x}')
    return events


class Opl3KeyonWaitTest(unittest.TestCase):
    def write(self, rows, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'out.vgm'
            _write(Perf(), rows, b'', path, **kwargs)
            return emitted_events(path)

    def test_keyon_pair_waits_after_setup(self):
        events = self.write([
            row(0, 0, 0x20, 0x01),
            row(0, 1, 0xa0, 0x10),
            row(0, 2, 0xb0, 0x34),
            row(200, 0, 0xb0, 0x14),
        ], opl3_keyon_wait=16)
        self.assertEqual(events, [
            (0, 0x20, 0x01), (16, 0xa0, 0x10), (16, 0xb0, 0x34),
            (200, 0xb0, 0x14),
        ])

    def test_off_to_on_minimum_interval(self):
        events = self.write([
            row(0, 0, 0xa0, 0x10),
            row(0, 1, 0xb0, 0x34),
            row(100, 0, 0xb0, 0x14),
            row(104, 0, 0xa0, 0x20),
            row(104, 1, 0xb0, 0x34),
            row(300, 0, 0xb0, 0x14),
        ], opl3_keyon_wait=16)
        self.assertEqual(events, [
            (16, 0xa0, 0x10), (16, 0xb0, 0x34),
            (100, 0xb0, 0x14),
            (120, 0xa0, 0x20), (120, 0xb0, 0x34),
            (300, 0xb0, 0x14),
        ])

    def test_wait_zero_disables(self):
        events = self.write([
            row(0, 0, 0xa0, 0x10),
            row(0, 1, 0xb0, 0x34),
            row(200, 0, 0xb0, 0x14),
        ], opl3_keyon_wait=0)
        self.assertEqual(events, [
            (0, 0xa0, 0x10), (0, 0xb0, 0x34), (200, 0xb0, 0x14),
        ])

    def test_pair_never_crosses_next_b0(self):
        events = self.write([
            row(0, 0, 0xa0, 0x10),
            row(0, 1, 0xb0, 0x34),
            row(8, 0, 0xb0, 0x14),
        ], opl3_keyon_wait=16)
        self.assertEqual(events, [
            (8, 0xa0, 0x10), (8, 0xb0, 0x34), (8, 0xb0, 0x14),
        ])


if __name__ == '__main__':
    unittest.main()
