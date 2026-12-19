"""Score-layer boundaries as musical-layer auxiliary evidence (PSG/SCC).

The PSG/SCC score layer (psg_scc_performance) partitions gates into
score notes at articulation boundaries (volume_rise, pitch_write,
...).  Legacy native units retain only the audibility gate, so the
wave projection plays through those boundaries legato.  With
legacy_score_boundaries enabled, build_native_performance carries
each gate's interior boundaries on the unit as a 'score_boundaries'
parameter, and project_waves re-articulates there (key-off, then
key-on at the same sample) on every FM arm.  Without the option the
unit parameters and the projection are exactly the legacy ones.

The same evidence is judged for NES APU/FDS and HuC6280 wave gates
from the units' own segment states (no score layer exists there):
pitch_write is any interior period/frequency change, settings_change
a duty or waveform change, and volume_rise a level rise under the
channel's immediate level control (constant volume, fixed gain, or
the HuC effective level); envelope motion is not an articulation.

Exceptions (owner, 2026-12-16): the YMF262 projections -- the opl3
profile and the opl3 layer of the layered stack -- render wave
voices without the boundaries.  On APU sources a boundary can land
within a frame of a gate edge and shred the gate into sub-frame
slivers, which the YMF262 EG makes audible as crackle; the OPM /
OPNA projections keep the re-articulations.  The Y8950 projections
-- the msxaudio profile and the y8950 layer of the layered stack --
are exempt for the same reason: with the boundaries the phrase
tails drag on the chip.
"""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'py')]
from chip_segments import PsgSegment, SccSegment
from native_music import (NativeDevice, NativePerformance, NativeUnit,
                          NativeVoice)
from native_source_music import _legacy_units, build_native_performance
from musical_wave_target import project_waves
from psg_scc_performance import analyze


def psg(tick=0, length=2, **kwargs):
    values = dict(ev_type='v', time=0.0, ch=0, ticks=tick, l=length,
                  tone_period=100, volume=12, octave=4, scale='c', volume_delta=0,
                  pass3_row=('authored',), mode=1, noise_period=3,
                  envelope_enabled=0, envelope_period=10, envelope_shape=9,
                  mixer=0, amplitude_register=12, vgmticks=tick * 735,
                  vgmticks_end=(tick + length) * 735)
    values.update(kwargs)
    return PsgSegment(**values)


def scc(tick=0, length=2, **kwargs):
    values = dict(ev_type='v', time=0.0, ch=0, ticks=tick, l=length,
                  tone_period=100, volume=12, octave=4, scale='c', volume_delta=0,
                  pass3_row=('authored',), previous_tone_period=100, enabled=1,
                  volume_run_count=1, waveform_id=0, waveform_hex='00' * 32,
                  enable_register=1, vgmticks=tick * 735,
                  vgmticks_end=(tick + length) * 735)
    values.update(kwargs)
    return SccSegment(**values)


class _StubBuilder:
    """The parts of native_source_music._Builder that _legacy_units uses."""

    def __init__(self):
        self.units = []
        self.decisions = []
        self._voice_ids = {}

    def device(self, chip, instance=0):
        return NativeDevice(f'{chip}:{instance}', chip, instance, 3579545)

    def voice(self, device, section, parameters):
        key = (device.device_id, section, tuple(parameters))
        return self._voice_ids.setdefault(
            key, f'{device.device_id}:{section}:voice:{len(self._voice_ids)}')

    def control_ids(self, device, section, channel, start, stop):
        return ()


def legacy_units(rows, chip, score_boundaries):
    performance = analyze({0: rows}, chip)
    builder = _StubBuilder()
    _legacy_units(builder, (performance,), score_boundaries=score_boundaries)
    return builder.units


