"""The OPM and OPNA get a minimal paced init before musical zero.

The YMF262 learned this the hard way on hardware: a mode write
in a file-head burst lands only about half the time, and the
music then plays through whatever the previous song left behind
(owner, 2026-12-18).  The OPNA's 29h used to sit unpaced at
sample 0 in exactly that position, and neither chip had any
init at all beyond it.  These checks pin the shape -- what the
init contains, the one preparation every chip shares, the quiet
around 29h and the final 104h, and the music keeping its own
times -- not any tuned value, because there isn't one here.
"""
from dataclasses import replace
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'py'))
from native_music import NativeDevice, NativeUnit, NativeVoice
from musical_variants import _is_init, _write, project_variant
from test_musical_fm_target import performance as fm_performance
from test_musical_variants import performance as wave_performance
from test_musical_dual_pcm import asset, performance as pcm_performance
from test_opllrhythm_profile import performance as opll_performance


def written(p, profile, **options):
    rows, prefix, _, _ = project_variant(p, profile, **options)
    musical = sorted((r['sample'], r['command']) for r in rows
                     if not _is_init(r))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'init.vgm'
        rows = _write(p, rows, prefix, path)
        raw = path.read_bytes()
    return rows, raw, musical


def preparation(rows):
    return sorted((r for r in rows if _is_init(r)),
                  key=lambda r: r['sample'])


