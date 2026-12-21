"""OPM / OPNA four-operator FM on the YMF262 (OPL3).

One source lane takes one four-op group where the budget allows,
with nothing fitted and nothing clever (owner, 2026-12-19): the
operators carry over in logical order M1, C1, M2, C2, WS stays 0
everywhere, and parameters the YMF262 does not have are omitted.
The point is the OPL3 layer of the layered stack -- the layer
sounds beside the original, so pitch and gate times matter more
than timbre -- and the plain opl3 profile falls out of the same
projection, which is how the layer gets heard alone.

Algorithms 0 and 4 exist exactly on the YMF262.  Algorithms 5
and 6 use shape 3 with M2, M1, C1, C2 in op1..op4, which keeps
all three carriers sounding as themselves and pays with the
feedback, because feedback only exists on op1; algorithm 7 uses
shape 3 in logical order, where C1 stops sounding as itself and
becomes M2's modulator, since no four-op shape has four carriers.
Algorithms 1-3 have no such answer: each sums two modulators
into one operator, and a YMF262 shape never does that.  The
owner heard the candidates as single notes and as a full song
and got opposite answers from each, so the converter carries
them as separate dev branches for him to try.  The branches
share everything in this module except the ALG_1_3 table below.

Parameter values travel by the measured December law the
listening material used, not by identity: TL is near-identity
until the YMF262's floor, AR halves, the decays take the
KS-aware rate law below, SL gains one step,
RR carries as a value, and KS becomes the one-bit KSR by a
threshold.  The source volume curve attenuates the source
carriers only, before the TL law, exactly as the source register
values did; an operator a candidate shape happens to make
audible keeps its own TL.  DT1, SSG-EG, the LFO sensitivities, OPNA ch2's
per-operator frequencies and per-operator keying are omitted.
DT2 is the one omission that cannot be plain: on a carrier it
sits 600 to 950 cents off, which would break the unison the
layer exists for, so the pitch reference operator's DT2 folds
into its channel pitch instead.  That operator is C2 in a group
(a carrier in every algorithm); a lane living in two 2-op
channels folds C1 and C2 separately, since the channels have
pitches of their own.  The other operators' DT2 goes, so those
voices come out more in tune than the source.

The December GENPEI builds are the cautionary tale here.  Their
builder invented the pairs (6,9)(7,10)(8,11), so a seventh of
the notes never sounded, and it labelled operators in register
order while treating that order as the chain, which swapped C1
and M2.  This module therefore converts register order to
logical order once, at the door, uses only the six real pairs,
keys primaries only, and leaves 104h to the file-head
preparation before musical zero.  Changed-registers-only is
the writer's dedup, which this projection relies on rather
than duplicating: a full four-op voice is about twenty-two
writes, and rewriting it per note would leave the layer behind
the original in dense places.
"""
from collections import Counter
import math

from musical_fm_target import _at
from musical_opl3_target import _command, _pitch

# The one table the three dev branches differ in.  Each entry is
# (YMF262 shape, muted logical operators), logical operators
# numbered M1=0, C1=1, M2=2, C2=3, and shapes numbered
# (CNT primary << 1) | CNT secondary: 0 is the serial chain, 1
# two stacks, 2 a carrier beside a chain of three, 3 a carrier,
# a pair and a carrier.
#
# Candidate 2 through: the input that does not fit drops instead
# of being rerouted, and the chain that remains is the source's
# own.  Algorithms 1 and 2 drop M1 and keep C1 into M2 into C2;
# algorithm 3 drops M1 and C1 and keeps M2 into C2.  Muting the
# dropped operators inside the serial shape is what leaves that
# chain exact, and it costs the feedback along with M1.
VARIANT = 'cand2_through'
ALG_1_3 = {1: (0, (0,)), 2: (0, (0,)), 3: (0, (0, 1))}