class LegacyUnitBoundaryTests(unittest.TestCase):
    def test_scc_volume_rise_boundary_attached_only_when_enabled(self):
        rows = [scc(tick=0, volume=10), scc(tick=2, volume=12),
                scc(tick=4, volume=12)]
        legacy = legacy_units(rows, 'scc', False)
        self.assertEqual(len(legacy), 1)
        self.assertNotIn('score_boundaries', dict(legacy[0].parameters))
        carried = legacy_units(rows, 'scc', True)
        self.assertEqual(len(carried), 1)
        # The gate itself is unchanged; only the auxiliary evidence is added.
        self.assertEqual(carried[0].start_sample, legacy[0].start_sample)
        self.assertEqual(carried[0].end_sample, legacy[0].end_sample)
        self.assertEqual(dict(carried[0].parameters)['score_boundaries'],
                         ((1470, ('volume_rise',)),))

    def test_psg_pitch_write_boundary_attached(self):
        rows = [psg(tick=0), psg(tick=2, ev_type='fCA', tone_period=90),
                psg(tick=4, tone_period=90)]
        carried = legacy_units(rows, 'psg', True)
        self.assertEqual(len(carried), 1)
        self.assertEqual(dict(carried[0].parameters)['score_boundaries'],
                         ((1470, ('pitch_write', 'settings_change')),))

    def test_fixture_build_attaches_boundaries_by_default(self):
        source = ROOT / 'tests' / 'fixtures' / 'public' / 'psg_scc' / '001' / 'psg_scc_001.vgm'
        with tempfile.TemporaryDirectory() as folder:
            legacy = build_native_performance(
                source, folder, 'legacy', legacy_score_boundaries=False)
            self.assertFalse(any('score_boundaries' in dict(u.parameters)
                                 for u in legacy.units))
            carried = build_native_performance(
                source, folder, 'carried', legacy_score_boundaries=True)
            attached = sum(len(dict(u.parameters).get('score_boundaries', ()))
                           for u in carried.units)
            self.assertGreater(attached, 0)
            # Same units, same gates: only parameters gain the evidence.
            self.assertEqual(
                [(u.unit_id, u.start_sample, u.end_sample) for u in legacy.units],
                [(u.unit_id, u.start_sample, u.end_sample) for u in carried.units])
            # The default build is the carried build.
            default = build_native_performance(source, folder, 'default')
            self.assertEqual(
                [dict(u.parameters).get('score_boundaries')
                 for u in default.units],
                [dict(u.parameters).get('score_boundaries')
                 for u in carried.units])


def wave_performance(with_boundaries):
    device = NativeDevice('scc:0', 'scc', 0, 3579545)
    voice = NativeVoice('v1', 'scc:0', 'tone',
                        (('waveform_hex', '7c' * 16 + '84' * 16),))
    parameters = (('score_boundaries', ((22050, ('volume_rise',)),)),) \
        if with_boundaries else ()
    # The envelope decays, then the boundary resets it: a note
    # head in the driver's own terms, which the OPM/OPNA
    # selection keeps (a bare rise with no decay before it would
    # be shaping, and is covered separately below).
    unit = NativeUnit('u1', 'scc:0', 'tone', 0, 0, 44100, ((0, 440.0),),
                      ((0, 12), (11025, 8), (22050, 12)), ((0, 'v1'),), (), (),
                      'melody', parameters)
    return NativePerformance((device,), (unit,), (), (voice,), (), (),
                             44100, '', '')


