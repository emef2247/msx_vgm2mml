"""Project source musical curves to cartridge oscillators, never source traces."""
from collections import Counter
import math

from psg_scc_opm import carrier_tl, opm_pitch, square_voice, waveform_voice

AY_CLOCK = 1789773

# The OPL family's MULT field is not linear: fields 11 and 13
# sound x10 and x12, and fields 14 and 15 both sound x15, so
# harmonics 11, 13, 14 (and anything above 15) have no exact
# field.  Map such a harmonic to the field whose actual
# multiplier is nearest, and record the approximation.
_OPL_MULT_ACTUAL = (0.5, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 12, 12, 15, 15)


def _opl_mult_field(harmonic):
    return min(range(1, 16),
               key=lambda field: abs(math.log2(_OPL_MULT_ACTUAL[field] / harmonic)))


def curve_value(curve, sample, default=None):
    value = default
    for at, candidate in curve:
        if at > sample:
            break
        value = candidate
    return value


def times(unit):
    return sorted({unit.start_sample, *(at for curve in (unit.pitch_curve, unit.volume_curve,
        unit.voice_curve) for at, _ in curve if unit.start_sample <= at < unit.end_sample)})


def record(unit, sample, command, reason, order=0):
    return dict(sample=sample, order=order, command=command, unit_id=unit.unit_id,
        device_id=unit.device_id, source_indices=unit.source_indices, reason=reason)


def _amplitude(unit, device, value):
    if value is None:
        return 0.
    if device.chip == 'huc6280':
        # Native tuple = register level, effective L/R attenuation. The latter
        # already includes channel and global balances; do not multiply twice.
        if isinstance(value, (tuple, list)) and len(value) >= 3:
            return (10 ** (-1.5 * value[1] / 20) + 10 ** (-1.5 * value[2] / 20)) / 2
        return 10 ** (-1.5 * (31-value) / 20)
    if device.chip == 'dcsg':
        return 0. if value >= 15 else 10 ** (-2 * value / 20)
    if device.chip in ('scc', 'nesapu', 'gbdmg'):
        return max(0., min(1., value / 15))
    return 0. if value <= 0 else 10 ** (-3.19 * (15-(value & 15)) / 20)


def _spectrum(device, voice, losses):
    p = dict(voice.parameters) if voice else {}
    if p.get('waveform_hex'):
        return waveform_voice(p['waveform_hex'])
    waveform = p.get('waveform_u5')
    if waveform:
        known = p.get('waveform_known', ())
        if known and not all(known):
            losses['waveform_unknown_cells_approximated'] += 1
        values = [round((x-15.5)*8) for x in waveform]
    elif p.get('waveform_u6'):
        source = p['waveform_u6']
        # FDS has 64 wave cells; preserve one full cycle while reducing to 32.
        values = [round(((source[2*i]+source[2*i+1])/2-31.5)*4) for i in range(32)]
        losses['fds_64_to_32_wave_cells'] += 1
    elif device.chip == 'nesapu' and voice and voice.section == 'triangle':
        values = [round(((15-i if i<16 else i-16)-7.5)*16) for i in range(32)]
    elif device.chip == 'nesapu' and 'duty' in p:
        high = (4,8,16,24)[p['duty'] or 0]
        values = [124 if i<high else -124 for i in range(32)]
    else:
        return square_voice()
    return waveform_voice(bytes(max(-128,min(127,x)) & 255 for x in values).hex())


def _opl3_4op_patch(spectrum):
    """Derive one 4-op FM patch from a measured waveform spectrum.

    OP4 carries the strongest measured harmonic above the
    fundamental as a plain sine partial, at its measured amplitude.
    OP1 (self-feedback) and OP3 (modulated by OP2) share the energy
    left in the measured spectrum after that partial is taken out,
    so the three sounding operators together carry the measured
    top-harmonic energy instead of stacking a guessed body on top
    of an exact partial.  Spectral brightness -- the RMS of the
    upper harmonics over the RMS of the whole measured spectrum,
    near 0.1 for a triangle and 0.6-0.8 for the NES pulses -- sets
    how much of the body moves into the modulated OP3, the OP1
    feedback, and the OP2 modulation depth.  The mapping is a
    deliberately simple monotone one: brighter measured spectra
    get more feedback and deeper modulation, and a waveform whose
    fundamental does not reach the measured top harmonics reads as
    maximally bright rather than silent.
    """
    measured=tuple(zip(spectrum.harmonics,spectrum.amplitudes))
    total=math.sqrt(sum(amplitude*amplitude for _,amplitude in measured))
    upper=[(harmonic,amplitude) for harmonic,amplitude in measured if harmonic>1]
    partial_harmonic,partial_amplitude=max(
        upper,key=lambda item:(item[1],-item[0]),default=(1,0.))
    brightness=(math.sqrt(sum(amplitude*amplitude for _,amplitude in upper))/total
                if total else 0.)
    body=math.sqrt(max(0.,total*total-partial_amplitude*partial_amplitude))
    ratio=.45+.5*brightness
    op1=body/math.sqrt(1+ratio*ratio)
    return dict(feedback=max(0,min(6,round(6*brightness))),
                modulator_tl=max(18,min(52,round(52-34*brightness))),
                factors=(op1,ratio*op1,partial_amplitude),
                partial_harmonic=partial_harmonic,brightness=brightness)


