"""Real source integration for native musical cartridge variant publication."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import export_mgs
from batch_vgm_to_mgs import discover_inputs


def vgm(commands):
    raw = bytearray(256)
    raw[:4] = b'Vgm '
    struct.pack_into('<I', raw, 8, 0x171)
    struct.pack_into('<I', raw, 0x0c, 3579545)
    struct.pack_into('<I', raw, 0x2c, 7670454)
    struct.pack_into('<I', raw, 0x34, 256 - 0x34)
    raw.extend(commands)
    raw.append(0x66)
    struct.pack_into('<I', raw, 4, len(raw) - 4)
    return bytes(raw)


PHRASE = bytes((
    0x52, 0x30, 0x71, 0x52, 0x40, 0x23, 0x52, 0xa4, 0x22,
    0x52, 0xa0, 0x69, 0x52, 0xb0, 0x37, 0x52, 0x28, 0xf0,
    0x61, 0x00, 0x10,
    0x52, 0x28, 0x00,
))
BURST = bytes((0x52, 0x2b, 0x80))
for _value in (0x80, 0xA0, 0xC0, 0xE0, 0xC0, 0xA0, 0x80, 0x60):
    BURST += bytes((0x52, 0x2a, _value, 0x61, 0x02, 0x00))
OPN2_SONG = vgm(PHRASE + BURST)

PROFILES = ('sfg01', 'sfg01_opllrhythm', 'sfg01_opl3', 'makoto', 'makoto_msxaudio', 'makoto_msxaudio_msxaudio', 'misato', 'misato_msxaudio', 'sfg01_makoto', 'sfg01_msxaudio', 'sfg01_misato', 'msxaudio', 'msxaudio_msxaudio', 'opl3', 'opl3_makoto', 'opl3_msxaudio', 'layered', 'scc_layered', 'psg_layered')
# Composition profiles are published under their base profile's folder,
# in a subfolder named by the added element alone.
FOLDERS = {'sfg01_opllrhythm': 'sfg01/opllrhythm',
           'makoto_msxaudio': 'makoto/msxaudio',
           'makoto_msxaudio_msxaudio': 'makoto/msxaudio/msxaudio',
           'msxaudio_msxaudio': 'msxaudio/msxaudio',
           'sfg01_opl3': 'sfg01/opl3', 'sfg01_makoto': 'sfg01/makoto',
           'sfg01_msxaudio': 'sfg01/msxaudio', 'sfg01_misato': 'sfg01/misato',
           'misato_msxaudio': 'misato/msxaudio',
           'opl3_makoto': 'opl3/makoto', 'opl3_msxaudio': 'opl3/msxaudio',
           'scc_layered': 'layered/scc', 'psg_layered': 'layered/psg'}


def profile_folder(profile):
    return FOLDERS.get(profile, profile)


VARIANT_NAMES = tuple(f'vgm-variants/{profile_folder(profile)}/song.vgm' for profile in PROFILES)


def combined_rows(out):
    return json.loads((out / '_diagnostics/results.json').read_text(encoding='utf-8'))


def variant_rows(out):
    return [row for row in combined_rows(out) if row.get('route') == 'vgm_variants']


def evidence(out, stem='song'):
    return json.loads((out / '_diagnostics' / stem / 'vgm_variants.json').read_text(encoding='utf-8'))


def variant_pass(source, out, enabled=True, force=False):
    # Callers inspect the diagnostics evidence (assert_profiles reads the
    # staged writes.csv), so run with --debug: without it the per-write
    # CSVs are not generated at all.
    argv = [str(source), '--outdir', str(out), '--debug']
    if enabled:
        argv.append('--vgm-variants')
    if force:
        argv.append('--force')
    return export_mgs._update_vgm_variants(export_mgs.build_parser().parse_args(argv))


def assert_profiles(test, out, expected, stem='song'):
    report = evidence(out, stem)
    summaries = report['summaries']
    test.assertEqual(set(summaries), set(PROFILES))
    test.assertEqual({p for p, result in summaries.items() if result['status'] == 'success'}, set(expected))
    published = {f'vgm-variants/{profile_folder(profile)}/{stem}.vgm' for profile in expected}
    test.assertEqual(set(report['published']), published)
    manifest = json.loads((out / 'listening_manifest.json').read_text(encoding='utf-8'))
    owned = manifest['entries'][stem + '.vgm']['published']
    for profile in PROFILES:
        path = out / 'vgm-variants' / profile_folder(profile) / (stem + '.vgm')
        test.assertEqual(path.is_file(), profile in expected)
        if profile in expected:
            test.assertIn(path.relative_to(out).as_posix(), owned)
            result = summaries[profile]
            test.assertEqual(result['input_representation'], 'NativePerformance')
            test.assertFalse(result['source_file_consulted'])
            csv_path = out / '_diagnostics' / stem / 'vgm_variants' / profile_folder(profile) / (stem + '.writes.csv')
            test.assertTrue(csv_path.is_file())
            test.assertIn('unit_id', csv_path.read_text().splitlines()[0])
        else:
            test.assertIn(summaries[profile]['status'], ('unavailable', 'identical_to_parent'))
            test.assertTrue(summaries[profile]['reason'])
    test.assertTrue((out / '_diagnostics' / stem / 'vgm_variants/native' / (stem + '.native_music.json')).is_file())
    return report


class ExportMgsVgmVariantsTests(unittest.TestCase):
    def run_main(self, *argv):
        # These tests inspect the diagnostics evidence; --debug retains it.
        return export_mgs.main([str(item) for item in argv] + ['--debug'])

    def test_opn2_pcm_publishes_auxiliary_and_layered_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'song.vgm'; source.write_bytes(OPN2_SONG)
            out = root / 'out'
            self.run_main(source, '--outdir', out, '--vgm-variants', '--skip-keyon-counts')
            report = assert_profiles(self, out, ('makoto', 'sfg01_makoto', 'sfg01_msxaudio', 'layered', 'misato_msxaudio'))
            self.assertIn('PCM', report['summaries']['sfg01']['reason'])
            makoto = (out / 'vgm-variants/makoto/song.vgm').read_bytes()
            self.assertEqual(struct.unpack_from('<I', makoto, 0x30)[0], 0)
            self.assertEqual(struct.unpack_from('<I', makoto, 0x48)[0], 8000000)
            self.assertIn(b'\x67\x66\x81', makoto)
            self.assertIn(b'\x67\x66\x88', (out / 'vgm-variants/sfg01/msxaudio/song.vgm').read_bytes())
            layered = (out / 'vgm-variants/layered/song.vgm').read_bytes()
            self.assertEqual(struct.unpack_from('<I', layered, 0x30)[0], 3579545)
            self.assertEqual(struct.unpack_from('<I', layered, 0x48)[0], 8000000)
            from native_imports.vgm_timing import command_times
            events = tuple(command_times(layered))
            blocks = [event for event in events if event.command == 0x67]
            self.assertEqual(len(blocks), 1)
            self.assertEqual(layered[blocks[0].address + 2], 0x81)
            self.assertEqual(report['summaries']['layered']['plan']['pcm'],
                             report['summaries']['makoto']['plan']['pcm'])
            self.assertEqual(variant_rows(out)[0]['status'], 'success')

    def test_opll_layered_stacks_opl3_and_msxaudio_layers(self):
        fixture = ROOT / 'tests/fixtures/public/opll/custom_voice/custom_voice.vgm'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'song.vgm'; source.write_bytes(fixture.read_bytes())
            out = root / 'out'
            self.run_main(source, '--outdir', out, '--vgm-variants', '--force', '--skip-keyon-counts')
            report = assert_profiles(self, out, ('sfg01', 'makoto', 'misato', 'msxaudio', 'opl3', 'layered'))
            layered = (out / 'vgm-variants/layered/song.vgm').read_bytes()
            # Header clocks: OPM, OPNA, Y8950 and OPL3 all present.
            self.assertEqual(struct.unpack_from('<I', layered, 0x30)[0], 3579545)
            self.assertEqual(struct.unpack_from('<I', layered, 0x48)[0], 8000000)
            self.assertEqual(struct.unpack_from('<I', layered, 0x58)[0], 3579545)
            self.assertEqual(struct.unpack_from('<I', layered, 0x5c)[0], 14318180)
            layers = report['summaries']['layered']['plan']['fm_layers']
            self.assertIn('opl3', layers)
            self.assertIn('y8950', layers)
            self.assertNotIn('unavailable', layers['opl3'])
            self.assertNotIn('unavailable', layers['y8950'])

    def test_public_psg_fixture_publishes_base_and_layered_profiles_without_failing_mgs(self):
        fixture = ROOT / 'tests/fixtures/public/psg/scale_rom1/scale_rom1.vgm'
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'out'
            result = self.run_main(fixture, '--outdir', out, '--vgm-variants', '--skip-keyon-counts', '--compiler', 'mgsexc')
            self.assertEqual(result, 0)
            assert_profiles(self, out, ('sfg01', 'sfg01_opl3', 'makoto', 'misato', 'msxaudio', 'opl3', 'layered', 'psg_layered'), 'scale_rom1')
            self.assertEqual(variant_rows(out)[0]['status'], 'success')

    def test_rerun_without_flag_removes_products_and_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'song.vgm'; source.write_bytes(OPN2_SONG)
            out = root / 'out'
            self.assertEqual(variant_pass(source, out)[0]['status'], 'success')
            self.assertEqual(variant_pass(source, out, False), [])
            for name in VARIANT_NAMES:
                self.assertFalse((out / name).exists())
            self.assertEqual(json.loads((out / 'listening_manifest.json').read_text())['entries']['song.vgm']['published'], {})

    def test_hand_edited_product_is_preserved_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'song.vgm'; source.write_bytes(OPN2_SONG)
            out = root / 'out'; variant_pass(source, out)
            edited = out / 'vgm-variants/makoto/song.vgm'; edited.write_bytes(b'edited')
            console = io.StringIO()
            with redirect_stdout(console):
                row, = variant_pass(source, out)
            self.assertEqual(row['status'], 'publication_failed')
            self.assertEqual(row['stage'], 'publish')
            self.assertIn('unowned or modified', row['detail'])
            self.assertIn('vgm variants starting', console.getvalue())
            self.assertIn('vgm variants publication_failed', console.getvalue())
            self.assertIn(str(edited), console.getvalue())
            self.assertEqual(edited.read_bytes(), b'edited')

    def test_invalid_manifest_failure_is_visible_without_overwriting_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'song.vgm'; source.write_bytes(OPN2_SONG)
            out = root / 'out'; out.mkdir()
            manifest = out / 'listening_manifest.json'; manifest.write_text('invalid')
            console = io.StringIO()
            with redirect_stdout(console):
                row, = variant_pass(source, out)
            self.assertEqual(row['status'], 'publication_failed')
            self.assertIn('Invalid listening manifest', row['detail'])
            self.assertIn('vgm variants publication_failed', console.getvalue())
            self.assertIn(str(manifest), console.getvalue())
            self.assertEqual(manifest.read_text(), 'invalid')
            self.assertFalse((out / 'vgm-variants').exists())

    def test_discovery_does_not_reingest_either_variant_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'song.vgm').write_bytes(OPN2_SONG)
            for name in ('vgm_variants/song/makoto', 'vgm-variants/makoto'):
                nested = root / name; nested.mkdir(parents=True)
                (nested / 'song.vgm').write_bytes(OPN2_SONG)
            for adjacent in (False, True):
                self.assertEqual(discover_inputs(root, adjacent=adjacent), [root / 'song.vgm'])


if __name__ == '__main__':
    unittest.main()