class WaveRearticulationTests(unittest.TestCase):
    def boundary_rows(self, rows):
        return [r for r in rows if 'score boundary' in r['reason']]

    def test_opm_rearticulates(self):
        rows, _, _ = project_waves(wave_performance(True), 'opm', 3579545,
                                   force=True)
        hits = {(r['command'], r['reason']) for r in self.boundary_rows(rows)
                if r['sample'] == 22050}
        self.assertIn((bytes((0x54, 0x08, 0x00)), 'score boundary gate end'), hits)
        self.assertIn((bytes((0x54, 0x08, 0x78)), 'score boundary gate start'), hits)

    def test_opna_rearticulates(self):
        rows, _, _ = project_waves(wave_performance(True), 'opna', 8000000,
                                   force=True)
        hits = {(r['command'], r['reason']) for r in self.boundary_rows(rows)
                if r['sample'] == 22050}
        self.assertIn((bytes((0x56, 0x28, 0x00)), 'score boundary gate end'), hits)
        self.assertIn((bytes((0x56, 0x28, 0xf0)), 'score boundary gate start'), hits)

    def test_opl_family_rearticulates(self):
        for chip, clock, command0 in (('y8950', 3579545, 0x5c),
                                      ('opl3', 14318180, 0x5e)):
            with self.subTest(chip=chip):
                rows, _, _ = project_waves(wave_performance(True), chip, clock,
                                           force=True)
                offs = [r for r in self.boundary_rows(rows)
                        if r['sample'] == 22050
                        and r['reason'] == 'score boundary gate end']
                self.assertTrue(offs)
                self.assertTrue(all(r['command'][0] in (command0, 0x5f)
                                    and 0xb0 <= r['command'][1] <= 0xb8
                                    and not r['command'][2] & 0x20 for r in offs))
                # The same iteration re-keys the channel at the same sample.
                ons = [r for r in rows if r['sample'] == 22050
                       and r['command'][0] in (command0, 0x5f)
                       and 0xb0 <= r['command'][1] <= 0xb8
                       and r['command'][2] & 0x20]
                self.assertTrue(ons)

    def test_no_boundaries_no_rearticulation(self):
        for chip, clock in (('opm', 3579545), ('opna', 8000000),
                            ('y8950', 3579545), ('opl3', 14318180)):
            with self.subTest(chip=chip):
                rows, _, _ = project_waves(wave_performance(False), chip, clock,
                                           force=True)
                self.assertEqual(self.boundary_rows(rows), [])

    def test_suppressed_projection_matches_legacy(self):
        # project_waves(score_boundaries=False) renders a carried
        # performance exactly as the legacy (boundary-free) one.
        for chip, clock in (('opm', 3579545), ('opl3', 14318180),
                            ('y8950', 3579545)):
            with self.subTest(chip=chip):
                suppressed, _, _ = project_waves(
                    wave_performance(True), chip, clock, force=True,
                    score_boundaries=False)
                legacy, _, _ = project_waves(
                    wave_performance(False), chip, clock, force=True)
                self.assertEqual(suppressed, legacy)
                self.assertEqual(self.boundary_rows(suppressed), [])


class ExemptProfileTests(unittest.TestCase):
    """The opl3 profile ignores the boundaries; layered drops them
    only on its YMF262 layer (owner, 2026-12-16)."""

    def project(self, profile, with_boundaries):
        from musical_variants import project_variant
        rows, _, _, _ = project_variant(wave_performance(with_boundaries),
                                        profile, force=True)
        return rows

    def test_opl3_profile_matches_legacy(self):
        self.assertEqual(self.project('opl3', True),
                         self.project('opl3', False))

    def test_layered_keeps_boundaries_off_the_ymf262_layer(self):
        rows = self.project('layered', True)
        boundary = [r for r in rows if 'score boundary' in r['reason']]
        self.assertTrue(boundary)
        self.assertFalse(any(r['command'][0] in (0x5e, 0x5f, 0x5c)
                             for r in boundary))
        self.assertNotEqual(rows, self.project('layered', False))


sys.path.insert(0, str(Path(__file__).parent))
from test_nesapu import (make_vgm as nes_vgm, pulse_note as nes_pulse_note,
                         wait as nes_wait, write as nes_write)
from test_huc6280 import (make_vgm as huc_vgm, wave as huc_wave,
                          wait as huc_wait, write as huc_write)


def built_units(raw, score_boundaries):
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / 'source.vgm'
        source.write_bytes(raw)
        performance = build_native_performance(
            source, Path(folder) / 'out', 'source',
            legacy_score_boundaries=score_boundaries)
        return performance.units


def boundaries_of(unit):
    return dict(unit.parameters).get('score_boundaries')