# Score-boundary selection for the OPM and OPNA wave arms
# (2026-12-18, chosen by RTL listening over an early key-off,
# which would move musical time, and over dropping the boundaries
# altogether, which lost the hardness of real note heads).
#
# The musical layer keeps every boundary with its reasons; this is
# projection policy only.  Re-keying all of them was the click
# problem: in GRA2_01, 1,230 of 2,023 SCC boundaries are the
# second step of a software envelope's attack staircase, 215 are
# vibrato steps, and 63 are semitone glissando stairs, while the
# wave voice's own EG is flat (AR31, no decay), so a re-key there
# adds nothing but a phase reset on a sounding waveform.  What
# articulates is the TL, pitch and waveform update that every
# curve point already writes, and a boundary that does not re-key
# still gets those writes at its own time with its own values.
# Selection alone left GRA2_01's non-key emitted writes identical
# to the unselected file, all 63,890 of them.
#
# A boundary re-keys only when it looks like a note head in the
# source driver's own terms:
#
#   restart:  the volume curve rises here and the previous volume
#             step was a fall (the envelope had been decaying, so
#             this rise starts a new one; the +1-a-frame attack
#             staircase after it has a rise as its previous step
#             and is dropped), or a pitch or waveform change sits
#             within the lookback (SCC note heads write pitch
#             about 0.4 ms before the volume reset, so the pitch
#             looks unchanged exactly at the boundary).  A slow
#             crescendo rise with neither is not a restart.
#   legato:   no volume rise, but the pitch moved at least a
#             semitone-ish step (measured vibrato steps are
#             10-40 cents) and the previous pitch point is not a
#             frame back (a 60 Hz arpeggio steps every frame; its
#             pitch curve still plays, it just does not re-key).
#   envelope: a PSG hardware-envelope reset, kept only when the
#             voice actually uses the envelope -- GRA2 carries 453
#             shape writes onto fixed-volume channels, where they
#             do nothing at all.
#
# Two parameters differ by source.  Sources whose retrigger
# already splits the unit (APU pulse and triangle, Game Boy)
# cannot have an interior note head without a pitch move, so a
# bare volume rise there is shaping inside a note the gate
# already articulated.  SCC, PSG and HuC6280 drivers reset the
# envelope at real note heads, so a bare semitone step there is a
# glissando stair; FDS and APU legato has no envelope evidence,
# so pitch alone counts.
#
# Every threshold below comes from measurement (2026-12-18, four
# songs in detail plus two checked against the rule) and is meant
# to be moved by listening, not defended as a specification.  The
# unverified corners at the time of writing: PSG songs that
# actually use the hardware envelope, Game Boy sources, and
# whether HuC6280 echoes should keep their re-key.
_SAMPLES_PER_MS = 44100 / 1000
# Nothing re-keys this close to the gate head, where the gate's
# own key-on already articulates and duty/attack shaping lives,
# or this close to the gate end, where APU drivers pre-write the
# next note's pitch.
_BOUNDARY_GATE_HEAD_MS = 25
_BOUNDARY_GATE_END_MS = 10
# How far back a pitch or waveform change still belongs to this
# boundary, how far ahead a volume rise still supports a pitch
# step, and how close two kept boundaries may stand before they
# are one note head written in register order (HuC pitch and
# volume 0.02 ms apart, FDS pitch low and high).
_BOUNDARY_LOOKBACK_MS = 5
_BOUNDARY_RISE_LOOKAHEAD_MS = 3
_BOUNDARY_CLUSTER_MS = 5
# A pitch point this recent means the pitch is stepping on a frame
# grid -- arpeggio or glissando -- rather than arriving at a note.
_BOUNDARY_ARPEGGIO_MS = 40
_BOUNDARY_PITCH_MOVED_CENTS = 50
_BOUNDARY_LEGATO_CENTS = 90
_BOUNDARY_GLISSANDO_CENTS = 130
_BOUNDARY_RETRIGGER_SOURCES = frozenset((
    ('nesapu', 'pulse'), ('nesapu', 'triangle'), ('nesapu', 'noise'),
    ('gbdmg', 'pulse'), ('gbdmg', 'wave'), ('gbdmg', 'noise')))
_BOUNDARY_ENVELOPE_SOURCES = frozenset(('scc', 'psg', 'huc6280'))
# Fragment units shorter than this do not sound on any FM wave
# arm.  GRA2_01 carries 195 of them, most around 0.05 ms: the
# enable toggles around a waveform-RAM rewrite, sitting two or
# three deep just before the real gate, which has its own full
# setup.  The rule describes the source driver rather than any
# target EG, so the YMF262 and Y8950 arms share it with the OPM
# and OPNA (2026-12-18; layered was inconsistent until then, with
# the same toggle blipping on the YMF262 layer alone).  Removing
# a fragment does not bridge the silence around it -- the
# endpoints stay exactly where they were.  What goes is the blip
# itself and the write congestion in front of the real gate,
# which peaked at 177 emitted writes in the 2 ms before a gate in
# GRA2_01 and falls to 32.  This is deliberately not gap bridging
# either: FDS has real note boundaries with 0.02 ms gaps between
# long notes, and a gap-length rule would weld those notes
# together.
_FRAGMENT_UNIT_MS = 2
_FRAGMENT_SOURCES = frozenset(('scc', 'nesapu', 'huc6280'))
_FRAGMENT_TARGETS = frozenset(('opm', 'opna', 'opl3', 'y8950'))