# Register banks hold M1, M2, C1, C2; the chain runs M1, C1, M2,
# C2.  Every table below speaks logical order.
_LOGICAL = (0, 2, 1, 3)
# The six real four-op pairs and the channels they never claim.
PAIRS = ((0, 3), (1, 4), (2, 5), (9, 12), (10, 13), (11, 14))
LEFTOVER = (6, 7, 8, 15, 16, 17)
_OFFSETS = [0, 1, 2, 8, 9, 10, 16, 17, 18]
# Source carriers in logical order, per algorithm.
_CARRIERS = ((3,), (3,), (3,), (3,), (1, 3), (1, 2, 3), (1, 2, 3),
             (0, 1, 2, 3))
_DT2_CENTS = (0, 600, 781, 950)
_CLOCK = 14318180

# Measured 2026-12-08: IKAOPM's TL law is the textbook 0.75 dB
# per step and linear, and the Nuked YMF262 matches it
# step-for-step until its floor around TL 56 equivalent.  The
# table is that measurement, so a source TL meant as off (64 and
# up, of 127) lands on 63, the YMF262's quietest, instead of a
# clamp leaving it audible.
_TL_TABLE = ((0, 0), (8, 8), (16, 16), (24, 24), (32, 33), (40, 42),
             (48, 52), (52, 58), (56, 62), (64, 63), (127, 63))


def _law_tl(tl):
    if tl is None:
        return 0
    tl = max(0, min(127, int(tl)))
    for (x0, y0), (x1, y1) in zip(_TL_TABLE, _TL_TABLE[1:]):
        if tl <= x1:
            return int(round(y0 + (y1 - y0) * (tl - x0) / (x1 - x0)))
    return 63


def _law_ar(value):
    return 0 if not value else min(15, max(1, round(value / 2)))