class MsxaudioProfileExemptionTests(unittest.TestCase):
    """The msxaudio profile renders a boundary-carrying NES APU
    performance exactly as the legacy one; sfg01 keeps the
    re-articulations (owner, 2026-12-16)."""

    def build(self, raw, score_boundaries):
        folder = tempfile.mkdtemp()
        source = Path(folder) / 'source.vgm'
        source.write_bytes(raw)
        return build_native_performance(
            source, Path(folder) / 'out', 'source',
            legacy_score_boundaries=score_boundaries)

    def test_msxaudio_matches_legacy_sfg01_does_not(self):
        from musical_variants import project_variant
        # A clear pitch step mid-gate, without a retrigger: the
        # OPM selection keeps it as a legato note head, where a
        # bare volume rise on a pulse would be envelope shaping.
        raw = nes_vgm(nes_write(21, 1) + nes_write(0, 0x98)
                      + nes_write(2, 253) + nes_write(3, 1 << 3)
                      + nes_wait(22050) + nes_write(2, 150)
                      + nes_wait(22050))
        carried = self.build(raw, True)
        legacy = self.build(raw, False)
        rows_on, _, _, _ = project_variant(carried, 'msxaudio', force=True)
        rows_off, _, _, _ = project_variant(legacy, 'msxaudio', force=True)
        self.assertEqual(rows_on, rows_off)
        sfg01_on, _, _, _ = project_variant(carried, 'sfg01', force=True)
        self.assertTrue(any('score boundary' in r['reason']
                            for r in sfg01_on))


class NesApuBoundaryTests(unittest.TestCase):
    def test_pulse_constant_volume_rise_attached_only_when_enabled(self):
        # duty 2, constant volume 8, raised to 12 mid-gate
        raw = nes_vgm(nes_write(21, 1) + nes_write(0, 0x98)
                      + nes_write(2, 253) + nes_write(3, 1 << 3)
                      + nes_wait(22050) + nes_write(0, 0x9c) + nes_wait(22050))
        legacy = built_units(raw, False)
        self.assertEqual(len(legacy), 1)
        self.assertIsNone(boundaries_of(legacy[0]))
        carried = built_units(raw, True)
        self.assertEqual(len(carried), 1)
        self.assertEqual(boundaries_of(carried[0]),
                         ((22050, ('volume_rise',)),))

    def test_pulse_pitch_write_without_retrigger_attached(self):
        raw = nes_vgm(nes_pulse_note() + nes_wait(22050)
                      + nes_write(2, 200) + nes_wait(22050))
        carried = built_units(raw, True)
        self.assertEqual(len(carried), 1)
        self.assertEqual(boundaries_of(carried[0]),
                         ((22050, ('pitch_write',)),))

    def test_pulse_duty_change_is_settings_change(self):
        raw = nes_vgm(nes_pulse_note() + nes_wait(22050)
                      + nes_write(0, 0x3f) + nes_wait(22050))
        carried = built_units(raw, True)
        self.assertEqual(boundaries_of(carried[0]),
                         ((22050, ('settings_change',)),))

    def test_envelope_mode_rises_are_not_boundaries(self):
        # duty 2, looping hardware envelope: the decay wraps back to
        # full level inside the gate, but envelope motion is the
        # envelope itself, not an articulation.
        raw = nes_vgm(nes_write(21, 1) + nes_write(0, 0xa0)
                      + nes_write(2, 253) + nes_write(3, 1 << 3)
                      + nes_wait(44100))
        carried = built_units(raw, True)
        self.assertTrue(carried)
        self.assertTrue(all(boundaries_of(u) is None for u in carried))

    def test_triangle_carries_pitch_write_only(self):
        raw = nes_vgm(nes_write(21, 4) + nes_write(8, 0xff)
                      + nes_write(10, 253) + nes_write(11, 1 << 3)
                      + nes_wait(22050) + nes_write(10, 200)
                      + nes_wait(22050))
        carried = [u for u in built_units(raw, True) if u.section == 'triangle']
        self.assertEqual(len(carried), 1)
        self.assertEqual(boundaries_of(carried[0]),
                         ((22050, ('pitch_write',)),))

    def test_retrigger_pitch_change_stays_a_unit_split(self):
        # A length load restates the pitch: the gate splits there, so
        # no interior boundary is attached to either unit.
        raw = nes_vgm(nes_pulse_note() + nes_wait(22050)
                      + nes_write(2, 200) + nes_write(3, 1 << 3)
                      + nes_wait(22050))
        carried = built_units(raw, True)
        self.assertEqual(len(carried), 2)
        self.assertTrue(all(boundaries_of(u) is None for u in carried))


