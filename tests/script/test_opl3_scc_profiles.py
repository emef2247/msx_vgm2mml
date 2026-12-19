"""Wave lanes project to OPL3 as one four-op pair per lane.

The experimental YMF262 route (owner's hardware listening,
2026-12-17) gives each SCC / APU / HuC6280 / PSG-doubling lane a
single 4-op voice in algorithm 3, with the patch derived from the
measured waveform spectrum and no waveform select written.  These
checks pin the structure only -- pair allocation, one key-on on
the primary channel, the merged pair enable, capacity omission --
never the tuned patch values.
"""
from dataclasses import replace
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
from musical_variants import _merge_pair_enable, _write, project_variant
from musical_wave_target import project_waves
from test_musical_variants import performance


def enables(rows):
    return [r['command'][2] for r in rows
            if r['command'][:2] == bytes((0x5f, 0x04)) and r['order'] != -4]


def keyon_regs(rows):
    return {(r['command'][0], r['command'][1]) for r in rows
            if r['command'][0] in (0x5e, 0x5f)
            and 0xb0 <= r['command'][1] <= 0xb8
            and r['command'][2] & 0x20}


class Opl3SccProfileTests(unittest.TestCase):
    def test_opl3_profile_places_scc_lane_on_a_four_op_pair(self):
        rows, prefix, losses, plan = project_variant(performance(), 'opl3')
        # Exactly one pair-enable write, covering pair (0,3).
        self.assertEqual(enables(rows), [0x01])
        # The voice keys on the primary channel only.
        self.assertEqual(keyon_regs(rows), {(0x5e, 0xb0)})
        # No waveform select on a single voice beyond the head
        # clear, which writes every E0h-F5h register to zero.
        self.assertFalse([r for r in rows if r['command'][0] in (0x5e, 0x5f)
                          and 0xe0 <= r['command'][1] <= 0xf5
                          and r['command'][2]])
        # 01h is LSI TEST, not a waveform-select enable: it stays
        # at zero, in both banks.
        self.assertEqual([r['command'] for r in rows
                          if r['command'][1] == 0x01
                          and r['command'][0] in (0x5e, 0x5f)],
                         [bytes((0x5e, 0x01, 0)), bytes((0x5f, 0x01, 0))])
        self.assertIn('waveform_allocation', plan)
        self.assertEqual(plan['waveform_allocation']["('scc:0', 0)"], 0)
        self.assertNotIn('scc_opl3_fits', plan)

    def test_layered_opl3_layer_carries_the_scc_projection(self):
        rows, prefix, losses, plan = project_variant(performance(), 'layered')
        layer = plan['fm_layers']['opl3']
        self.assertNotIn('unavailable', layer)
        self.assertIn('waveform_allocation', layer)
        self.assertIn("('scc:0', 0)", layer['waveform_allocation'])
        self.assertNotIn('scc_opl3_fits', layer)
        self.assertEqual(enables(rows), [0x01])

    def test_reserved_channel_breaks_its_pair(self):
        rows, losses, allocation = project_waves(
            performance(), 'opl3', 14318180, reserved={3}, force=True)
        self.assertEqual(list(allocation.values()), [1])
        self.assertEqual(enables(rows), [0x02])
        self.assertEqual(keyon_regs(rows), {(0x5e, 0xb1)})

    def test_six_pairs_then_explicit_omission(self):
        p = performance()
        units = tuple(replace(p.units[0], unit_id=f'u{ch}', channel=ch)
                      for ch in range(7))
        rows, losses, allocation = project_waves(
            replace(p, units=units), 'opl3', 14318180, force=True)
        self.assertEqual(sorted(allocation.values()), [0, 1, 2, 9, 10, 11])
        self.assertEqual(losses['wave_channel_capacity_units_omitted'], 1)
        self.assertEqual(enables(rows), [0x3f])

    def test_pair_enable_merges_fm_and_wave_masks(self):
        def row(mask):
            return dict(sample=0, order=-2, command=bytes((0x5f, 0x04, mask)))
        merged = _merge_pair_enable([row(0x01), row(0x18)])
        self.assertEqual([r['command'] for r in merged],
                         [bytes((0x5f, 0x04, 0x19))])

    def test_waveform_change_inside_gate_does_not_retrigger(self):
        p = performance()
        sine = replace(p.voices[0], voice_id='sine', parameters=(
            ('waveform_hex', bytes(
                round(127 * math.sin(i * math.tau / 32)) & 255
                for i in range(32)).hex()),))
        unit = replace(p.units[0], voice_curve=((0, 'voice'), (735, 'sine')),
                       volume_curve=((0, 15), (1470, 8)))
        rows, losses, _ = project_waves(
            replace(p, units=(unit,), voices=(*p.voices, sine)),
            'opl3', 14318180, force=True)
        # The morph and the volume step move levels (and any patch
        # register that differs), never the envelope registers or
        # the key.
        steps = [r for r in rows if r['sample'] in (735, 1470)]
        self.assertTrue(steps)
        self.assertFalse([r for r in steps
                          if 0x60 <= r['command'][1] <= 0x9f
                          or 0xb0 <= r['command'][1] <= 0xb8])
        self.assertEqual(len([r for r in rows
                              if r['command'][0] == 0x5e
                              and r['command'][1] == 0xb0
                              and r['command'][2] & 0x20]), 1)

    def test_apu_lane_doubles_when_a_pair_is_free(self):
        p = performance('nesapu', section='pulse', voice={'duty': 1})
        rows, losses, allocation = project_waves(
            p, 'opl3', 14318180, force=True)
        self.assertEqual(list(allocation.values()), [0])
        # Original pair (0,3) plus the corresponding bank-1 twin.
        self.assertEqual(enables(rows), [0x09])
        self.assertEqual(keyon_regs(rows), {(0x5e, 0xb0), (0x5f, 0xb0)})
        # WS4 reaches only the twin's sounding operators
        # (OP1/OP3/OP4); OP2 and the whole original stay WS0.
        ws = {(r['command'][0], r['command'][1], r['command'][2])
              for r in rows if 0xe0 <= r['command'][1] <= 0xf5}
        self.assertEqual(ws, {(0x5f, 0xe0, 4), (0x5f, 0xe8, 4),
                              (0x5f, 0xeb, 4)})
        # Waveform select needs no enable: LSI TEST stays zero.
        profile_rows, _, _, _ = project_variant(p, 'opl3')
        self.assertFalse([r for r in profile_rows
                          if r['command'][0] in (0x5e, 0x5f)
                          and r['command'][1] == 0x01
                          and r['command'][2]])
        pans = {(r['command'][0], r['command'][1]): r['command'][2] & 0x30
                for r in rows if 0xc0 <= r['command'][1] <= 0xc8}
        self.assertEqual(pans, {(0x5e, 0xc0): 0x10, (0x5e, 0xc3): 0x10,
                                (0x5f, 0xc0): 0x20, (0x5f, 0xc3): 0x20})

    def test_apu_twin_never_takes_a_needed_pair(self):
        p = performance('nesapu', section='pulse', voice={'duty': 1})
        units = tuple(replace(p.units[0], unit_id=f'u{ch}', channel=ch)
                      for ch in range(6))
        rows, losses, allocation = project_waves(
            replace(p, units=units), 'opl3', 14318180, force=True)
        self.assertEqual(sorted(allocation.values()), [0, 1, 2, 9, 10, 11])
        self.assertNotIn('wave_channel_capacity_units_omitted', losses)
        # Every pair is a single centered voice: no twin, no WS.
        self.assertFalse([r for r in rows if 0xe0 <= r['command'][1] <= 0xf5])
        pans = {r['command'][2] & 0x30 for r in rows
                if 0xc0 <= r['command'][1] <= 0xc8}
        self.assertEqual(pans, {0x30})

    def test_head_init_covers_the_documented_map_once(self):
        rows, _, _, _ = project_variant(performance(), 'opl3')
        rows = sorted(rows, key=lambda r: (r['sample'], r['order']))
        init = [r['command'] for r in rows if r.get('opl3_init')]
        expected = [bytes((0x5f, 0x05, 1)), bytes((0x5f, 0x04, 0)),
                    bytes((0x5e, 0x01, 0)), bytes((0x5f, 0x01, 0)),
                    bytes((0x5e, 0x02, 0)), bytes((0x5e, 0x03, 0)),
                    bytes((0x5e, 0x04, 0x80)), bytes((0x5e, 0x04, 0x60)),
                    bytes((0x5e, 0x08, 0))]
        slots = list(range(6)) + list(range(8, 14)) + list(range(16, 22))
        for cmd in (0x5e, 0x5f):
            groups = [(range(0xb0, 0xb9), 0)]
            if cmd == 0x5e:
                groups.append(((0xbd,), 0))
            groups += [([0x40 + o for o in slots], 63),
                       ([0x20 + o for o in slots], 0),
                       ([0x60 + o for o in slots], 0),
                       ([0x80 + o for o in slots], 0),
                       (range(0xa0, 0xa9), 0), (range(0xc0, 0xc9), 0),
                       ([0xe0 + o for o in slots], 0)]
            for registers, value in groups:
                expected += [bytes((cmd, reg, value)) for reg in registers]
        expected.append(bytes((0x5f, 0x04, 0x01)))
        # 245 writes: every register the map defines, each once,
        # and nothing the map does not define.
        self.assertEqual(len(init), 245)
        self.assertEqual(init, expected)

    def test_init_is_paced_before_musical_zero(self):
        p = replace(performance(), song_loop_sample=1000)
        rows, prefix, _, _ = project_variant(p, 'opl3')
        musical = [(r['sample'], r['command']) for r in rows
                   if not r.get('opl3_init')]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'paced.vgm'
            written = _write(p, rows, prefix, path)
            raw = path.read_bytes()
        init = [r for r in written if r.get('opl3_init')]
        # Two resync dummies, then the 245-write init, one write
        # per sample at most: no burst survives anywhere.
        self.assertEqual(len(init), 247)
        self.assertTrue(all(r['emitted'] for r in init))
        samples = [r['sample'] for r in init]
        self.assertEqual(samples, sorted(set(samples)))
        gaps = [b - a for a, b in zip(samples, samples[1:])]
        # 1 ms (45 samples) between init writes, dummies included.
        self.assertTrue(all(g >= 45 for g in gaps))
        # NEW stands alone briefly; the final 104h gets 50 ms
        # (2205 samples) on each side.
        new = next(i for i, r in enumerate(init)
                   if r['command'] == bytes((0x5f, 0x05, 1)))
        self.assertGreaterEqual(gaps[new - 1], 89)
        self.assertGreaterEqual(gaps[new], 89)
        self.assertEqual(gaps[-1], 2205)
        self.assertEqual(init[-1]['command'], bytes((0x5f, 0x04, 0x01)))
        # Musical rows keep their times relative to musical zero,
        # which sits one isolation gap after the final 104h, and
        # the loop still spans the musical loop.
        zero = init[-1]['sample'] + 2205
        shifted = [(r['sample'] - zero, r['command']) for r in written
                   if not r.get('opl3_init')]
        self.assertEqual(sorted(shifted), sorted(musical))
        self.assertEqual(struct.unpack_from('<I', raw, 0x18)[0],
                         p.end_sample + zero)
        self.assertEqual(struct.unpack_from('<I', raw, 0x20)[0],
                         p.end_sample - 1000)

    def test_tick_setups_group_before_pitch_and_keys(self):
        p = performance()
        units = tuple(replace(p.units[0], unit_id=f'u{ch}', channel=ch)
                      for ch in range(3))
        rows, _, _ = project_waves(replace(p, units=units), 'opl3',
                                   14318180, force=True)
        tick = [r for r in sorted(rows, key=lambda r: (r['sample'], r['order']))
                if r['sample'] == 0 and r['order'] > -2]
        pitch = [i for i, r in enumerate(tick)
                 if 0xa0 <= r['command'][1] <= 0xb8]
        # All three lanes' setup lands first; the A0/B0 writes
        # close the tick together instead of trailing setups.
        self.assertEqual(pitch, list(range(len(tick) - 6, len(tick))))

    def test_projection_is_deterministic(self):
        first = project_variant(performance(), 'opl3')
        second = project_variant(performance(), 'opl3')
        self.assertEqual([r['command'] for r in first[0]],
                         [r['command'] for r in second[0]])


if __name__ == '__main__':
    unittest.main()
