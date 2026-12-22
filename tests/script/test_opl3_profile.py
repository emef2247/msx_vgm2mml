"""The opl3 profile: YMF262 as the primary cartridge target."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'py'),str(ROOT/'tests/script')]
from musical_variants import export_variants
from native_source_music import build_native_performance
from test_native_imports import vgm


def opll(register,value):
    return bytes((0x51,register,value))


def ymf262(register,value,bank=0):
    return bytes((0x5f if bank else 0x5e,register,value))


def opm(register,value):
    return bytes((0x54,register,value))


class Opl3ProfileTests(unittest.TestCase):
    def build(self,raw):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        return build_native_performance(raw,temporary.name,'song'),temporary.name

    def export(self,performance,folder):
        return export_variants(performance,folder,'song')

    def test_table_loads_with_waveform_selects(self):
        # The table's parameter values are a calibration result,
        # not a specification: this checks only that the table
        # loads and every operator carries a waveform select.
        from musical_opl3_target import _table
        _doc, table = _table()
        self.assertEqual(len(table), 15)
        for voice in table.values():
            self.assertEqual(len(voice['ops']), 2)
            for op in voice['ops']:
                self.assertIn(op['ws'], range(8))

    def test_opll_melody_and_rhythm_project_to_opl3(self):
        body=b''.join((
            opll(0x30,0x73),                 # instrument 7, volume 3
            opll(0x37,0x01),                 # SD attenuation 1 (low nibble)
            opll(0x10,0x22),opll(0x20,0x19), # 440 Hz gate on (fnum 290, block 4)
            opll(0x0e,0x20),opll(0x0e,0x28), # rhythm mode, SD hit
            b'\x62',
            opll(0x0e,0x20),opll(0x20,0x09)))# SD off, gate end
        performance,folder=self.build(vgm(body,{0x10:3579545,0x5c:14318180}))
        results=self.export(performance,folder+'/out')
        result=results['opl3']
        self.assertEqual(result['status'],'success',result.get('reason'))
        import struct
        written=open(result['path'],'rb').read()
        # The YMF262 clock belongs at header offset 0x5c per the VGM
        # specification; 0x64 is the YMF271 field. A player that finds
        # no clock at 0x5c treats the file as having no OPL3 chip.
        self.assertEqual(struct.unpack_from('<I',written,0x5c)[0],14318180)
        self.assertEqual(struct.unpack_from('<I',written,0x64)[0],0)
        self.assertEqual(results['scc_layered']['status'],'unavailable')
        back,_=self.build(open(result['path'],'rb').read())
        self.assertEqual(len(back.units),1)
        unit=back.units[0]
        self.assertEqual((unit.section,unit.channel),('fm',0))
        self.assertAlmostEqual(unit.pitch_curve[0][1],440.0,delta=2.0)
        # The lane's only volume step is its strongest, so it
        # anchors the lane: the carrier lands exactly on the
        # voice's own TL from the table.  The TL itself is a
        # calibration value, so read it from the table instead
        # of pinning it here.
        from musical_opl3_target import _table
        _doc, _table_by_id = _table()
        _trumpet = next(v for v in _table_by_id.values()
                        if v['name'] == 'Trumpet')
        self.assertEqual(unit.volume_curve[0][1],
                         _trumpet['ops'][1]['tl'])
        voice=dict(next(v for v in back.voices
            if v.voice_id==unit.voice_curve[0][1]).parameters)
        self.assertEqual(voice['feedback'],_trumpet['fb'])
        self.assertEqual(len(back.percussion),1)
        self.assertEqual(back.percussion[0].instrument_family,'SD')
        # The hit lands on the rhythm path's own level for the
        # source level (fitted reference + re-anchor shift +
        # lane offset).  Those are calibration values living in
        # the target module, so compute the landing from them
        # instead of pinning a number here.
        from musical_opl3_target import _RHYTHM_TL_OFFSET, _RHYTHM_TL_SHIFT
        from musical_opl_target import rhythm_level
        src_level=performance.percussion[0].volume_curve[0][1]
        expected=max(0,min(63,rhythm_level('SD',src_level)
                           +_RHYTHM_TL_SHIFT['SD']+_RHYTHM_TL_OFFSET))
        self.assertEqual(back.percussion[0].volume_curve[0][1],expected)

    def test_opll_volume_steps_apply_relative_to_lane_anchor(self):
        # Two notes on one lane, volume steps 1 then 3: the
        # stronger step anchors the lane at the voice's own TL
        # and the weaker step attenuates by 4 TL steps per
        # volume step (8 here).  The anchor TL is read from
        # the table; only the relative step is pinned.
        body=b''.join((
            opll(0x30,0x71),                 # instrument 7, volume 1
            opll(0x10,0x22),opll(0x20,0x19), # 440 Hz gate on
            b'\x62',
            opll(0x20,0x09),                 # gate end
            opll(0x30,0x73),                 # volume 3
            opll(0x10,0x22),opll(0x20,0x19), # gate on again
            b'\x62',
            opll(0x20,0x09)))                # gate end
        performance,folder=self.build(vgm(body,{0x10:3579545,0x5c:14318180}))
        result=self.export(performance,folder+'/out')['opl3']
        self.assertEqual(result['status'],'success',result.get('reason'))
        back,_=self.build(open(result['path'],'rb').read())
        units=sorted((u for u in back.units if u.section=='fm'),
                     key=lambda u:u.start_sample)
        self.assertEqual(len(units),2)
        from musical_opl3_target import _table
        _doc, _table_by_id = _table()
        _trumpet = next(v for v in _table_by_id.values()
                        if v['name'] == 'Trumpet')
        anchor=_trumpet['ops'][1]['tl']
        self.assertEqual(units[0].volume_curve[0][1],anchor)
        self.assertEqual(units[1].volume_curve[0][1],anchor+8)

    def test_opll_shared_control_does_not_leak_into_opl3(self):
        # A source write to OPLL register 0x0F (a shared, non-musical
        # control) belongs to the native lane; when the OPLL device is
        # consumed by the OPL3 projection it must not appear in the
        # output as a YM2413 (0x51) write.
        body=b''.join((
            opll(0x0f,0x00),
            opll(0x30,0x73),opll(0x10,0x22),opll(0x20,0x19),
            b'\x62',opll(0x20,0x09)))
        performance,folder=self.build(vgm(body,{0x10:3579545,0x5c:14318180}))
        result=self.export(performance,folder+'/out')['opl3']
        self.assertEqual(result['status'],'success',result.get('reason'))
        import csv, struct
        written=open(result['path'],'rb').read()
        self.assertEqual(struct.unpack_from('<I',written,0x10)[0],0)
        writes_path=Path(result['path']).with_suffix('.writes.csv')
        commands=[row['command_hex'] for row in
                  csv.DictReader(writes_path.open())]
        self.assertFalse(any(c.startswith('51') for c in commands),
                         commands)

    def test_ymf262_four_op_source_reemits(self):
        body=b''.join((
            ymf262(0x05,0x01,1),ymf262(0x04,0x01,1),
            ymf262(0x20,0x01),ymf262(0x40,10),ymf262(0x60,0xf0),ymf262(0x80,0x00),
            ymf262(0x28,0x02),ymf262(0x48,20),ymf262(0x68,0xf0),ymf262(0x88,0x00),
            ymf262(0x23,0x03),ymf262(0x43,30),ymf262(0x63,0xf0),ymf262(0x83,0x00),
            ymf262(0x2b,0x04),ymf262(0x4b,5),ymf262(0x6b,0xf0),ymf262(0x8b,0x00),
            ymf262(0xc0,0x30),ymf262(0xc3,0x30),
            ymf262(0xa0,0x44),ymf262(0xb0,0x32),
            b'\x62',ymf262(0xb0,0x12)))
        performance,folder=self.build(vgm(body,{0x5c:14318180}))
        result=self.export(performance,folder+'/out')['opl3']
        self.assertEqual(result['status'],'success',result.get('reason'))
        back,_=self.build(open(result['path'],'rb').read())
        self.assertEqual(len(back.units),1)
        unit=back.units[0]
        voice=dict(next(v for v in back.voices
            if v.voice_id==unit.voice_curve[0][1]).parameters)
        ops=[dict(o) for o in voice['operators']]
        self.assertEqual([o['multiple'] for o in ops],[1,2,3,4])
        # The key-on pair is emitted at its own musical sample:
        # the writer's OPL3 key-on wait defaults to 0 (no
        # retiming), and musical zero sits after the paced
        # initialization, so the unit starts there in file time.
        self.assertEqual([v for _,v in unit.volume_curve],[5])
        self.assertEqual(unit.start_sample,unit.volume_curve[0][0])
        self.assertGreater(unit.start_sample,0)
        self.assertEqual(unit.end_sample-unit.start_sample,735)

    def test_opm_source_projects_to_the_opl3(self):
        # This asserted 'unavailable' until the four-op projection
        # landed (2026-12-19); the algorithm-7 note now sounds in
        # a group, on every candidate branch alike.
        body=b''.join((
            opm(0x20,0xc7),opm(0x38,0x00),opm(0x40,0x00),opm(0x60,0x00),
            opm(0x28,0x4a),opm(0x08,0x78),b'\x62',opm(0x08,0x00)))
        performance,folder=self.build(vgm(body,{0x30:3579545,0x5c:14318180}))
        result=self.export(performance,folder+'/out')['opl3']
        self.assertEqual(result['status'],'success')
        self.assertIn('four_op',result['plan'])

    def test_psg_layered_requires_a_psg_only_source(self):
        body=b''.join((
            opll(0x30,0x73),opll(0x10,0x22),opll(0x20,0x19),
            b'\x62',opll(0x20,0x09)))
        performance,folder=self.build(vgm(body,{0x10:3579545,0x5c:14318180}))
        result=self.export(performance,folder+'/out')['psg_layered']
        self.assertEqual(result['status'],'unavailable')
        self.assertIn('No sounding PSG units',result['reason'])


if __name__=='__main__':
    unittest.main()