def fds_song(extra, wave_value=32):
    return nes_vgm(nes_write(0x29, 0x80)
                   + b''.join(nes_write(0x40 + i, wave_value) for i in range(64))
                   + nes_write(0x29, 0x00) + nes_write(0x20, 0x80 | 16)
                   + nes_write(0x22, 0x00) + nes_write(0x23, 0x01) + extra)


class FdsBoundaryTests(unittest.TestCase):
    def fds_unit(self, raw):
        carried = [u for u in built_units(raw, True) if u.section == 'fds']
        self.assertEqual(len(carried), 1)
        return carried[0]

    def test_fixed_gain_rise_is_volume_rise(self):
        unit = self.fds_unit(fds_song(nes_wait(22050)
                                      + nes_write(0x20, 0x80 | 24)
                                      + nes_wait(22050)))
        self.assertEqual(boundaries_of(unit), ((22050, ('volume_rise',)),))

    def test_frequency_write_is_pitch_write(self):
        unit = self.fds_unit(fds_song(nes_wait(22050) + nes_write(0x22, 0x40)
                                      + nes_wait(22050)))
        self.assertEqual(boundaries_of(unit), ((22050, ('pitch_write',)),))

    def test_wave_rewrite_is_settings_change(self):
        rewrite = (nes_wait(22050) + nes_write(0x29, 0x80)
                   + b''.join(nes_write(0x40 + i, 16) for i in range(64))
                   + nes_write(0x29, 0x00) + nes_wait(22050))
        unit = self.fds_unit(fds_song(rewrite))
        self.assertEqual(boundaries_of(unit), ((22050, ('settings_change',)),))

    def test_envelope_gain_rise_is_not_a_boundary(self):
        raw = nes_vgm(nes_write(0x29, 0x80)
                      + b''.join(nes_write(0x40 + i, 32) for i in range(64))
                      + nes_write(0x29, 0x00) + nes_write(0x2a, 1)
                      + nes_write(0x20, 0x40)
                      + nes_write(0x22, 0x00) + nes_write(0x23, 0x01)
                      + nes_wait(44100))
        unit = self.fds_unit(raw)
        self.assertIsNone(boundaries_of(unit))


class HucBoundaryTests(unittest.TestCase):
    def test_volume_rise_attached_only_when_enabled(self):
        raw = huc_vgm(huc_write(1, 255) + huc_wave(level=10) + huc_wait(22050)
                      + huc_write(4, 128 | 31) + huc_wait(22050))
        legacy = built_units(raw, False)
        self.assertEqual(len(legacy), 1)
        self.assertIsNone(boundaries_of(legacy[0]))
        carried = built_units(raw, True)
        self.assertEqual(len(carried), 1)
        self.assertEqual(boundaries_of(carried[0]),
                         ((22050, ('volume_rise',)),))

    def test_frequency_write_is_pitch_write(self):
        raw = huc_vgm(huc_write(1, 255) + huc_wave() + huc_wait(22050)
                      + huc_write(2, 100) + huc_wait(22050))
        carried = built_units(raw, True)
        self.assertEqual(len(carried), 1)
        self.assertEqual(boundaries_of(carried[0]),
                         ((22050, ('pitch_write',)),))

    def test_waveform_rewrite_is_settings_change(self):
        raw = huc_vgm(huc_write(1, 255) + huc_wave(values=(31,) * 32)
                      + huc_wait(22050) + huc_write(6, 0) + huc_wait(22050))
        carried = built_units(raw, True)
        self.assertEqual(len(carried), 1)
        self.assertEqual(boundaries_of(carried[0]),
                         ((22050, ('settings_change',)),))


def authored(chip, section, *, pitch=((0, 440.0),), volume=((0, 12),),
             boundaries=(), voice_parameters=(('waveform_hex', '7c' * 16 + '84' * 16),),
             end=44100, extra_units=()):
    device = NativeDevice(f'{chip}:0', chip, 0, 3579545)
    voice = NativeVoice('v1', f'{chip}:0', section, voice_parameters)
    parameters = (('score_boundaries', boundaries),) if boundaries else ()
    unit = NativeUnit('u1', f'{chip}:0', section, 0, 0, end, pitch,
                      volume, ((0, 'v1'),), (), (), 'melody', parameters)
    return NativePerformance((device,), (unit, *extra_units), (), (voice,),
                             (), (), end, '', '')