def _law_dr(value, ks=0):
    # Decay rate law, shared by D1R and D2R (2026-12-21, from the
    # GENPEI hardware recordings and the circuit equations in
    # IKAOPM's EG and Nuked-OPL3).  The halving this replaces had
    # the right step size and the wrong origin: at KS 0-2 the
    # YMF262 decayed two to four times as fast as the source,
    # while KS 3 ran slightly slow, so the offset has to see KS.
    # With the caps, this picks the nearest YMF262 step at every
    # point of the mid-pitch rate table the analysis produced;
    # the caps are where the source rate itself saturates.  A
    # non-zero source rate never lands on 0, because DR=0 does
    # not mean slowest on the YMF262 -- the operator never leaves
    # the decay stage, so D1R=1 used to switch the whole decay,
    # EGT=0 included, off.  The floor remains: slow source rates
    # (KS 0, D1R/D2R up to 5) all collapse onto 1, the slowest
    # non-zero the chip has, which still decays about three times
    # as fast as a KS 0 rate of 2.  KS 3 also moves a lot with
    # pitch, and the mid-pitch choice here is that compromise.
    value = value or 0
    if value <= 0:
        return 0
    ks = max(0, min(3, ks or 0))
    offset = (-2, -1, -2, 2)[ks]
    cap = (13, 13, 12, 12)[ks]
    return min(cap, max(1, (value + offset) // 2))


def _law_sl(value):
    return min(15, (value or 0) + 1)


def _operator(raw):
    """One source operator under OPM field names, either chip."""
    op = dict(raw)
    if 'd1l' not in op:
        op['d1l'] = op.get('sl')
    if 'dt1' not in op:
        op['dt1'] = op.get('dt')
    return op


def _voice(voice):
    parameters = dict(voice.parameters) if voice else {}
    operators = parameters.get('operators') or ()
    if len(operators) != 4:
        return None
    parameters['operators'] = [_operator(operators[bank])
                               for bank in _LOGICAL]
    return parameters


def _group_shape(algorithm):
    """(shape, muted logical, logical operators in op1..op4)."""
    if algorithm in (1, 2, 3):
        if algorithm not in ALG_1_3:
            raise ValueError(
                'algorithms 1-3 need a candidate branch; this is '
                'the common base, which deliberately does not pick one')
        shape, muted = ALG_1_3[algorithm]
        return shape, tuple(muted), (0, 1, 2, 3)
    if algorithm == 0:
        return 0, (), (0, 1, 2, 3)
    if algorithm == 4:
        return 1, (), (0, 1, 2, 3)
    if algorithm in (5, 6):
        # The only three-carrier shape puts its modulated pair in
        # the middle, so M1 moves to op2 and the feedback goes.
        return 3, (), (2, 0, 1, 3)
    return 3, (), (0, 1, 2, 3)


def _layout(form, channels, algorithm):
    """The chip voices one note takes, in the lane's fixed form.

    Each voice is (pitch channel, [(logical, channel, slot,
    muted)], [(channel, CNT, carries feedback)], pitch reference
    logical operator).  Slots are hardware slots: a group's
    op1..op4 are the primary's two operators and then the
    secondary's, and only the primary ever takes a pitch or a
    key, because the chip ignores the secondary's A0/B0.
    """
    if form == '4op':
        primary, secondary = channels
        shape, muted, order = _group_shape(algorithm)
        slots = ((primary, 0), (primary, 1), (secondary, 0),
                 (secondary, 1))
        operators = [(logical, channel, slot, logical in muted)
                     for logical, (channel, slot) in zip(order, slots)]
        # Feedback lives on op1, so it survives only while M1 is
        # op1 and sounding.
        feedback = order[0] == 0 and 0 not in muted
        return [(primary, operators,
                 [(primary, (shape >> 1) & 1, feedback),
                  (secondary, shape & 1, False)], 3)]
    if form == '2op_exact':
        # Algorithms 4, 6 and 7 are each two plain 2-op channels
        # at the same two-channel cost as a group, feedback
        # included, and the CNT bits can change per note, so a
        # lane that never leaves those three loses nothing here.
        first, second = channels
        return [
            (first, [(0, first, 0, False), (1, first, 1, False)],
             [(first, 1 if algorithm == 7 else 0, True)], 1),
            (second, [(2, second, 0, False), (3, second, 1, False)],
             [(second, 0 if algorithm == 4 else 1, False)], 3),
        ]
    # One 2-op channel keeping C2 and whatever feeds it: M2 is
    # C2's modulator in algorithms 0-4, M1 feeds C2 directly in
    # 5, and in 6 and 7 C2 has no modulator, so M2 joins it as a
    # second carrier rather than being invented into one.
    channel = channels[0]
    if algorithm == 5:
        pair, cnt, feedback = (0, 3), 0, True
    elif algorithm in (6, 7):
        pair, cnt, feedback = (2, 3), 1, False
    else:
        pair, cnt, feedback = (2, 3), 0, False
    return [(channel,
             [(pair[0], channel, 0, False), (pair[1], channel, 1, False)],
             [(channel, cnt, feedback)], 3)]


def _lane_facts(units, voices):
    algorithms = set()
    for unit in units:
        times = sorted({unit.start_sample,
                        *(at for at, _ in unit.voice_curve
                          if unit.start_sample <= at < unit.end_sample)})
        for sample in times:
            voice = _voice(voices.get(_at(unit.voice_curve, sample)))
            if voice:
                algorithms.add(voice.get('algorithm') or 0)
    return dict(
        algorithms=algorithms,
        notes=len(units),
        sounding=sum(u.end_sample - u.start_sample for u in units),
        noise=any(dict(u.parameters).get('noise_enabled_observed')
                  for u in units))


def _allocate(lanes):
    """Fix every lane's form for the whole song; 104h never moves.

    Six groups are all the chip has, and an OPM song routinely
    uses eight lanes, so the overflow rule carries as much weight
    as the algorithm table.  The first steps are free: a lane
    that never leaves algorithms 4, 6 and 7 is exact as two 2-op
    channels, and the OPM noise lane is not a four-op voice in
    any meaningful sense.  Only lanes still overflowing after
    that demote, whole lane at a time, to the last stage in one
    leftover channel, fewest notes first.  Every lane stays
    audible; what a demoted lane loses is its front operators,
    not its place in the song.
    """
    forms = {}
    overflow = len(lanes) - len(PAIRS)
    if overflow > 0:
        # A lane the group would cost feedback or a partial
        # (anything touching 6 or 7) moves before a plain
        # algorithm-4 lane, which the group already holds exactly.
        exact = sorted(
            (lane for lane, facts in lanes.items()
             if facts['algorithms'] and facts['algorithms'] <= {4, 6, 7}),
            key=lambda lane: (not lanes[lane]['algorithms'] & {6, 7}, lane))
        for lane in exact[:overflow]:
            forms[lane] = '2op_exact'
        for lane in sorted(lanes):
            if len(forms) >= overflow:
                break
            if lane not in forms and lanes[lane]['noise']:
                forms[lane] = '2op_last_stage'
        rest = sorted((lane for lane in lanes if lane not in forms),
                      key=lambda lane: (lanes[lane]['notes'],
                                        lanes[lane]['sounding'], lane))
        for lane in rest:
            if len(forms) >= overflow:
                break
            forms[lane] = '2op_last_stage'
    groups = iter(PAIRS)
    leftover = iter(LEFTOVER)
    allocation = {}
    try:
        for lane in sorted(lanes):
            form = forms.get(lane, '4op')
            if form == '4op':
                channels = next(groups)
            elif form == '2op_exact':
                channels = (next(leftover), next(leftover))
            else:
                channels = (next(leftover),)
            allocation[lane] = (form, channels)
    except StopIteration:
        raise ValueError(
            'OPM/OPNA lanes exceed what one YMF262 can keep audible '
            f'({len(lanes)} lanes, six groups and six leftover channels)')
    return allocation


def project_4op_opl3(performance):
    """Project OPM and OPNA FM lanes; (rows, losses, plan).

    The caller decides whether the chip is free for this: the
    projection claims groups and leftover channels alike, so it
    does not share the YMF262 with OPLL, native or waveform
    lanes.  An empty source returns empty rows and no pair mask.
    """
    devices = {d.device_id: d for d in performance.devices}
    voices = {v.voice_id: v for v in performance.voices}
    units = [u for u in performance.units if u.section == 'fm'
             and devices[u.device_id].chip in ('opm', 'opna')]
    rows, losses = [], Counter()
    if not units:
        return rows, losses, {}
    by_lane = {}
    for unit in units:
        by_lane.setdefault((unit.device_id, unit.channel), []).append(unit)
    facts = {lane: _lane_facts(lane_units, voices)
             for lane, lane_units in by_lane.items()}
    allocation = _allocate(facts)
    mask = 0
    for form, channels in allocation.values():
        if form == '4op':
            mask |= 1 << PAIRS.index(channels)
    if mask:
        rows.append(dict(sample=0, order=-2,
                         command=bytes((0x5f, 0x04, mask)),
                         unit_id='', device_id='', source_indices=(),
                         reason='OPL3 four-op pair enable'))
    plan = {}
    for lane in sorted(allocation):
        form, channels = allocation[lane]
        plan[str(lane)] = dict(
            form=form, channels=list(channels),
            algorithms=sorted(facts[lane]['algorithms']),
            notes=facts[lane]['notes'], noise=facts[lane]['noise'])
        if form == '2op_last_stage':
            losses['opl3_4op_lane_demoted_last_stage'] += 1
            losses['opl3_4op_units_demoted_last_stage'] += facts[lane]['notes']
        elif form == '2op_exact':
            losses['opl3_4op_lane_in_two_2op_channels'] += 1

    def emit(unit, sample, order, channel, register, value, reason):
        rows.append(dict(sample=sample, order=order,
                         command=_command(channel, register, value),
                         unit_id=unit.unit_id, device_id=unit.device_id,
                         source_indices=unit.source_indices, reason=reason))

    def total_level(voice, algorithm, logical, muted, level):
        if muted:
            return 63
        tl = voice['operators'][logical].get('tl')
        tl = 127 if tl is None else tl
        if logical in _CARRIERS[algorithm]:
            tl += level or 0
        return _law_tl(tl)

    def emit_operator(unit, sample, voice, algorithm, entry, level):
        logical, channel, slot, muted = entry
        op = dict(voice['operators'][logical])
        if muted:
            op.update(ar=0, d1r=0, d1l=15, rr=15)
        offset = _OFFSETS[channel % 9] + 3 * slot
        multiple = op.get('mul')
        multiple = 1 if multiple is None else multiple
        if multiple in (11, 13, 14):
            multiple = 15 if multiple == 14 else 12
        # D2R experiment (2026-12-21): an operator with D2R uses
        # EGT=0, so the YMF262 keeps decaying past the sustain
        # level at the rate in the RR field, and that field takes
        # D2R under the same decay law as D1R.  The cost
        # is the true release rate for that operator.  Without
        # D2R the operator keeps EGT=1 and its real RR, except
        # RR=0, which on the YMF262 means never decaying rather
        # than the source's slowest rate, so it rises to 1.
        # Muted operators stay as they were.  No AM or vibrato:
        # the LFO sensitivities remain omissions.
        d2r = 0 if muted else (op.get('d2r') or 0)
        if d2r:
            egt, release = 0, _law_dr(d2r, op.get('ks'))
        else:
            egt, release = 1, max(1, min(15, op.get('rr') or 0)) if not muted else 15
        emit(unit, sample, -0.5, channel, 0x20 + offset,
             (egt << 5) | ((1 if (op.get('ks') or 0) >= 2 else 0) << 4)
             | multiple, 'OPL3 4-op voice operator flags')
        emit(unit, sample, -0.5, channel, 0x40 + offset,
             total_level(voice, algorithm, logical, muted, level),
             'OPL3 4-op voice operator level')
        emit(unit, sample, -0.5, channel, 0x60 + offset,
             (_law_ar(op.get('ar')) << 4) | _law_dr(op.get('d1r'), op.get('ks')),
             'OPL3 4-op voice operator attack/decay')
        emit(unit, sample, -0.5, channel, 0x80 + offset,
             (_law_sl(op.get('d1l')) << 4) | release,
             'OPL3 4-op voice operator sustain/release')
        emit(unit, sample, -0.5, channel, 0xe0 + offset, 0,
             'OPL3 4-op voice operator waveform (sine)')

    for lane in sorted(by_lane):
        form, channels = allocation[lane]
        for unit in sorted(by_lane[lane],
                           key=lambda u: (u.start_sample, u.unit_id)):
            pitch_values = [_at(unit.pitch_curve, unit.start_sample),
                            *(hz for at, hz in unit.pitch_curve
                              if unit.start_sample <= at < unit.end_sample)]
            if any(hz is None or not math.isfinite(hz) or hz <= 0
                   for hz in pitch_values):
                losses['opl3_4op_unknown_pitch_units_muted'] += 1
                continue
            times = sorted({unit.start_sample,
                            *(at for curve in (unit.pitch_curve,
                                               unit.volume_curve,
                                               unit.voice_curve)
                              for at, _ in curve
                              if unit.start_sample <= at < unit.end_sample)})
            state = {}
            previous = (object(), object(), object())
            counted = False
            for sample in times:
                voice_id = _at(unit.voice_curve, sample)
                voice = _voice(voices.get(voice_id))
                if voice is None:
                    losses['opl3_4op_missing_voice'] += 1
                    continue
                algorithm = voice.get('algorithm') or 0
                level = _at(unit.volume_curve, sample)
                hz = _at(unit.pitch_curve, sample)
                layout = _layout(form, channels, algorithm)
                if not counted:
                    counted = True
                    operators = voice['operators']
                    if any(o.get('dt1') for o in operators):
                        losses['opl3_4op_dt1_omitted_units'] += 1
                    if any(o.get('d2r') for o in operators):
                        losses['opl3_4op_d2r_as_egt0_release_units'] += 1
                    if any(o.get('ssg_eg_enabled') for o in operators):
                        losses['opl3_4op_ssg_eg_omitted_units'] += 1
                    if voice.get('pms') or voice.get('ams'):
                        losses['opl3_4op_lfo_sensitivity_omitted_units'] += 1
                    references = {voice_[-1] for voice_ in layout}
                    if any(operators[i].get('dt2') for i in references):
                        losses['opl3_4op_dt2_carrier_folded_units'] += 1
                    if any(o.get('dt2') for i, o in enumerate(operators)
                           if i not in references):
                        losses['opl3_4op_dt2_other_omitted_units'] += 1
                    if (voice.get('feedback') and not any(
                            carries for _p, _e, connections, _r in layout
                            for _c, _cnt, carries in connections)):
                        losses['opl3_4op_feedback_lost_units'] += 1
                    if dict(unit.parameters).get('noise_enabled_observed'):
                        losses['opl3_4op_noise_as_pitched_fm_units'] += 1
                    if dict(unit.parameters).get('channel3_special_observed'):
                        losses['opl3_4op_ch2_special_pitch_omitted_units'] += 1
                if voice_id != previous[0]:
                    left = voice.get('left')
                    right = voice.get('right')
                    pan = ((1 if left is None else left) << 5
                           | (1 if right is None else right) << 4)
                    for _pitch_channel, entries, connections, _ref in layout:
                        for entry in entries:
                            emit_operator(unit, sample, voice, algorithm,
                                          entry, level)
                        for channel, cnt, feedback in connections:
                            depth = (voice.get('feedback') or 0) if feedback else 0
                            emit(unit, sample, -0.5, channel,
                                 0xc0 + channel % 9,
                                 pan | (depth << 1) | cnt,
                                 'OPL3 4-op feedback/connection')
                elif level != previous[1]:
                    for _pitch_channel, entries, _c, _ref in layout:
                        for logical, channel, slot, muted in entries:
                            if logical in _CARRIERS[algorithm] and not muted:
                                emit(unit, sample, -0.5, channel,
                                     0x40 + _OFFSETS[channel % 9] + 3 * slot,
                                     total_level(voice, algorithm, logical,
                                                 muted, level),
                                     'OPL3 4-op carrier level')
                # A voice change re-pitches even at the same Hz:
                # the folded DT2 belongs to the voice, not the
                # pitch curve.  The A0/B0 pair always travels
                # together, which is the natural form for an FM
                # projection and the form the writer protects.
                if hz != previous[2] or voice_id != previous[0]:
                    for pitch_channel, _e, _c, reference in layout:
                        cents = _DT2_CENTS[
                            voice['operators'][reference].get('dt2') or 0]
                        block, fnum = _pitch(hz * 2 ** (cents / 1200), _CLOCK)
                        state[pitch_channel] = (block, fnum)
                        emit(unit, sample, -0.5, pitch_channel,
                             0xa0 + pitch_channel % 9, fnum & 255,
                             'OPL3 4-op pitch low')
                        emit(unit, sample, -0.5, pitch_channel,
                             0xb0 + pitch_channel % 9,
                             (1 << 5) | (block << 2) | (fnum >> 8),
                             'OPL3 4-op pitch high/key')
                previous = (voice_id, level, hz)
            # A note the source observation simply ran out on,
            # in a song that loops, is still sounding when the
            # loop comes round; inventing a key-off at the final
            # sample would cut it on every repeat after the first.
            held_loop = (performance.song_loop_sample is not None
                         and unit.end_sample == performance.end_sample
                         and dict(unit.parameters).get('termination')
                         == 'source_observation_end')
            for pitch_channel, (block, fnum) in sorted(state.items()):
                if held_loop:
                    break
                emit(unit, unit.end_sample,
                     -1 if unit.end_sample > unit.start_sample else 1,
                     pitch_channel, 0xb0 + pitch_channel % 9,
                     (block << 2) | (fnum >> 8), 'OPL3 4-op gate end')
    return rows, losses, plan
