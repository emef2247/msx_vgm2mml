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

    def test_fixture_build_attaches_boundaries_only_when_enabled(self):
        source = ROOT / 'tests' / 'fixtures' / 'public' / 'psg_scc' / '001' / 'psg_scc_001.vgm'
        with tempfile.TemporaryDirectory() as folder:
            legacy = build_native_performance(source, folder, 'legacy')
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


def wave_performance(with_boundaries):
    device = NativeDevice('scc:0', 'scc', 0, 3579545)
    voice = NativeVoice('v1', 'scc:0', 'tone',
                        (('waveform_hex', '7c' * 16 + '84' * 16),))
    parameters = (('score_boundaries', ((22050, ('volume_rise',)),)),) \
        if with_boundaries else ()
    unit = NativeUnit('u1', 'scc:0', 'tone', 0, 0, 44100, ((0, 440.0),),
                      ((0, 10), (22050, 12)), ((0, 'v1'),), (), (),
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


if __name__ == '__main__':
    unittest.main()