class BoundarySelectionTests(unittest.TestCase):
    """The OPM/OPNA arms re-key note heads, not envelope shaping
    (2026-12-18).  Smoke level on purpose: the thresholds are
    listening-tuned, so these cases sit well clear of them."""

    def boundary_rows(self, rows):
        return [r for r in rows if 'score boundary' in r['reason']]

    def test_attack_staircase_plays_through_on_its_curve_writes(self):
        # Volume only ever climbs: the boundary is a step of the
        # software envelope's attack, not a note head.  Its TL
        # update must still arrive at its own time.
        performance = authored(
            'scc', 'tone', volume=((0, 8), (11025, 9), (22050, 10)),
            boundaries=((22050, ('volume_rise',)),))
        rows, losses, _ = project_waves(performance, 'opm', 3579545,
                                        force=True)
        self.assertEqual(self.boundary_rows(rows), [])
        self.assertTrue(any(r['sample'] == 22050
                            and 0x60 <= r['command'][1] < 0x80
                            for r in rows))
        self.assertTrue(any(k.startswith('score_boundary_drop')
                            for k in losses))

    def test_vibrato_step_does_not_rekey(self):
        performance = authored(
            'scc', 'tone', pitch=((0, 440.0), (22050, 448.0)),
            boundaries=((22050, ('pitch_write', 'settings_change')),))
        rows, _, _ = project_waves(performance, 'opm', 3579545, force=True)
        self.assertEqual(self.boundary_rows(rows), [])
        self.assertTrue(any(r['sample'] == 22050
                            and r['reason'] == 'musical pitch' for r in rows))

    def test_legato_pitch_step_rekeys(self):
        performance = authored(
            'nesapu', 'fds', pitch=((0, 440.0), (22050, 660.0)),
            boundaries=((22050, ('pitch_write',)),))
        rows, _, _ = project_waves(performance, 'opm', 3579545, force=True)
        self.assertTrue(self.boundary_rows(rows))

    def test_retrigger_source_bare_rise_is_shaping(self):
        # A pulse length load already splits the unit, so a volume
        # rise inside it cannot be a note head.
        performance = authored(
            'nesapu', 'pulse', volume=((0, 12), (11025, 6), (22050, 12)),
            boundaries=((22050, ('volume_rise',)),),
            voice_parameters=(('duty', 2),))
        rows, _, _ = project_waves(performance, 'opm', 3579545, force=True)
        self.assertEqual(self.boundary_rows(rows), [])

    def test_psg_envelope_reset_only_counts_when_the_envelope_sounds(self):
        for hardware, kept in ((True, True), (False, False)):
            with self.subTest(hardware=hardware):
                performance = authored(
                    'psg', 'tone',
                    boundaries=((22050, ('hardware_envelope_reset',)),),
                    voice_parameters=(('mode', 1),
                                      ('hardware_envelope', hardware)))
                rows, _, _ = project_waves(performance, 'opm', 3579545,
                                           force=True, include_psg=True)
                self.assertEqual(bool(self.boundary_rows(rows)), kept)

    def test_opna_boundary_key_off_uses_port_zero_for_channels_3_to_5(self):
        # 28h exists on port 0 only, with bit 2 selecting ch3-5.
        # The boundary key-off used to go to port 1, where the chip
        # ignores it, so those lanes never articulated.
        rows, _, _ = project_waves(wave_performance(True), 'opna', 8000000,
                                   reserved=(0, 1, 2), force=True)
        hits = {(r['command'], r['reason']) for r in self.boundary_rows(rows)}
        self.assertIn((bytes((0x56, 0x28, 0x04)),
                       'score boundary gate end'), hits)
        self.assertIn((bytes((0x56, 0x28, 0xf4)),
                       'score boundary gate start'), hits)
        self.assertFalse(any(r['command'][0] == 0x57
                             and r['command'][1] == 0x28 for r in rows))