class FmInitTests(unittest.TestCase):
    def test_opm_init_is_minimal_and_documented(self):
        rows, _, _, _ = project_variant(fm_performance(), 'sfg01')
        init = [r['command'] for r in rows if r.get('fm_init') == 'opm']
        expected = [bytes((0x54, 0x14, 0x30)), bytes((0x54, 0x14, 0)),
                    bytes((0x54, 0x0f, 0))]
        expected += [bytes((0x54, 0x08, ch)) for ch in range(8)]
        expected += [bytes((0x54, reg, 0x7f)) for reg in range(0x60, 0x80)]
        # Both 19h latches: AMD (bit 7 clear) and PMD (bit 7 set).
        expected += [bytes((0x54, 0x19, 0)), bytes((0x54, 0x19, 0x80)),
                     bytes((0x54, 0x18, 0)), bytes((0x54, 0x01, 0))]
        self.assertEqual(init, expected)
        # No 1Bh: its CT bits drive cartridge pins.
        self.assertFalse([c for c in init if c[1] == 0x1b])

    def test_opna_init_enables_six_channels_before_the_key_offs(self):
        rows, _, _, _ = project_variant(fm_performance(), 'makoto')
        init = [r['command'] for r in rows if r.get('fm_init') == 'opna']
        expected = [bytes((0x56, 0x27, 0x30)), bytes((0x56, 0x27, 0)),
                    bytes((0x56, 0x29, 0x80)),
                    bytes((0x56, 0x10, 0xbf)), bytes((0x56, 0x11, 0x3f)),
                    bytes((0x57, 0x0b, 0)),
                    bytes((0x57, 0x0c, 0xff)), bytes((0x57, 0x0d, 0xff))]
        expected += [bytes((0x56, 0x28, ch)) for ch in (0, 1, 2, 4, 5, 6)]
        expected += [bytes((cmd, reg, 0x7f)) for cmd in (0x56, 0x57)
                     for reg in range(0x40, 0x4f) if reg % 4 != 3]
        expected += [bytes((0x56, reg, value)) for reg, value in
                     ((8, 0), (9, 0), (0x0a, 0), (7, 0x3f), (0x22, 0),
                      (0x24, 0), (0x25, 0), (0x26, 0), (0x2d, 0))]
        self.assertEqual(init, expected)
        # The manual makes 29h a prerequisite for channels 4-6,
        # so it precedes their key-offs; the prescaler closes.
        self.assertLess(init.index(bytes((0x56, 0x29, 0x80))),
                        init.index(bytes((0x56, 0x28, 4))))
        self.assertEqual(init[-1], bytes((0x56, 0x2d, 0)))
        # No ADPCM reset and no LSI test.
        self.assertFalse([c for c in init if c[:2] in
                          (bytes((0x57, 0)), bytes((0x56, 0x21)),
                           bytes((0x56, 0x12)))])
        # The rhythm total level is the documented maximum: the
        # manual gives 11h D5-D0 only (64 steps of 0.75 dB, all
        # ones at 0 dB), so 3Fh and not FFh.  It follows the dump,
        # so raising it can't unmute a previous rhythm tail.
        self.assertEqual([c for c in init if c[:2] == bytes((0x56, 0x11))],
                         [bytes((0x56, 0x11, 0x3f))])
        self.assertLess(init.index(bytes((0x56, 0x10, 0xbf))),
                        init.index(bytes((0x56, 0x11, 0x3f))))

    def test_native_adpcm_without_a_level_is_not_silently_muted(self):
        # A preserved native ADPCM lane that never writes 0Bh
        # relied on the cartridge's prior state.  The init must
        # record that and leave the level alone, while the limit
        # still returns to its reset value either way.
        import fm_init
        self.assertTrue(fm_init.adpcm_b_without_level(
            [bytes((0x57, 0x00, 0xa0)), bytes((0x56, 0x28, 0))]))
        self.assertFalse(fm_init.adpcm_b_without_level(
            [bytes((0x57, 0x0b, 0xff)), bytes((0x57, 0x00, 0xa0))]))
        self.assertFalse(fm_init.adpcm_b_without_level(
            [bytes((0x56, 0x28, 0))]))
        section = fm_init.opna_commands(adpcm_level=False)
        self.assertFalse([c for c in section if c[:2] == bytes((0x57, 0x0b))])
        self.assertIn(bytes((0x57, 0x0c, 0xff)), section)
        self.assertIn(bytes((0x57, 0x0d, 0xff)), section)
        # Dropping the ADPCM level doesn't drop the rhythm level:
        # maximum keeps an unobserved rhythm audible, where an
        # invented ADPCM level could only mute one.
        self.assertIn(bytes((0x56, 0x11, 0x3f)), section)
        # And the variant exit actually takes that branch for a
        # preserved packet lane with no level write.
        from native_music import NativePacket
        packet = NativePacket('adpcm', 10, 0, bytes((0x57, 0, 0xa0)).hex(),
                              'opna', 'adpcm_b_register')
        rows, _, losses, _ = project_variant(
            replace(fm_performance(), pcm_packets=(packet,)), 'makoto')
        self.assertEqual(losses[fm_init.ADPCM_LEVEL_LOSS], 1)
        self.assertFalse([r for r in rows if r.get('fm_init') == 'opna'
                          and r['command'][:2] == bytes((0x57, 0x0b))])

    def test_each_y8950_unit_gets_its_own_minimal_init(self):
        # Two PCM-only MSX-AUDIO units: neither FM section is
        # written by the music, so before this init whatever the
        # previous song left keyed on sounded through the whole
        # file.  Content triggers each unit separately.
        p = pcm_performance([asset('a', 0, 4000, 1),
                             asset('b', 1000, 5000, 2)])
        rows, _, musical = written(p, 'msxaudio_msxaudio')
        init = preparation(rows)
        self.assertTrue(all(r['emitted'] for r in init))
        for chip, command in (('y8950', 0x5c), ('y8950_2', 0xac)):
            section = [r['command'] for r in init
                       if r.get('fm_init') == chip
                       and r['reason'] != 'receiver resync dummy']
            expected = [bytes((command, 0x01, 0)),
                        bytes((command, 0xbd, 0))]
            expected += [bytes((command, 0xb0 + ch, 0)) for ch in range(9)]
            expected += [bytes((command, 0x40 + slot, 0x3f))
                         for slot in (*range(6), *range(8, 14),
                                      *range(16, 22))]
            expected += [bytes((command, reg, value)) for reg, value in
                         ((0x12, 0), (7, 1), (7, 0), (2, 0), (3, 0),
                          (4, 0x80), (4, 0x78), (8, 0))]
            self.assertEqual(section, expected, chip)
            self.assertEqual(len(section), 37, chip)
            # No keyboard or I/O ports, no ADPCM data buffer, and
            # nothing past the documented map (no E0h on this chip).
            self.assertFalse([c for c in section
                              if c[1] in (5, 6, 0x0f, 0x18, 0x19)
                              or c[1] >= 0xe0], chip)
        # Plain 1 ms spacing, no isolation: every value is a clear.
        gaps = [b['sample'] - a['sample'] for a, b in zip(init, init[1:])]
        self.assertEqual(set(gaps), {45})
        zero = init[-1]['sample'] + 45
        self.assertEqual(sorted((r['sample'] - zero, r['command'])
                                for r in rows if not _is_init(r)), musical)

    def test_silent_y8950_stays_out_of_the_preparation(self):
        rows, _, _, _ = project_variant(fm_performance(), 'sfg01')
        self.assertFalse([r for r in rows
                          if r.get('fm_init', '').startswith('y8950')])

    def test_opll_is_silenced_at_the_head_of_the_preparation(self):
        # A rhythm-only OPLL lane never keys the melody off, so a
        # previous song's melody could sound through the whole
        # file.  The OPLL section comes first, ahead of the OPM.
        rows, _, musical = written(opll_performance(),
                                   'sfg01_opllrhythm', force=True)
        init = preparation(rows)
        section = [r for r in init if r.get('fm_init') == 'opll'
                   and r['reason'] != 'receiver resync dummy']
        self.assertEqual([r['command'] for r in section],
                         [bytes((0x51, 0x0e, 0))]
                         + [bytes((0x51, 0x20 + ch, 0)) for ch in range(9)]
                         + [bytes((0x51, 0x30 + ch, 0xff))
                            for ch in range(9)])
        self.assertLess(max(r['sample'] for r in section),
                        min(r['sample'] for r in init
                            if r.get('fm_init') == 'opm'
                            and r['reason'] != 'receiver resync dummy'))
        zero = init[-1]['sample'] + 45
        self.assertEqual(sorted((r['sample'] - zero, r['command'])
                                for r in rows if not _is_init(r)), musical)

    def test_one_preparation_paces_every_chip_before_musical_zero(self):
        p = replace(wave_performance(), song_loop_sample=1000)
        rows, raw, musical = written(p, 'layered', force=True)
        init = preparation(rows)
        self.assertTrue(all(r['emitted'] for r in init))
        samples = [r['sample'] for r in init]
        self.assertEqual(samples, sorted(set(samples)))
        gaps = [b - a for a, b in zip(samples, samples[1:])]
        self.assertTrue(all(g >= 45 for g in gaps))
        # OPM, then OPNA, then the OPL3 last, so the final 104h
        # keeps the exact form measured working on hardware.
        chips = [('opm' if r['command'][0] == 0x54 else
                  'opna' if r['command'][0] in (0x56, 0x57) else 'opl3')
                 for r in init]
        self.assertEqual(chips, sorted(chips, key=('opm', 'opna',
                                                   'opl3').index))
        self.assertEqual(init[-1]['command'][:2], bytes((0x5f, 0x04)))
        # 29h and the final 104h each get 50 ms of quiet both sides.
        mode = next(i for i, r in enumerate(init)
                    if r['command'] == bytes((0x56, 0x29, 0x80)))
        self.assertEqual((gaps[mode - 1], gaps[mode]), (2205, 2205))
        self.assertEqual(gaps[-1], 2205)
        zero = init[-1]['sample'] + 2205
        shifted = sorted((r['sample'] - zero, r['command']) for r in rows
                         if not _is_init(r))
        self.assertEqual(shifted, musical)
        self.assertEqual(struct.unpack_from('<I', raw, 0x18)[0],
                         p.end_sample + zero)
        self.assertEqual(struct.unpack_from('<I', raw, 0x20)[0],
                         p.end_sample - 1000)

    def test_opna_alone_still_isolates_29h(self):
        rows, _, musical = written(fm_performance(), 'makoto')
        init = preparation(rows)
        gaps = [b['sample'] - a['sample'] for a, b in zip(init, init[1:])]
        mode = next(i for i, r in enumerate(init)
                    if r['command'] == bytes((0x56, 0x29, 0x80)))
        self.assertEqual((gaps[mode - 1], gaps[mode]), (2205, 2205))
        # Isolation belongs to the register, not the position:
        # the music follows the prescaler write by one gap.
        zero = init[-1]['sample'] + 45
        self.assertEqual(sorted((r['sample'] - zero, r['command'])
                                for r in rows if not _is_init(r)), musical)

    def test_init_value_repeated_in_the_music_still_reaches_the_chip(self):
        # The init mutes every OPM TL at 7Fh.  A first-tick voice
        # that wants 7Fh itself must still emit it: the dedup
        # cache forgets the preparation at musical zero, exactly
        # as it forgets the intro at the loop point.
        p = fm_performance()
        rows, prefix, _, _ = project_variant(p, 'sfg01')
        rows.append(dict(sample=0, order=-1, command=bytes((0x54, 0x60, 0x7f)),
                         unit_id='', device_id='', source_indices=(),
                         reason='authored first-tick muted TL'))
        with tempfile.TemporaryDirectory() as tmp:
            rows = _write(p, rows, prefix, Path(tmp) / 'dedup.vgm')
        authored = next(r for r in rows
                        if r['reason'].startswith('authored'))
        self.assertTrue(authored['emitted'])

    def test_a_song_rhythm_level_wins_over_the_init_maximum(self):
        # The preparation sets 11h to 3Fh so a native song that
        # never writes it doesn't inherit the previous song's
        # rhythm level.  A song that does write it must keep its
        # own level, including when that level happens to equal
        # the init's: 11h sits outside the state-dedup ranges, and
        # the cache forgets the preparation at musical zero anyway.
        from native_imports.vgm_timing import command_times
        p = fm_performance()
        for value in (0x21, 0x3f):
            rows, prefix, _, _ = project_variant(p, 'makoto')
            rows.append(dict(sample=0, order=-1,
                             command=bytes((0x56, 0x11, value)),
                             unit_id='', device_id='', source_indices=(),
                             reason='authored rhythm total level'))
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'rhythm.vgm'
                rows = _write(p, rows, prefix, path)
                raw = path.read_bytes()
            zero = preparation(rows)[-1]['sample'] + 45
            levels = [(e.vgmticks, raw[e.address + 2])
                      for e in command_times(raw)
                      if e.command == 0x56 and raw[e.address + 1] == 0x11]
            # Read from the bytes, not the rows: the init maximum
            # first, then the song's own write at musical zero.
            self.assertEqual(len(levels), 2, value)
            self.assertLess(levels[0][0], zero)
            self.assertEqual(levels[0][1], 0x3f)
            self.assertEqual(levels[1], (zero, value))
        # The target writer has no dedup at all, and it shares the
        # same preparation, so the same order has to come out.
        from opn2_target_vgm import write_vgm
        rows = [dict(source_vgmticks=0, source_event_id=1,
                     target_command=0x56, target_register=0x11,
                     target_data=0x3f),
                dict(source_vgmticks=500, source_event_id=2,
                     target_command=0x56, target_register=0x10,
                     target_data=1)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'target.vgm'
            info = write_vgm(rows, path, end=3000)
            raw = path.read_bytes()
        levels = [(e.vgmticks, raw[e.address + 2])
                  for e in command_times(raw)
                  if e.command == 0x56 and raw[e.address + 1] == 0x11]
        self.assertEqual(len(levels), 2)
        self.assertLess(levels[0][0], info['samples'])
        self.assertEqual(levels[1], (info['samples'], 0x3f))

    def test_empty_opl3_layer_takes_its_init_with_it(self):
        # A PSG-only source: the layered OPL3 layer projects
        # nothing, so the file must neither initialize nor even
        # declare the YMF262.  The old order-based empty check
        # could not see this, because the init rows themselves
        # counted as content.
        psg = NativeDevice('psg:0', 'psg', 0, 1789773)
        voice = NativeVoice('psgvoice', 'psg:0', 'tone',
                            (('mode', 1), ('hardware_envelope', False)))
        tone = NativeUnit('psgunit', 'psg:0', 'tone', 0, 0, 4410,
                          ((0, 440.),), ((0, 12),), ((0, 'psgvoice'),))
        from native_music import NativePerformance
        p = NativePerformance((psg,), (tone,), (), (voice,), (), (),
                              4410, '', '')
        for profile in ('layered', 'opl3'):
            rows, raw, _ = written(p, profile, force=True)
            self.assertFalse([r for r in rows
                              if r['command'][0] in (0x5e, 0x5f)], profile)
            self.assertEqual(struct.unpack_from('<I', raw, 0x5c)[0], 0,
                             profile)

    def test_target_writer_prepares_the_same_chips_and_keeps_source_identity(self):
        # opn2_target_vgm.write_vgm serves export_opn2_vgm.py and
        # the OPM/OPNA/DCSG converters, and it had no preparation
        # at all: an OPNA file from a YM2612 source never wrote
        # 29h anywhere.  The music, the end and the loop shift
        # together in file time, while the rows keep the source
        # samples and event ids the writes CSVs are evidence for.
        from opn2_target_vgm import write_vgm
        from native_imports.vgm_timing import command_times
        def row(at, event, command, reg, data):
            return dict(source_vgmticks=at, source_event_id=event,
                        target_command=command, target_register=reg,
                        target_data=data)
        rows = [row(0, 1, 0x56, 0x28, 0xf0),      # OPNA FM at the head
                row(0, 2, 0xa0, 8, 15),           # PSG beside it
                row(500, 3, 0x5c, 0xb0, 0x20),    # Y8950 DAC lane
                row(1000, 4, 0x56, 0x28, 0),      # loop tick, before it
                row(1000, 5, 0x56, 0x28, 0xf1),   # loop tick, first inside
                row(2000, 6, 0x56, 0x28, 1)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'target.vgm'
            info = write_vgm(rows, path, end=3000, loop_start=1000,
                             loop_event_id=5)
            raw = path.read_bytes()
        self.assertEqual(info['chips'], ['psg', 'opna', 'y8950'])
        events = [(e.vgmticks, raw[e.address:e.address + 3], e.address)
                  for e in command_times(raw)
                  if e.command in (0x54, 0xa0, 0x56, 0x57, 0x5c)]
        preroll = info['samples']
        init, music = events[:info['writes']], events[info['writes']:]
        # 29h exists now, isolated, and no music stands before zero.
        mode = next(i for i, (_, c, _) in enumerate(init)
                    if c == bytes((0x56, 0x29, 0x80)))
        self.assertEqual((init[mode][0] - init[mode - 1][0],
                          init[mode + 1][0] - init[mode][0]), (2205, 2205))
        self.assertTrue(all(at < preroll for at, _, _ in init))
        self.assertEqual([(at - preroll, c) for at, c, _ in music],
                         [(r['source_vgmticks'],
                           bytes((r['target_command'], r['target_register'],
                                  r['target_data']))) for r in rows])
        # The rows still describe the source, not the file.
        self.assertEqual([r['source_vgmticks'] for r in rows],
                         [0, 0, 500, 1000, 1000, 2000])
        # Total grows by the preparation; the loop keeps its
        # length and its event boundary at the shared tick.
        self.assertEqual(struct.unpack_from('<I', raw, 0x18)[0], 3000 + preroll)
        self.assertEqual(struct.unpack_from('<I', raw, 0x20)[0], 2000)
        loop_address = struct.unpack_from('<I', raw, 0x1c)[0] + 0x1c
        self.assertEqual(loop_address, music[4][2])

    def test_target_writer_leaves_a_psg_only_file_alone(self):
        from opn2_target_vgm import write_vgm
        rows = [dict(source_vgmticks=0, source_event_id=1, target_command=0xa0,
                     target_register=8, target_data=15)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'psg.vgm'
            info = write_vgm(rows, path, end=4410)
            raw = path.read_bytes()
        self.assertEqual(info, dict(samples=0, writes=0, chips=[], losses={}))
        self.assertEqual(struct.unpack_from('<I', raw, 0x18)[0], 4410)

    def test_psg_and_scc_close_only_when_a_preparation_exists(self):
        # Past FM on purpose, in its own commit: the preparation
        # is long enough to hear the previous song through, but a
        # file without one keeps its exact old bytes because its
        # first musical write already carries full state.
        psg = wave_performance('psg', voice={'mode': 1,
                                             'hardware_envelope': False})
        rows, _, _ = written(psg, 'psg_layered', force=True)
        init = preparation(rows)
        mute = [r['command'] for r in init if r.get('fm_init') == 'psg']
        self.assertEqual(mute, [bytes((0xa0, reg, value)) for reg, value in
                                ((8, 0), (9, 0), (10, 0), (7, 0x3f))])
        self.assertLess(max(r['sample'] for r in init
                            if r.get('fm_init') == 'psg'),
                        min(r['sample'] for r in init
                            if r.get('fm_init') == 'opm'
                            and r['reason'] != 'receiver resync dummy'))
        rows, _, _ = written(wave_performance(), 'scc_layered', force=True)
        init = preparation(rows)
        self.assertTrue(all(r['emitted'] for r in init))
        self.assertEqual([r['command'] for r in init
                          if r.get('fm_init') == 'scc'],
                         [bytes((0xd2, 3, 0, 0))]
                         + [bytes((0xd2, 2, ch, 0)) for ch in range(5)])
        # The OPL3 still closes it, whatever closed at the head.
        self.assertEqual(init[-1]['command'][:2], bytes((0x5f, 0x04)))
        for profile in ('layered', 'opl3'):
            rows, _, _ = written(psg, profile, force=True)
            self.assertFalse([r for r in rows if _is_init(r)], profile)


if __name__ == '__main__':
    unittest.main()