def _boundary_kind(unit, device, voices, at, reasons):
    """'restart', 'legato' or 'envelope' if this boundary re-keys,
    otherwise 'drop:<why>' for the diagnostics."""
    ms = _SAMPLES_PER_MS
    if at - unit.start_sample < _BOUNDARY_GATE_HEAD_MS * ms:
        return 'drop:gate_head_shaping'
    if unit.end_sample - at < _BOUNDARY_GATE_END_MS * ms:
        return 'drop:gate_end_prewrite'
    before = _amplitude(unit, device, curve_value(unit.volume_curve, at - 1))
    after = _amplitude(unit, device, curve_value(unit.volume_curve, at))
    previous = [(t, v) for t, v in unit.volume_curve if t < at]
    previous_step = (_amplitude(unit, device, previous[-1][1])
                     - _amplitude(unit, device, previous[-2][1])
                     if len(previous) >= 2 else None)
    lookback = at - int(_BOUNDARY_LOOKBACK_MS * ms)
    pitch_before = curve_value(unit.pitch_curve, lookback)
    pitch_after = curve_value(unit.pitch_curve, at)
    cents = (1200 * math.log2(pitch_after / pitch_before)
             if pitch_before and pitch_after
             and pitch_before > 0 and pitch_after > 0 else 0.)
    pitch_moved = abs(cents) >= _BOUNDARY_PITCH_MOVED_CENTS
    voice_near = (curve_value(unit.voice_curve, lookback)
                  != curve_value(unit.voice_curve, at))
    if after > before and after > 0:
        if (device.chip, unit.section) in _BOUNDARY_RETRIGGER_SOURCES \
                and not pitch_moved:
            return 'drop:retrigger_source_shaping'
        if (previous_step is not None and previous_step < 0) \
                or pitch_moved or voice_near:
            if previous_step is not None and previous_step > 0 \
                    and not pitch_moved:
                return 'drop:attack_staircase'
            return 'restart'
        return 'drop:crescendo_or_staircase'
    if abs(cents) >= _BOUNDARY_LEGATO_CENTS:
        pitch_points = [t for t, _ in unit.pitch_curve if t < lookback]
        if pitch_points and at - pitch_points[-1] < _BOUNDARY_ARPEGGIO_MS * ms:
            return 'drop:arpeggio_or_gliss_step'
        rise_near = _amplitude(unit, device, curve_value(
            unit.volume_curve, at + int(_BOUNDARY_RISE_LOOKAHEAD_MS * ms))) > before
        if device.chip in _BOUNDARY_ENVELOPE_SOURCES \
                and abs(cents) < _BOUNDARY_GLISSANDO_CENTS and not rise_near:
            return 'drop:glissando_stair'
        return 'legato'
    voice = voices.get(curve_value(unit.voice_curve, at))
    if 'hardware_envelope_reset' in reasons and not pitch_moved \
            and voice and dict(voice.parameters).get('hardware_envelope'):
        return 'envelope'
    if abs(cents) >= 10:
        return 'drop:vibrato_or_small_pitch'
    return 'drop:settings_or_no_change'


def _selected_score_boundaries(unit, device, voices, losses):
    """The interior boundaries that re-key, with the rest counted.

    A boundary that does not re-key is not lost information: the
    unit's curve points still write its volume, pitch and waveform
    at its own time.  One known side effect stays unhandled on
    purpose.  A dropped boundary can uncover a pitch the driver
    pre-wrote and corrected a fraction of a millisecond later,
    which the old key-off used to hide (GRA2_01 at 14.116 s, two
    channels rewritten 0.1 ms on; two of 415 dropped ticks got
    worse in RTL).  The intermediate pitches themselves are not
    rare -- GRA2_01 has 122 pitch writes corrected within three
    samples, the SCC driver's frequency byte order showing
    through the curve -- so coalescing them here would change far
    more than the two ticks that got worse, and it would make the
    output differ from the candidate the owner actually listened
    to.  A decode-side coalescing was built and recorded on
    2026-12-18, but the owner is holding it: the file pitch was
    right, yet the hardware route left previous pitches sounding
    in places on OPL3 and OPNA, and that is not understood well
    enough to ship.  The curve plays as written.
    """
    kept = []
    carried = dict(unit.parameters).get('score_boundaries', ())
    for at, reasons in sorted(carried):
        if not unit.start_sample < at < unit.end_sample:
            continue
        kind = _boundary_kind(unit, device, voices, at, reasons)
        if not kind.startswith('drop') and kept \
                and at - kept[-1] < _BOUNDARY_CLUSTER_MS * _SAMPLES_PER_MS:
            kind = 'drop:cluster'
        losses['score_boundary_' + kind.replace(':', '_')] += 1
        if not kind.startswith('drop'):
            kept.append(at)
    return set(kept)


