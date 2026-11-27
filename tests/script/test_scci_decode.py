"""K052539 (SCC-I) waveform decode: channel 5 owns its waveform RAM.

The variant is the header clock's top bit (the same flag libvgm
turns into the core's mode_plus).  On the K051649 the waveform
window at 0x60 and above is the RAM shared by channels 4 and 5,
so the same write stream must decode differently per variant.
"""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'py'))

from scc import build_segments
from vgm_reader import parse_vgm

WAVE_B = bytes(range(64, 96)).hex()
WAVE_C = bytes(range(128, 160)).hex()


def _synth(path, scc_i):
    body = bytearray()

    def w(port, reg, val):
        body.extend((0xD2, port, reg, val))

    for i in range(32):
        w(0, i, i)                    # channel 1 waveform
        w(0, 0x60 + i, 64 + i)        # channel 4 window
        w(0, 0x80 + i, 128 + i)       # channel 5 window (SCC-I)
    for ch, period in ((3, 0x123), (4, 0x145)):
        w(1, 2 * ch, period & 0xFF)
        w(1, 2 * ch + 1, period >> 8)
        w(2, ch, 15)
    w(3, 0, 0b11000)
    body.extend((0x61, 0xE8, 0x03))
    w(3, 0, 0)
    body.append(0x66)
    header = bytearray(0x100)
    header[0:4] = b'Vgm '
    struct.pack_into('<I', header, 0x08, 0x171)
    struct.pack_into('<I', header, 0x18, 1000)
    struct.pack_into('<I', header, 0x34, 0x100 - 0x34)
    clock = 3579545 | (0x80000000 if scc_i else 0)
    struct.pack_into('<I', header, 0x9C, clock)
    struct.pack_into('<I', header, 0x04, 0x100 + len(body) - 4)
    Path(path).write_bytes(bytes(header) + bytes(body))


def _channel_waves(path):
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        paths = parse_vgm(str(path), tmp)
        analysis = build_segments(paths[3], tmp, stem=Path(path).stem)
    return {ch: {s.waveform_hex for s in analysis.segments.get(ch, [])
                 if s.waveform_hex}
            for ch in (3, 4)}


class SccIDecodeTest(unittest.TestCase):
    def test_scci_channel5_has_own_waveform(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            path = Path(tmp) / 'synth.vgm'
            _synth(path, scc_i=True)
            waves = _channel_waves(path)
        self.assertEqual(waves[3], {WAVE_B})
        self.assertEqual(waves[4], {WAVE_C})

    def test_k051649_channels4_5_share_waveform(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            path = Path(tmp) / 'synth.vgm'
            _synth(path, scc_i=False)
            waves = _channel_waves(path)
        # The 0x80 window also writes the shared RAM on the
        # K051649, so its later write (WAVE_C) wins for both.
        self.assertEqual(waves[3], {WAVE_C})
        self.assertEqual(waves[4], {WAVE_C})


if __name__ == '__main__':
    unittest.main()