class FragmentRemovalTests(unittest.TestCase):
    """Source enable-toggle fragments don't sound on any FM wave
    arm (2026-12-18).  The YMF262/Y8950 exemption is about score
    boundaries, not about these blips, and removing one doesn't
    bridge the silence around it -- it takes away the blip and the
    writes stacked in front of the real gate.  Durations here sit
    well clear of the listening-tuned threshold on both sides."""

    def unit(self, unit_id, start, end, *, device='scc:0', section='tone',
             channel=0, voice='v1', volume=None, boundaries=()):
        parameters = (('score_boundaries', boundaries),) if boundaries else ()
        return NativeUnit(unit_id, device, section, channel, start, end,
                          ((start, 440.0),),
                          volume or ((start, 12),), ((start, voice),),
                          (), (), 'melody', parameters)

    def performance(self, units, chip='scc'):
        if chip == 'nesapu':
            device = NativeDevice('nesapu:0', 'nesapu', 0, 1789773)
            voice = NativeVoice('v1', 'nesapu:0', 'pulse', (('duty', 2),))
        else:
            device = NativeDevice('scc:0', 'scc', 0, 3579545)
            voice = NativeVoice('v1', 'scc:0', 'tone',
                                (('waveform_hex', '7c' * 16 + '84' * 16),))
        return NativePerformance((device,), tuple(units), (), (voice,), (),
                                 (), 44100, '', '')

    def test_fragment_does_not_sound_on_opl3_or_y8950(self):
        # The Y8950 never sees SCC in a profile, so its case uses an
        # APU pulse, which is where its fragments actually come from.
        for target, clock, chip, section in (
                ('opm', 3579545, 'scc', 'tone'),
                ('opl3', 14318180, 'scc', 'tone'),
                ('y8950', 3579545, 'nesapu', 'pulse')):
            with self.subTest(target=target):
                kw = dict(device=f'{chip}:0', section=section)
                fragment = self.unit('u0', 500, 520, **kw)
                long_unit = self.unit('u1', 2000, 44100, **kw)
                rows, losses, _ = project_waves(
                    self.performance((fragment, long_unit), chip), target,
                    clock, force=True, score_boundaries=False)
                self.assertFalse(any(r['unit_id'] == 'u0' for r in rows))
                self.assertEqual(losses['wave_fragment_units_not_sounded'], 1)
                # Nothing dangles and nothing moves: the real gate
                # renders exactly as if the fragment had never existed,
                # silence endpoints included.
                clean, _, _ = project_waves(
                    self.performance((long_unit,), chip), target, clock,
                    force=True, score_boundaries=False)
                self.assertEqual(rows, clean)

    def test_fragment_policy_and_boundary_policy_stay_apart(self):
        # A boundary the OPM/OPNA selection would drop (the volume
        # only ever climbs).  Production callers pass
        # score_boundaries=False, so the exempt chips must read no
        # boundary at all while still dropping the fragment; a direct
        # caller who does ask for boundaries still gets all of them,
        # which is what widening the selection would have broken.
        long_unit = self.unit(
            'u1', 2000, 44100,
            volume=((2000, 8), (13025, 9), (24050, 10)),
            boundaries=((24050, ('volume_rise',)),))
        performance = self.performance((self.unit('u0', 500, 520), long_unit))
        for target, clock in (('opl3', 14318180), ('y8950', 3579545)):
            with self.subTest(target=target):
                rows, losses, _ = project_waves(
                    performance, target, clock, force=True,
                    score_boundaries=False)
                self.assertFalse(any(r['unit_id'] == 'u0' for r in rows))
                self.assertEqual(losses['wave_fragment_units_not_sounded'], 1)
                self.assertFalse(any('score boundary' in r['reason']
                                     for r in rows))
                asked, _, _ = project_waves(performance, target, clock,
                                            force=True)
                self.assertTrue(any('score boundary' in r['reason']
                                    for r in asked))

    def test_apu_fragment_leaves_no_twin_behind(self):
        # A doubled APU lane renders each unit twice, so a fragment
        # that survived would carry a second key-on and the WS4
        # writes with it.  The unit goes before renditions exist.
        kw = dict(device='nesapu:0', section='pulse')
        fragment = self.unit('u0', 500, 520, **kw)
        long_unit = self.unit('u1', 2000, 44100, **kw)
        rows, _, _ = project_waves(
            self.performance((fragment, long_unit), 'nesapu'), 'opl3',
            14318180, force=True, score_boundaries=False)
        self.assertFalse(any(500 <= r['sample'] < 2000 for r in rows))
        # The long unit itself still doubles.
        self.assertTrue(any('twin' in r['reason'] for r in rows))
        clean, _, _ = project_waves(self.performance((long_unit,), 'nesapu'),
                                    'opl3', 14318180, force=True,
                                    score_boundaries=False)
        self.assertEqual(rows, clean)

    def test_fragment_only_lane_holds_no_channel(self):
        # OPL3: the real lanes take the first pairs.  Y8950: two
        # voices fit at all, so a dead lane ahead of them used to
        # decide which real lane stayed silent.
        units = (self.unit('u0', 500, 520, channel=0),
                 self.unit('u1', 2000, 44100, channel=1),
                 self.unit('u2', 2000, 44100, channel=2))
        _, _, allocation = project_waves(self.performance(units), 'opl3',
                                         14318180, force=True,
                                         score_boundaries=False)
        self.assertEqual(allocation, {('scc:0', 1): 0, ('scc:0', 2): 1})
        kw = dict(device='nesapu:0', section='pulse')
        units = (self.unit('u0', 500, 520, channel=0, **kw),
                 self.unit('u1', 2000, 44100, channel=1, **kw),
                 self.unit('u2', 2000, 44100, channel=2, **kw))
        rows, losses, allocation = project_waves(
            self.performance(units, 'nesapu'), 'y8950', 3579545,
            force=True, score_boundaries=False)
        self.assertEqual(len(allocation), 2)
        self.assertNotIn('wave_channel_capacity_units_omitted', losses)
        self.assertEqual({r['unit_id'] for r in rows}, {'u1', 'u2'})

    def test_short_real_unit_and_psg_fragment_still_sound(self):
        short = self.unit('u1', 500, 1500)   # about 23 ms, a real note
        rows, losses, _ = project_waves(self.performance((short,)), 'opl3',
                                        14318180, force=True,
                                        score_boundaries=False)
        self.assertTrue(any(r['unit_id'] == 'u1' for r in rows))
        self.assertNotIn('wave_fragment_units_not_sounded', losses)
        # PSG isn't a fragment source on any arm; its short units
        # keep sounding wherever they did before.
        device = NativeDevice('psg:0', 'psg', 0, 1789773)
        voice = NativeVoice('v1', 'psg:0', 'tone', (('mode', 1),))
        performance = NativePerformance(
            (device,), (self.unit('u0', 500, 520, device='psg:0'),), (),
            (voice,), (), (), 44100, '', '')
        rows, losses, _ = project_waves(performance, 'opl3', 14318180,
                                        force=True, include_psg=True,
                                        score_boundaries=False)
        self.assertTrue(any(r['unit_id'] == 'u0' for r in rows))
        self.assertNotIn('wave_fragment_units_not_sounded', losses)

    def test_opl3_and_layered_profiles_drop_a_fragment_cluster(self):
        from musical_variants import project_variant
        # Two toggles stacked just before the real gate, the GRA2
        # shape.  Layered used to blip on its YMF262 layer alone.
        cluster = (self.unit('u0', 1500, 1520), self.unit('u2', 1800, 1820))
        long_unit = self.unit('u1', 2000, 44100)
        for profile in ('opl3', 'layered'):
            with self.subTest(profile=profile):
                rows, _, losses, _ = project_variant(
                    self.performance((*cluster, long_unit)), profile,
                    force=True)
                self.assertFalse(any(r['unit_id'] in ('u0', 'u2')
                                     for r in rows))
                self.assertFalse(any(r['command'][0] in (0x5e, 0x5f)
                                     and 1500 <= r['sample'] < 2000
                                     for r in rows))
                self.assertTrue(losses['wave_fragment_units_not_sounded'])
                clean, _, _, _ = project_variant(
                    self.performance((long_unit,)), profile, force=True)
                self.assertEqual(rows, clean)


if __name__ == '__main__':
    unittest.main()