def project_waves(performance, target_chip, clock, reserved=(), *, force=False, include_psg=False,
                  chips=None, score_boundaries=True):
    devices = {d.device_id:d for d in performance.devices}
    voices = {v.voice_id:v for v in performance.voices}
    if chips is None:
        chips = ('scc','huc6280','nesapu','psg') if include_psg else ('scc','huc6280','nesapu')
    units = [u for u in performance.units if devices[u.device_id].chip in chips
             and u.section not in ('pcm_dda','dpcm','noise') and u.role!='unpitched']
    # Two separate policies meet here.  Boundary selection belongs
    # to the OPM and OPNA arms alone: the YMF262 and Y8950
    # projections are exempt from score boundaries altogether, and
    # widening `selecting` would quietly switch a direct caller who
    # does ask for boundaries from all of them to the selected
    # ones.  That exemption is about score boundaries, though, not
    # about the source driver's enable toggles, so fragment removal
    # runs on every FM wave arm.  It also runs before lanes are
    # collected, because a lane made only of fragments shouldn't
    # hold a channel pair (or, on the two-voice Y8950, decide which
    # real lanes sound at all).
    selecting = target_chip in ('opm', 'opna')
    fragment_units = 0
    if target_chip in _FRAGMENT_TARGETS:
        kept_units = []
        for u in units:
            if devices[u.device_id].chip in _FRAGMENT_SOURCES \
                    and u.end_sample - u.start_sample \
                    < _FRAGMENT_UNIT_MS * _SAMPLES_PER_MS:
                fragment_units += 1
            else:
                kept_units.append(u)
        units = kept_units
    lanes = sorted({(u.device_id,u.channel) for u in units})
    if target_chip == 'opl3':
        from musical_opl3_target import (_OFFSETS as _opl3_offsets,
            _command as _opl3_command, _pitch as _opl3_pitch)
        # Each wave lane takes one YMF262 four-op pair, (0,3),
        # (1,4) or (2,5) in either bank, so at most six lanes fit
        # and a reserved channel on either side makes its pair
        # unavailable.  Algorithm 3 (both connection bits set, as
        # the Nuked core's routing shows) outputs OP1 with
        # self-feedback, OP3 modulated by OP2, and OP4 as a plain
        # carrier.  The chip then owns the voice's unity: one
        # F-number and one key-on on the primary channel, where the
        # earlier two-channel sine addition kept a distributed
        # voice together only by the writer's discipline and a
        # dropped write could leave a note silent or ringing
        # (owner's hardware listening, 2026-12-17).  A single
        # voice writes no waveform select at all.
        taken = set(reserved)
        free = [base for base in (0, 1, 2, 9, 10, 11)
                if base not in taken and base + 3 not in taken]
    elif target_chip == 'y8950':
        from musical_opl_target import (_OFFSETS as _y8950_offsets,
            _pitch as _y8950_pitch)
        # Each doubled voice takes four consecutive Y8950 channels,
        # one sine carrier per spectrum harmonic.  The chip has nine
        # FM channels, so two full voices fit; a third PSG voice
        # keeps its native AY lane and its doubling is omitted with
        # the capacity loss recorded.
        taken = set(reserved)
        free = [base for base in (0, 4)
                if all(base + k not in taken for k in range(4))]
    else:
        capacity = 8 if target_chip == 'opm' else 6
        free = [i for i in range(capacity) if i not in set(reserved)]
    allocation = dict(zip(lanes,free))
    opl3_twins = {}
    if target_chip == 'opl3':
        # NES APU lanes double when pairs remain free (owner,
        # 2026-12-17: the doubled probe gained body, with an
        # audible left/right timbre difference).  Every lane gets
        # its single pair first, so a twin can never take a pair
        # another lane needs; SCC, HuC6280 and PSG lanes do not
        # double.  The corresponding pair in the other bank is
        # preferred, then any pair still free.
        remaining = [base for base in free if base not in allocation.values()]
        apu = [lane for lane in lanes
               if lane in allocation and devices[lane[0]].chip == 'nesapu']
        for lane in apu:
            base = allocation[lane]
            corresponding = base + 9 if base < 9 else base - 9
            if corresponding in remaining:
                opl3_twins[lane] = corresponding
                remaining.remove(corresponding)
        for lane in apu:
            if lane not in opl3_twins and remaining:
                opl3_twins[lane] = remaining.pop(0)
    rows, losses = [], Counter()
    if fragment_units:
        losses['wave_fragment_units_not_sounded'] += fragment_units
    spectra = {}; opl3_patches = {}; opl3_used_pairs = set()
    for unit in units:
        target = allocation.get((unit.device_id,unit.channel))
        if target is None:
            losses['wave_channel_capacity_units_omitted'] += 1
            continue
        device=devices[unit.device_id]
        # A doubled APU lane renders the same spectrum-derived
        # patch twice: the original at WS0 panned left, the twin
        # with WS4 on the sounding operators panned right (OP2,
        # the pure modulator, stays WS0), with no detune or level
        # trim.  Waveform select needs no enable on the YMF262:
        # NEW=1 in the head initialization is enough, and 01h is
        # LSI TEST, which stays at zero.
        opl3_twin=opl3_twins.get((unit.device_id,unit.channel)) if target_chip=='opl3' else None
        opl3_renditions=(((target,0x10,None),(opl3_twin,0x20,4))
                         if opl3_twin is not None else ((target,0x30,None),))
        if device.chip=='huc6280' and any(isinstance(v,(tuple,list)) and len(v)>=3 and v[1]!=v[2] for _,v in unit.volume_curve):
            losses['wave_stereo_balance_folded_to_mono'] += 1
        if unit.role in ('noise','unpitched') or unit.section=='noise':
            # A finite periodic approximation is explicit, not mislabelled as
            # emulation of the source LFSR/noise transfer function.
            losses['noise_periodic_spectrum_approximation'] += 1
        if dict(unit.parameters).get('lfo_pitch_phase_unmodeled'):
            losses['huc_lfo_base_pitch_approximation'] += 1
        losses['opl3_4op_spectrum_approximation' if target_chip=='opl3'
               else 'four_harmonic_phase_free_wave_approximation'] += 1
        psg_noise_muted=False
        if device.chip=='psg' and any(v in voices and dict(voices[v].parameters).get('hardware_envelope')
                for _,v in unit.voice_curve):
            losses['psg_hardware_envelope_shape_not_doubled'] += 1
        def emit(at,reg,val,reason,port=0,order=0):
            rows.append(record(unit,at,bytes((0x54 if target_chip=='opm' else 0x56+port,reg,val&255)),reason,order))
        def emit_opl3(at,ch,reg,val,reason,order=0):
            rows.append(record(unit,at,_opl3_command(ch,reg,val&255),reason,order))
        def gate_off_opl3(at,reason,order=0):
            if last_pitch is None or not started:return
            block,fnum=last_pitch
            # Mute the sounding operators with the key-off: if the
            # key-off write is lost on the playback route, a
            # sustaining voice would otherwise ring past the phrase
            # end.  The next gate's full setup restores every TL, so
            # no note can start muted.
            for base,pan,ws in opl3_renditions:
                for ch,off in ((base,_opl3_offsets[base%9]),
                               (base+3,_opl3_offsets[(base+3)%9]),
                               (base+3,_opl3_offsets[(base+3)%9]+3)):
                    emit_opl3(at,ch,0x40+off,63,'gate end carrier mute',order)
                emit_opl3(at,base,0xb0+base%9,(block<<2)|(fnum>>8),reason,order)
        def emit_y8950(at,ch,reg,val,reason,order=0):
            rows.append(record(unit,at,bytes((0x5c,reg,val&255)),reason,order))
        def gate_off_y8950(at,reason,order=0):
            if last_pitch is None:return
            block,fnum=last_pitch
            for bank in range(len(spectrum.harmonics)):
                ch=target+bank
                emit_y8950(at,ch,0xb0+ch,(block<<2)|(fnum>>8),reason,order)
        started=False;last_pitch=None;mult_approx_noted=False
        opl3_identity=None;opl3_patch=None;opl3_tls=None;opl3_previous_at=None
        # Score-layer articulation boundaries carried as auxiliary
        # unit evidence (PSG/SCC): at an interior boundary the
        # sounding gate is re-articulated -- key-off, then key-on at
        # the same sample with the carried curve state -- so the
        # target EG restarts where the score partition starts a new
        # note.  On the OPM and OPNA arms only the boundaries that
        # _selected_score_boundaries judges to be note heads re-key;
        # the rest play through on their curve writes.  No such
        # evidence exists in legacy performances.
        # A caller may suppress them for a target whose EG makes
        # sub-frame re-articulations audible (the YMF262 and Y8950
        # projections: see musical_variants).
        if not score_boundaries:
            boundaries=set()
        elif selecting:
            boundaries=_selected_score_boundaries(unit,device,voices,losses)
        else:
            boundaries={at for at,_ in dict(unit.parameters).get('score_boundaries',())
                if unit.start_sample<at<unit.end_sample}
        for at in sorted(set(times(unit))|boundaries):
            voice=voices.get(curve_value(unit.voice_curve,at))
            identity=voice.voice_id if voice else device.chip
            if identity not in spectra:spectra[identity]=_spectrum(device,voice,losses)
            spectrum=spectra[identity]
            p=dict(voice.parameters) if voice else {}
            if device.chip=='psg' and voice is not None and 'mode' in p and not p['mode']&1:
                # A noise-only interval stays on the native AY; the FM
                # layer rests instead of pitching it.
                psg_noise_muted=True
                if started:
                    if target_chip=='opm': emit(at,8,target,'psg noise interval gate end')
                    elif target_chip=='opl3': gate_off_opl3(at,'psg noise interval gate end')
                    elif target_chip=='y8950': gate_off_y8950(at,'psg noise interval gate end')
                    else: emit(at,0x28,target%3|(4 if target>=3 else 0),'psg noise interval gate end')
                    started=False
                continue
            hz=curve_value(unit.pitch_curve,at) or p.get('base_frequency_hz')
            if not hz or not math.isfinite(hz) or hz<=0:
                losses['unknown_wave_pitch_intervals_muted'] += 1
                if target_chip=='opm': emit(at,0x20+target,7,'unknown pitch mute')
                elif target_chip=='opl3':
                    gate_off_opl3(at,'unknown pitch mute');started=False
                elif target_chip=='y8950': gate_off_y8950(at,'unknown pitch mute')
                else: emit(at,0xb4+target%3,0,'unknown pitch mute',target//3)
                continue
            level=_amplitude(unit,device,curve_value(unit.volume_curve,at))
            rearticulate=started and at in boundaries
            if target_chip=='opm':
                if rearticulate:emit(at,8,target,'score boundary gate end',order=-1)
                kc,kf,_=opm_pitch(hz,clock,clamp=True)
                emit(at,0x20+target,0xc7,'additive voice stereo')
                emit(at,0x38+target,0,'disable LFO')
                emit(at,0x28+target,kc,'musical pitch')
                emit(at,0x30+target,kf,'musical pitch fraction')
                for bank,(harmonic,amplitude) in enumerate(zip(spectrum.harmonics,spectrum.amplitudes)):
                    offset=target+bank*8
                    for reg,value in ((0x40,harmonic),(0x60,carrier_tl(level*amplitude)),
                                      (0x80,31),(0xa0,0),(0xc0,0),(0xe0,15)):
                        emit(at,reg+offset,value,'wave spectrum and musical volume')
                if not started:emit(at,8,0x78|target,'musical gate start')
                elif rearticulate:emit(at,8,0x78|target,'score boundary gate start')
            elif target_chip=='opl3':
                if rearticulate:
                    gate_off_opl3(at,'score boundary gate end',-1);started=False
                block,fnum=_opl3_pitch(hz,clock);pitch=(block,fnum)
                if identity not in opl3_patches:
                    opl3_patches[identity]=_opl3_4op_patch(spectrum)
                patch=opl3_patches[identity]
                harmonic=patch['partial_harmonic'];mult=_opl_mult_field(harmonic)
                if _OPL_MULT_ACTUAL[mult]!=harmonic and not mult_approx_noted:
                    losses['wave_harmonic_multiplier_approximated']+=1
                    mult_approx_noted=True
                # TL steps are 0.75 dB; the YMF262 range ends at 63,
                # so quieter components clamp.  The modulator keeps
                # its spectrum-derived depth while the sounding
                # operators follow the source volume curve.
                tls=(max(0,min(63,carrier_tl(level*patch['factors'][0]))),
                     patch['modulator_tl'],
                     max(0,min(63,carrier_tl(level*patch['factors'][1]))),
                     max(0,min(63,carrier_tl(level*patch['factors'][2]))))
                loop=performance.song_loop_sample
                restore_loop=(started and loop is not None
                              and opl3_previous_at is not None
                              and opl3_previous_at<loop<=at)
                if not started or restore_loop:
                    # The full operator setup belongs to the gate
                    # start (and to the first step after a song loop,
                    # whose repeat starts from the ending chip
                    # state).  Rewriting envelope registers or the
                    # key-on at volume steps audibly perturbs a
                    # sustained voice on the Nuked core, so steps
                    # below write only what actually changed.  Setup
                    # and level writes carry order -0.5 while pitch
                    # and keys stay at 0, so the assembler groups
                    # every lane's setup before the tick's A0/B0
                    # writes instead of letting later lanes trail
                    # earlier lanes' whole setups in the stream.
                    for base,pan,ws in opl3_renditions:
                        channels=(base,base,base+3,base+3)
                        offsets=(_opl3_offsets[base%9],_opl3_offsets[base%9]+3,
                                 _opl3_offsets[(base+3)%9],_opl3_offsets[(base+3)%9]+3)
                        for op in range(4):
                            off=offsets[op]
                            emit_opl3(at,channels[op],0x20+off,
                                      0x20|(mult if op==3 else 1),'4-op wave voice setup',-0.5)
                            emit_opl3(at,channels[op],0x40+off,tls[op],
                                      '4-op wave spectrum and musical volume',-0.5)
                            emit_opl3(at,channels[op],0x60+off,0xf0,'4-op wave voice setup',-0.5)
                            emit_opl3(at,channels[op],0x80+off,0x0f,'4-op wave voice setup',-0.5)
                            if ws is not None and op in (0,2,3):
                                emit_opl3(at,channels[op],0xe0+off,ws,
                                          '4-op APU twin waveform select',-0.5)
                        # Pan bits go on both pair members: the
                        # composite output is mixed from the
                        # secondary channel, so the primary alone
                        # would not place the layer.
                        emit_opl3(at,base,0xc0+base%9,
                                  pan|(patch['feedback']<<1)|1,
                                  '4-op wave feedback and connection',-0.5)
                        emit_opl3(at,base+3,0xc0+(base+3)%9,pan|1,
                                  '4-op wave connection',-0.5)
                        emit_opl3(at,base,0xa0+base%9,fnum&255,'musical pitch')
                        emit_opl3(at,base,0xb0+base%9,
                                  (block<<2)|(fnum>>8)|0x20,'musical pitch and gate')
                        opl3_used_pairs.add(base)
                else:
                    for base,pan,ws in opl3_renditions:
                        channels=(base,base,base+3,base+3)
                        offsets=(_opl3_offsets[base%9],_opl3_offsets[base%9]+3,
                                 _opl3_offsets[(base+3)%9],_opl3_offsets[(base+3)%9]+3)
                        if identity!=opl3_identity:
                            # A waveform or duty change inside the gate
                            # moves only the patch registers that differ;
                            # the envelope registers and the key stay
                            # untouched, so the voice morphs without
                            # retriggering.
                            if mult!=_opl_mult_field(opl3_patch['partial_harmonic']):
                                emit_opl3(at,base+3,0x20+offsets[3],0x20|mult,
                                          '4-op wave partial multiplier',-0.5)
                            if patch['feedback']!=opl3_patch['feedback']:
                                emit_opl3(at,base,0xc0+base%9,
                                          pan|(patch['feedback']<<1)|1,
                                          '4-op wave feedback and connection',-0.5)
                        for op,tl in enumerate(tls):
                            if tl!=opl3_tls[op]:
                                emit_opl3(at,channels[op],0x40+offsets[op],tl,
                                          '4-op wave spectrum and musical volume',-0.5)
                        if pitch!=last_pitch:
                            emit_opl3(at,base,0xa0+base%9,fnum&255,'musical pitch')
                            emit_opl3(at,base,0xb0+base%9,
                                      (block<<2)|(fnum>>8)|0x20,'musical pitch and gate')
                last_pitch=pitch;opl3_identity=identity;opl3_patch=patch
                opl3_tls=tls;opl3_previous_at=at
            elif target_chip=='y8950':
                if rearticulate:gate_off_y8950(at,'score boundary gate end',-1)
                block,fnum=_y8950_pitch(hz,clock);last_pitch=(block,fnum)
                for bank,(harmonic,amplitude) in enumerate(zip(spectrum.harmonics,spectrum.amplitudes)):
                    ch=target+bank;off=_y8950_offsets[ch]
                    # A 2-op unit in FM connection: the modulator is
                    # held silent and the carrier sounds the harmonic,
                    # as in the opl3 arm; the Y8950 has no waveform
                    # select, so no 0xe0 writes are emitted.
                    tl=max(0,min(63,carrier_tl(level*amplitude)))
                    mult=_opl_mult_field(harmonic)
                    if _OPL_MULT_ACTUAL[mult]!=harmonic and not mult_approx_noted:
                        losses['wave_harmonic_multiplier_approximated']+=1
                        mult_approx_noted=True
                    for reg,value in ((0x20+off,0x21),(0x40+off,63),
                                      (0x60+off,0xf0),(0x80+off,0x0f)):
                        emit_y8950(at,ch,reg,value,'wave spectrum silent modulator')
                    for reg,value in ((0x20+off+3,0x20|mult),(0x40+off+3,tl),
                                      (0x60+off+3,0xf0),(0x80+off+3,0x0f)):
                        emit_y8950(at,ch,reg,value,'wave spectrum and musical volume')
                    emit_y8950(at,ch,0xc0+ch,0,'additive voice')
                    emit_y8950(at,ch,0xa0+ch,fnum&255,'musical pitch')
                    emit_y8950(at,ch,0xb0+ch,(block<<2)|(fnum>>8)|0x20,'musical pitch and gate')
            else:
                from opm_target_vgm import _opna_pitch
                block,fnum,*_=_opna_pitch(hz,clock)
                ch,port=target%3,target//3
                # 28h exists on port 0 only, with bit 2 selecting
                # channels 3-5, exactly as the gate start and the
                # musical gate end already write it.  Passing the
                # channel's port here sent ch3-5 boundary key-offs
                # to port 1, where the chip ignores them, so those
                # lanes played every boundary legato by accident
                # (found 2026-12-18; fixed together with the
                # selection above, which more than pays for the
                # articulation this restores).
                if rearticulate:emit(at,0x28,ch|(4 if port else 0),'score boundary gate end',order=-1)
                emit(at,0xb0+ch,7,'additive voice',port)
                emit(at,0xb4+ch,0xc0,'additive stereo',port)
                emit(at,0xa4+ch,(block<<3)|(fnum>>8),'musical pitch high atomic',port)
                emit(at,0xa0+ch,fnum&255,'musical pitch low commit',port)
                for bank,(harmonic,amplitude) in enumerate(zip(spectrum.harmonics,spectrum.amplitudes)):
                    offset=ch+bank*4
                    for reg,value in ((0x30,harmonic),(0x40,carrier_tl(level*amplitude)),
                                      (0x50,31),(0x60,0),(0x70,0),(0x80,15),(0x90,0)):
                        emit(at,reg+offset,value,'wave spectrum and musical volume',port)
                if not started:emit(at,0x28,0xf0|ch|(4 if port else 0),'musical gate start')
                elif rearticulate:emit(at,0x28,0xf0|ch|(4 if port else 0),'score boundary gate start')
            started=True
        if (unit.end_sample==performance.end_sample and performance.song_loop_sample is not None
            and dict(unit.parameters).get('termination','source_observation_end') in ('observation_end','source_observation_end')):
            continue
        if device.chip!='psg' or started:
            if target_chip=='opl3':
                gate_off_opl3(unit.end_sample,'musical gate end',
                    -1 if unit.end_sample>unit.start_sample else 1)
            elif target_chip=='y8950':
                gate_off_y8950(unit.end_sample,'musical gate end',
                    -1 if unit.end_sample>unit.start_sample else 1)
            else:
                if target_chip=='opm':
                    emit(unit.end_sample,8,target,'musical gate end')
                else:
                    emit(unit.end_sample,0x28,target%3|(4 if target>=3 else 0),'musical gate end')
                # Same-source adjacent gates: stop precedes the next gate's setup/start.
                rows[-1]['order']=-1 if unit.end_sample>unit.start_sample else 1
        if psg_noise_muted:losses['psg_noise_only_intervals_not_doubled'] += 1
    if target_chip=='opl3' and opl3_used_pairs:
        # One pair-enable setup write covering exactly the pairs
        # this projection actually keyed.  The variant assembler
        # ORs it with the FM projection's own mask when a file
        # carries both, so the register still gets a single write
        # at the head.
        mask=sum(1<<((base//9)*3+base%9) for base in opl3_used_pairs)
        rows.insert(0,dict(sample=0,order=-2,command=bytes((0x5f,0x04,mask)),
            unit_id='',device_id='',source_indices=(),
            reason='OPL3 four-op pair enable'))
    if losses and not force:
        raise ValueError('Wave target requires approximation: '+', '.join(sorted(losses)))
    return rows,losses,allocation


def project_psg_opll(performance, *, dcsg_gain=.25, opna=False, force=False, opll_fm_device=None):
    """Render native PSG/SSG/OPLL units, plus DCSG's AY approximation."""
    from native_registers import encode_control
    devices={d.device_id:d for d in performance.devices}
    voices={v.voice_id:v for v in performance.voices}
    rows=[];losses=Counter()
    psg_units=[u for u in performance.units if devices[u.device_id].chip in ('psg','dcsg') or
               devices[u.device_id].chip in ('opna','opn') and u.section=='ssg' or
               devices[u.device_id].chip in ('huc6280','nesapu') and u.section=='noise']
    lanes=sorted({(u.device_id,u.channel) for u in psg_units},key=lambda x:(devices[x[0]].chip!='psg',x))
    lane_map={lane:(0xa0 if index<3 else 0x56,index%3) for index,lane in enumerate(lanes[:6 if opna else 3])}
    mixer={0xa0:63,0x56:63}
    noise_demands={0xa0:{},0x56:{}}
    # Merge channel controls with shared-generator controls on the same timeline.
    actions=[]
    for u in psg_units:
        if (u.device_id,u.channel) not in lane_map:
            losses['psg_channel_capacity_units_omitted']+=1;continue
        actions.extend((at,0,u) for at in times(u));actions.append((u.end_sample,-1 if u.end_sample>u.start_sample else 1,u))
    for at,rank,u in sorted(actions,key=lambda row:(row[0],row[1],row[2].unit_id)):
        device=devices[u.device_id];cmd,ch=lane_map[u.device_id,u.channel]
        def emit(reg,value,why):rows.append(record(u,at,bytes((cmd,reg,value&255)),why,rank))
        if rank:
            noise_demands[cmd].pop((u.device_id,u.channel),None)
            mixer[cmd]|=(1<<ch)|(8<<ch);emit(7,mixer[cmd],'musical silence');emit(8+ch,0,'musical gate end');continue
        voice=voices.get(curve_value(u.voice_curve,at));p=dict(voice.parameters) if voice else {}
        mode=p.get('mode', 2 if u.section=='noise' else 1)
        tone=p.get('tone_enabled',bool(mode&1));noise=p.get('noise_enabled',bool(mode&2))
        hz=curve_value(u.pitch_curve,at) or p.get('native_noise_rate_hz') or p.get('noise_rate_hz')
        effective_clock=AY_CLOCK if cmd==0xa0 else 2000000 # OPNA /4 at prescale6
        if tone and not hz:
            tone=False;losses['psg_unknown_pitch_interval_muted']+=1
        if hz and tone:
            period=max(1,min(4095,round(effective_clock/(16*hz))))
            emit(ch*2,period&255,'musical tone period low');emit(ch*2+1,period>>8,'musical tone period high')
        volume=curve_value(u.volume_curve,at,0) or 0
        if device.chip=='dcsg':
            from opn2_target_vgm import _dcsg_volume_for
            volume=_dcsg_volume_for(volume,dcsg_gain)
            losses['dcsg_ay_level_and_noise_approximation']+=1
        if device.chip in ('huc6280','nesapu'):
            amplitude=_amplitude(u,device,volume)
            volume=max(0,min(15,round(15+20*math.log10(amplitude)/3.19))) if amplitude>0 else 0
            if p.get('lfsr_mode'):losses['noise_lfsr_mode_substituted_by_ay']+=1
        if p.get('hardware_envelope'):volume=16
        mixer[cmd]=(mixer[cmd]&~((1<<ch)|(8<<ch))) | (0 if tone else 1<<ch) | (0 if noise else 8<<ch)
        emit(7,mixer[cmd],'musical tone/noise mode');emit(8+ch,volume&31,'musical volume')
        if noise and device.chip in ('dcsg','huc6280','nesapu'):
            if hz:
                exact=effective_clock/(16*hz);period=max(1,min(31,round(exact)))
                if not 1<=exact<=31:losses['noise_rate_clamped_to_ay_range']+=1
            else:
                period=16;losses['unknown_noise_rate_assumed_period16']+=1
            noise_demands[cmd][u.device_id,u.channel]=period
            if len(set(noise_demands[cmd].values()))>1:losses['shared_noise_period_conflict']+=1
            chosen=noise_demands[cmd][min(noise_demands[cmd])]
            emit(6,chosen,'AY noise rate; shared generator uses first source lane')
            losses['source_noise_spectrum_approximated_by_ay']+=1
    # Shared AY envelope/noise generator controls are separate musical effects.
    for c in performance.controls:
        device=devices[c.device_id];p=dict(c.parameters)
        owned=[dest for lane,dest in lane_map.items() if lane[0]==c.device_id]
        if owned and c.kind in ('ssg_noise','ssg_envelope_low','ssg_envelope_high','ssg_shape'):
            raw=encode_control(c,device)
            cmd=owned[0][0];value=raw[-1]
            source_clock=device.clock_hz if device.chip=='psg' else device.clock_hz/4
            target_clock=AY_CLOCK if cmd==0xa0 else 2000000
            if c.kind=='ssg_noise':
                value=max(1,min(31,round((value&31)*target_clock/source_clock)))
            # Envelope low/high must be projected as an atomic pair below.
            if c.kind.startswith('ssg_envelope_'):continue
            rows.append(dict(sample=c.sample,order=c.order,command=bytes((cmd,p['register'],value)),
                unit_id='',device_id=c.device_id,source_indices=c.source_indices,reason=c.kind))
    for device in performance.devices:
        owned=[dest for lane,dest in lane_map.items() if lane[0]==device.device_id]
        if not owned:continue
        period=0
        for c in performance.controls:
            if c.device_id!=device.device_id or c.kind not in ('ssg_envelope_low','ssg_envelope_high'):continue
            from native_registers import encode_control
            value=encode_control(c,device)[-1]
            period=(period&0xff00)|value if c.kind.endswith('low') else (period&255)|(value<<8)
            source_clock=device.clock_hz if device.chip=='psg' else device.clock_hz/4
            target_clock=AY_CLOCK if owned[0][0]==0xa0 else 2000000
            projected=max(1,min(65535,round(period*target_clock/source_clock)))
            for reg,v in ((11,projected&255),(12,projected>>8)):
                rows.append(dict(sample=c.sample,order=c.order,command=bytes((owned[0][0],reg,v)),
                    unit_id='',device_id=device.device_id,source_indices=c.source_indices,reason='shared envelope period'))
    opll_devices=[d for d in performance.devices if d.chip=='opll']
    for device in opll_devices[:1]:
        if device.clock_raw & 0x80000000:losses['vrc7_patch_rom_approximated_by_opll']+=1
        for u in (u for u in performance.units if u.device_id==device.device_id and device.device_id!=opll_fm_device):
            if not 0<=u.channel<9:continue
            ch=u.channel;last_pitch=0
            def emit(at,reg,v,why,order=0):rows.append(record(u,at,bytes((0x51,reg,v&255)),why,order))
            for at in times(u):
                hz=curve_value(u.pitch_curve,at)
                if not hz:losses['opll_unknown_pitch']+=1;continue
                pitches=[(abs(hz-3579545/72*max(1,min(511,round(hz*72*2**(19-b)/3579545)))*2**b/2**19),b) for b in range(8)]
                b=min(pitches)[1];f=max(1,min(511,round(hz*72*2**(19-b)/3579545)));last_pitch=(b<<1)|(f>>8)
                v=voices.get(curve_value(u.voice_curve,at));p=dict(v.parameters) if v else {}
                inst=p.get('instrument') or 0
                patch=p.get('custom_patch',())
                if inst==0:
                    for reg,value in enumerate(patch):
                        if value is not None:emit(at,reg,value,'native OPLL custom patch')
                level=curve_value(u.volume_curve,at,15)
                emit(at,0x30+ch,(inst<<4)|max(0,min(15,int(level if level is not None else 15))),'native OPLL instrument and volume')
                emit(at,0x10+ch,f&255,'musical OPLL pitch low')
                sustain=next((dict(c.parameters).get('sustain',0) for c in reversed(performance.controls) if c.device_id==device.device_id and c.channel==ch and c.kind=='opll_pitch_high' and c.sample<=at),0)
                emit(at,0x20+ch,16|(32 if sustain else 0)|(b<<1)|(f>>8),'musical OPLL gate and pitch')
            emit(u.end_sample,0x20+ch,last_pitch,'musical OPLL gate end',-1 if u.end_sample>u.start_sample else 1)
        # Shared non-rhythm controls retain explicit typed semantics.
        # A device consumed by an FM projection (opll_fm_device) has no
        # native lane in the output, so its shared controls must not
        # leak a native write into the target file either.
        for c in performance.controls:
            if device.device_id==opll_fm_device:continue
            if c.device_id==device.device_id and (c.section=='shared' and c.kind!='opll_patch'):
                rows.append(dict(sample=c.sample,order=c.order,command=encode_control(c,device),
                    unit_id='',device_id=device.device_id,source_indices=c.source_indices,reason='native OPLL rhythm/shared control'))
    if len(opll_devices)>1:losses['second_opll_device_omitted']+=len(opll_devices)-1
    if losses and not force:raise ValueError('Auxiliary target loss: '+', '.join(sorted(losses)))
    return rows,losses
