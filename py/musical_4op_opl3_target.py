"""OPM / OPNA four-operator FM on the YMF262 (OPL3).

One source lane takes one four-op group where the budget allows,
with nothing fitted and nothing clever (owner, 2026-12-19): the
operators carry over in logical order M1, C1, M2, C2, WS stays 0
everywhere, and parameters the YMF262 does not have are omitted.
The point is the OPL3 layer of the layered stack -- the layer
sounds beside the original, so pitch and gate times matter more
than timbre -- and the plain opl3 profile falls out of the same
projection, which is how the layer gets heard alone.

Algorithms 0 and 4 exist exactly on the YMF262.  Algorithm 5
fans one modulator out to three carriers, which no four-op
shape does, so it spends leftover channels the allocation did
not need on copies of M1 -- feedback included -- and only
falls back to shape 3 (two plain sines, no feedback) when no
spare is free; that fallback is what turned Fantasy Zone's
mul-15 FB7 hat into a thin metallic tone.  Algorithm 6 keeps
shape 3 with M2, M1, C1, C2 in op1..op4, because there the
connection really is exact and only the feedback goes,
feedback existing only on op1; algorithm 7 uses
shape 3 in logical order, where C1 stops sounding as itself and
becomes M2's modulator, since no four-op shape has four carriers.
Algorithms 1-3 have no such answer: each sums two modulators
into one operator, and a YMF262 shape never does that.  Three
candidate branches (plain serial, candidate 2's extra carrier,
and through's dropped input) stay untouched as the comparison
the owner already recorded; this integrated branch is what the
2026-12-21 recording analysis said to keep from each.  The
serial shape is the default, because it keeps every operator,
the feedback, and every envelope, and only reroutes one input
through the chain -- on the recordings that was the safest
floor and plainly the closest answer where the dropped chain
carried the gloss (GENPEI08, 35 of 36 segments, and 14 in the
same direction).  The one case serial cannot do is a front
chain that is the body behind a weak middle operator, which
chokes it to a sine; there the stronger chain stands alone.
No shape here invents a carrier, so candidate 2's defect -- an
in-song volume fade reaching only the source carrier while the
invented one sounds on in quiet sections -- is absent by
construction rather than patched around.

Parameter values travel by the measured December law the
listening material used, not by identity: TL is near-identity
until the YMF262's floor, AR halves, the decays take the
KS-aware rate law below, SL is D1L as it stands,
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

# Shapes are numbered (CNT primary << 1) | CNT secondary: 0 is
# the serial chain, 1 two stacks, 2 a carrier beside a chain of
# three, 3 a carrier, a pair and a carrier.  Logical operators
# are M1=0, C1=1, M2=2, C2=3.
#
# Algorithms 1-3, integrated: serial by default, the stronger
# chain alone when the input serial would choke is clearly the
# body.  "Clearly" is 12 TL steps, about 9 dB, between the two
# inputs that compete for the same operator: algorithm 1 weighs
# M1 against C1 (both feed M2), algorithm 2 weighs M1's direct
# input against M2, and algorithm 3 weighs C1 against M2.  TL
# alone cannot call the comparable cases -- GENPEI's P8 has M1
# and M2 a step apart, but one is the mul-7 gloss and the other
# the mul-1 body, and P5 keeps both chains alive -- so the
# margin exists to leave those on the serial default, which
# keeps all four operators, instead of flipping a coin with a
# threshold.  The inventory showed a real gap to put it in: the
# front-body timbres (P1, P9, P13, P15, P17) sit 15 to 66 steps
# apart and everything else at 11 or less.  A dead middle
# operator is covered by the same comparison, since the live
# chain then wins by a wide margin.
#
# The stronger-chain shapes keep the source's own chain and mute
# the rest.  Algorithm 2's front chain is M1 straight into C2,
# placed as the first of two stacks so M1 stays op1 and keeps
# its feedback, which is usually the brightness itself.  The
# three-operator chains (algorithm 1's M1 into M2 into C2, and
# algorithm 3's M1 into C1 into C2) sit in the
# serial shape behind a muted op1, because no YMF262 shape
# offers a chain of three starting at op1; the feedback goes
# with that, and there is no shape that saves both.
VARIANT = 'integrated'
_CHAIN_MARGIN = 12
# (competing inputs as (front, retained), stronger-chain shape,
# muted logical, logical operators in op1..op4)
_ALG_1_3_FRONT = {
    1: ((0, 1), 0, (1,), (1, 0, 2, 3)),
    2: ((0, 2), 1, (1, 2), (0, 3, 1, 2)),
    3: ((1, 2), 0, (2,), (2, 0, 1, 3)),
}


def _tl(operator):
    value = operator.get('tl')
    return 127 if value is None else value


def _merged_modulator_tl(algorithm, operators, logical):
    """Source TL for the retained input of a serial algorithm 1-3.

    2026-12-21 (GENPEI10 low end, adopted after listening): the serial shape
    keeps every operator, but the direct input the source summed
    into M2 (algorithm 1) or C2 (2 and 3) no longer arrives
    there, so the operator that used to receive two modulators
    receives one.  On GENPEI10's bass that missing input was
    worth about 4 dB of 500-2000 Hz body against the fundamental
    in an IKAOPM RTL single note, and restoring the retained
    input by the power sum of the two source inputs landed on
    the original (-28.0 against -28.7 dB) while the fundamental
    itself barely moved.  This is a restoration of modulation
    amount the source had, not a bass boost, and it is not exact
    conservation either: the lost direct input still sounds
    through the chain, so the single-note match is the evidence,
    not the algebra.

    The conservative scope the analysis recommended: the two
    inputs must share a multiple, because a retained mul-1
    operator cannot stand in for a lost mul-7 one -- the amount
    would come back in the wrong partials.  DT2 does not block
    it, since the YMF262 omits DT2 on modulators and both inputs
    land on the same pitch there anyway.  A front chain that won
    outright takes no compensation, and neither does a demoted
    pair, where the retained operator is not standing in for a
    sum at all.  Returns None when the rule does not apply.
    """
    if algorithm not in _ALG_1_3_FRONT or not operators:
        return None
    if _front_chain_wins(algorithm, operators):
        return None
    lost, retained = _ALG_1_3_FRONT[algorithm][0]
    if logical != retained:
        return None
    multiples = [1 if operators[i].get('mul') is None
                 else operators[i].get('mul') for i in (lost, retained)]
    if multiples[0] != multiples[1]:
        return None
    # Power sum in TL steps: TL runs 0.75 dB a step, so two equal
    # inputs restore 3.01 dB, four steps.
    difference = _tl(operators[retained]) - _tl(operators[lost])
    restored = 10 * math.log10(1 + 10 ** (0.75 * difference / 10)) / 0.75
    return max(0, round(_tl(operators[retained]) - restored))


def _front_chain_wins(algorithm, operators):
    """True when the front input is clearly the body."""
    if algorithm not in _ALG_1_3_FRONT or not operators:
        return False
    front, retained = _ALG_1_3_FRONT[algorithm][0]
    return _tl(operators[front]) <= _tl(operators[retained]) - _CHAIN_MARGIN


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
# The YMF262 has no multiples of 11, 13 or 14; its register
# values run 0.5, 1..10, 10, 12, 12, 15, 15.  On a modulator the
# nearest value only moves a partial, but on the pitch reference
# it moves the whole voice (a mul-13 carrier sat 138 cents low
# in GENPEI), so the channel pitch takes the ratio back, exactly
# as it already does for carrier DT2.  The modulators share that
# channel pitch and move with it, which is the same trade DT2
# folding makes: the carrier lands where the source put it.
_MUL_REGISTER = {11: 12, 13: 12, 14: 15}
_MUL_RATIO = {0: 0.5, 11: 10, 12: 12, 13: 12, 14: 15, 15: 15}


def _law_mul(multiple):
    multiple = 1 if multiple is None else multiple
    return _MUL_REGISTER.get(multiple, multiple)


def _pitch_ratio(operator):
    """Channel pitch correction for the reference operator."""
    multiple = operator.get('mul')
    multiple = 1 if multiple is None else multiple
    source = 0.5 if multiple == 0 else multiple
    register = _law_mul(multiple)
    actual = _MUL_RATIO.get(register, register)
    cents = _DT2_CENTS[operator.get('dt2') or 0]
    return source / actual * 2 ** (cents / 1200)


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
    # D1L as it stands.  The +1 this used to add put the floor
    # 3 dB deep everywhere, which the recording analysis flagged
    # and the decay law then made impossible to ignore: with the
    # first decay no longer running two to four times fast, a
    # D1L=0 operator spent half a second crossing that invented
    # 3 dB at the slow DR before the source's fast D2R was allowed
    # to start, so GENPEI03's intro kept 1-4 kHz about 10 dB
    # hotter than the OPM recording.  The source starts its second
    # decay from the peak when D1L=0, and now the YMF262 does too.
    # Sustain levels rise by 3 dB wherever D1L was under 15, which
    # is a level change the owner should hear as its own commit.
    return min(15, value or 0)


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


def _group_shape(algorithm, operators=None):
    """(shape, muted logical, logical operators in op1..op4)."""
    if algorithm in (1, 2, 3):
        if _front_chain_wins(algorithm, operators):
            _inputs, shape, muted, order = _ALG_1_3_FRONT[algorithm]
            return shape, tuple(muted), order
        return 0, (), (0, 1, 2, 3)
    if algorithm == 0:
        return 0, (), (0, 1, 2, 3)
    if algorithm == 4:
        return 1, (), (0, 1, 2, 3)
    if algorithm in (5, 6):
        # The only three-carrier shape puts its modulated pair in
        # the middle, so M1 moves to op2 and the feedback goes.
        return 3, (), (2, 0, 1, 3)
    return 3, (), (0, 1, 2, 3)


def _alg5_copy(channel, carrier):
    return (channel, [(0, channel, 0, False), (carrier, channel, 1, False)],
            [(channel, 0, True)], carrier)


def _layout(form, channels, algorithm, operators=None, extras=(), expand=False):
    """The chip voices one note takes, in the lane's fixed form.

    Each voice is (pitch channel, [(logical, channel, slot,
    muted)], [(channel, CNT, carries feedback)], pitch reference
    logical operator).  Slots are hardware slots: a group's
    op1..op4 are the primary's two operators and then the
    secondary's, and only the primary ever takes a pitch or a
    key, because the chip ignores the secondary's A0/B0.
    """
    if algorithm == 5 and expand and form != '2op_exact':
        # Algorithm 5 is one modulator driving three carriers, and
        # no four-op shape fans out: the three-carrier shape this
        # used to take modulated one carrier, left the other two
        # as plain sines at their carrier pitches, and lost the
        # feedback with M1's move to op2.  On a melodic patch that
        # only thins the gloss, but the classic drum patch (M1 and
        # all three carriers at mul 15, FB7, Fantasy Zone's hat)
        # is noise made entirely of that fan-out, and two sines
        # plus one unfeedbacked pair came out as a thin metallic
        # tone 18 dB short above 6 kHz against the IKAOPM render.
        # Leftover channels the allocation did not need fix it
        # without inventing anything: each spare carries a copy
        # of M1 -- feedback included, because a plain 2-op
        # channel's op1 is where feedback lives -- driving one
        # carrier, which is the source connection itself.  Two
        # spares make the note exact in topology; one spare still
        # keeps all three carriers modulated, with the group's
        # second stack carrying the copy that cannot have
        # feedback.  C2 stays in the lane's own channel(s), so the
        # pitch reference and its DT2/multiple fold do not move,
        # and each spare folds its own carrier.
        if form == '4op' and extras:
            primary, secondary = channels
            if len(extras) >= 2:
                entries = [(0, primary, 0, False), (3, primary, 1, False),
                           (1, secondary, 0, True), (2, secondary, 1, True)]
                voices = [(primary, entries,
                           [(primary, 0, True), (secondary, 1, False)], 3)]
                return voices + [_alg5_copy(extras[0], 1),
                                 _alg5_copy(extras[1], 2)]
            entries = [(0, primary, 0, False), (3, primary, 1, False),
                       (0, secondary, 0, False), (2, secondary, 1, False)]
            return [(primary, entries,
                     [(primary, 0, True), (secondary, 1, False)], 3),
                    _alg5_copy(extras[0], 1)]
        if form != '4op' and extras:
            voices = [_alg5_copy(channels[0], 3)]
            # _alg5_copy's reference is the carrier, 3 here, as before
            return voices + [_alg5_copy(ch, c) for ch, c in
                             zip(extras, (1, 2))]
    if form == '4op':
        primary, secondary = channels
        shape, muted, order = _group_shape(algorithm, operators)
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
    if algorithm == 2 and _front_chain_wins(algorithm, operators):
        # M1 was the body and M2 the weak middle, so the demoted
        # pair is M1 into C2, feedback included, not the last
        # stage that choked it.
        pair, cnt, feedback = (0, 3), 0, True
    elif algorithm == 3 and _front_chain_wins(algorithm, operators):
        # One modulator is all a demoted lane gets; C1 is the
        # front chain's output, so it stands in for that chain
        # (unmodulated, and without M1's feedback).
        pair, cnt, feedback = (1, 3), 0, False
    elif algorithm == 5:
        pair, cnt, feedback = (0, 3), 0, True
    elif algorithm in (6, 7):
        pair, cnt, feedback = (2, 3), 1, False
    else:
        pair, cnt, feedback = (2, 3), 0, False
    return [(channel,
             [(pair[0], channel, 0, False), (pair[1], channel, 1, False)],
             [(channel, cnt, feedback)], 3)]


def _opm_decay_db_s(parameter, ks):
    """OPM decay rate in dB/s at mid pitch, from the circuit.

    The equations are IKAOPM's EG (time counter, attenrate, the
    delta weights, TL<<3), the same derivation the December rate
    table used, not an emulator render.  R is 2*parameter plus
    the key-scale add, taken at a mid-pitch key code because the
    pricing below only ranks lanes against each other and a
    per-note pitch would make one timbre price differently by
    register.  OPNA lanes go through the same table here: its EG runs off
    a different clock, so the absolute rates are OPM's, and that wants its own check
    before this pricing is trusted on OPNA songs.
    """
    if not parameter:
        return 0.0
    tick = 3579580 / 64 / 3
    rate = min(63, 2 * parameter + (1, 3, 7, 15)[max(0, min(3, ks or 0))])
    if rate >= 48:
        base = {12: 1, 13: 2, 14: 4, 15: 8}[rate >> 2]
        if (rate >> 2) == 15:
            step = 8
        else:
            intensity = [0, .25, .5, .75][rate & 3]
            step = base * (1 - intensity) + base * 2 * intensity
        return step * tick * 0.09375
    probability = sum(2.0 ** -a for a in range(1, 15)
                      if (rate + 4 * a) % 64 in (48, 49, 50, 51, 54, 55, 57, 59))
    return probability * tick * 0.09375


def _envelope_seconds(operator, gate):
    """Integral of one operator's decay amplitude over a gate.

    Amplitude is 1 at the peak and the attack is not modelled,
    so a slow-attack operator still prices as if it were there
    from the first sample.  D1L runs 3 dB a step except 15,
    which the EG compares as 93 dB.  A floor of 0 means the
    second decay starts at once, whatever D1R says.
    """
    if gate <= 0:
        return 0.0
    d1l = operator.get('d1l') or 0
    floor = 93.0 if d1l >= 15 else 3.0 * d1l
    first = _opm_decay_db_s(operator.get('d1r'), operator.get('ks'))
    second = _opm_decay_db_s(operator.get('d2r'), operator.get('ks'))
    k = math.log(10) / 20
    if floor == 0:
        switch = 0.0
    elif first == 0:
        return gate
    else:
        switch = floor / first
    total = 0.0
    head = min(gate, switch)
    if head:
        total += (1 - math.exp(-k * first * head)) / (k * first) if first else head
    if gate > switch:
        start = math.exp(-k * floor)
        rest = gate - switch
        total += (start * (1 - math.exp(-k * second * rest)) / (k * second)
                  if second else start * rest)
    return total


def _demotion_loss(algorithm, operators, level, gate):
    """What one note loses when its lane drops to a 2-op pair.

    Amplitude integrated over the gate, in amplitude-seconds:
    each lost component counts at 10^(-0.75*TL/20), the source's
    own TL law, times the integral of its own decay envelope,
    and a chain counts at its bottleneck rather than at its
    loudest operator.  That distinction is the whole point -- a
    TL3 M1 behind a TL56 C1 looks precious operator by operator
    and costs almost nothing to drop, while a TL24 C1 in a
    four-operator body is the body.  A lost carrier takes the
    note's volume level as well, because the source level curve
    attenuated it; a lost modulator does not.

    2026-12-21: gate time alone used to stand in for
    the envelope, on the grounds that a deep floor behind a slow
    first decay is still near its peak for most of a note.  The
    integral keeps that property -- it is the actual amplitude,
    not a D1L discount -- and it fixes the case gate time got
    wrong.  In GENPEI10 four metallic notes with a 1.44-second
    gate and D1R28 held 82-88% of four lanes' loss and kept all
    four in four-op groups, while the low bass lane that was
    still sounding through the main section demoted and lost its
    feedback and its 500 Hz-and-up harmonics.  What the integral
    still does not see is the carrier in front of a modulator:
    a live modulator behind a carrier that died in 50 ms prices
    as live.  Attack is not modelled either.
    """
    def amp(logical, carrier=False):
        tl = _tl(operators[logical]) + ((level or 0) if carrier else 0)
        return (10 ** (-0.75 * max(0, tl) / 20)
                * _envelope_seconds(operators[logical], gate))
    if algorithm == 0:
        return amp(1)
    if algorithm == 1:
        return amp(0) + amp(1)
    if algorithm == 2:
        return (amp(1) + amp(2) if _front_chain_wins(algorithm, operators)
                else amp(0) + amp(1))
    if algorithm == 3:
        return (amp(0) + amp(2) if _front_chain_wins(algorithm, operators)
                else amp(1))
    if algorithm == 4:
        return amp(1, carrier=True)
    if algorithm == 5:
        return amp(1, carrier=True) + amp(2, carrier=True)
    if algorithm == 6:
        return amp(1, carrier=True)
    return amp(0, carrier=True) + amp(1, carrier=True)


def _lane_facts(units, voices):
    algorithms = set()
    loss = 0.0
    alg5_weight = 0.0
    for unit in units:
        voice = _voice(voices.get(_at(unit.voice_curve,
                                      unit.start_sample)))
        if voice:
            loss += _demotion_loss(
                voice.get('algorithm') or 0, voice['operators'],
                _at(unit.volume_curve, unit.start_sample),
                (unit.end_sample - unit.start_sample) / 44100)
            if (voice.get('algorithm') or 0) == 5 and \
                    _tl(voice['operators'][0]) < 64:
                # What the fan-out is worth on this lane: the two
                # carriers a pair would drop, envelope included.
                # A zero-length unit prices at zero, so the
                # crushed performance at time 0 in some packs
                # cannot claim a spare channel for a lane that
                # never plays algorithm 5 in the song, and a dead
                # M1 (TL 64 and up) does not either, because its
                # carriers really are sines in the source.
                # Scaled by M1's own amplitude, because what a
                # missing spare costs is the modulation: a drum
                # whose M1 sits at TL 0 loses its whole noise to
                # two plain sines, while a melodic patch with M1
                # at TL 35 only loses gloss, and carrier-seconds
                # alone would hand the spares to whichever lane
                # holds its notes longest (Fantasy Zone 03 and 13
                # both did exactly that before this factor).
                alg5_weight += _demotion_loss(
                    5, voice['operators'],
                    _at(unit.volume_curve, unit.start_sample),
                    (unit.end_sample - unit.start_sample) / 44100) * \
                    10 ** (-0.75 * _tl(voice['operators'][0]) / 20)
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
        demotion_loss=loss,
        alg5_weight=alg5_weight,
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
    that demote, whole lane at a time, to a 2-op pair in one
    leftover channel, cheapest lane first.  Fewest notes used to
    decide this, and the recordings showed what that costs: a
    lane can be quiet in note count and still carry the body
    (GENPEI07's four-operator stack, GENPEI13's bass), while a
    busy lane whose front operators are already dead keeps a
    group it cannot use.  _demotion_loss prices what the pair
    actually throws away, gate time included, so the group goes
    where it still does something.  Ties fall back to fewest
    notes, then sounding time.  Every lane stays
    audible; what a demoted lane loses is operators, not its
    place in the song.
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
                      key=lambda lane: (lanes[lane]['demotion_loss'],
                                        lanes[lane]['notes'],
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
    # Leftover channels nobody needed go to algorithm 5's fan-out
    # (see _layout).  This only ever spends channels the forms
    # above left free, so no lane changes form, no group moves,
    # and a song without algorithm 5 -- or without a spare --
    # allocates exactly as before.  One spare per lane first, in
    # order of what the fan-out is worth, because the first spare
    # restores a whole modulated carrier while the second only
    # gives the group's middle copy its feedback back (on a
    # demoted lane both restore a carrier, which the same order
    # still serves first).
    spares = list(leftover)
    extras = {lane: [] for lane in allocation}
    ranked = sorted(
        (lane for lane in allocation
         if allocation[lane][0] != '2op_exact'
         and lanes[lane].get('alg5_weight')),
        key=lambda lane: (-lanes[lane]['alg5_weight'], lane))
    for _round in range(2):
        for lane in ranked:
            if spares and len(extras[lane]) == _round:
                extras[lane].append(spares.pop(0))
    return {lane: (form, channels, tuple(extras[lane]))
            for lane, (form, channels) in allocation.items()}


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
    for form, channels, _extras in allocation.values():
        if form == '4op':
            mask |= 1 << PAIRS.index(channels)
    if mask:
        rows.append(dict(sample=0, order=-2,
                         command=bytes((0x5f, 0x04, mask)),
                         unit_id='', device_id='', source_indices=(),
                         reason='OPL3 four-op pair enable'))
    plan = {}
    for lane in sorted(allocation):
        form, channels, extras = allocation[lane]
        plan[str(lane)] = dict(
            form=form, channels=list(channels),
            alg5_channels=list(extras),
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

    def total_level(voice, algorithm, logical, muted, level, form=None):
        if muted:
            return 63
        tl = voice['operators'][logical].get('tl')
        tl = 127 if tl is None else tl
        if form == '4op':
            merged = _merged_modulator_tl(algorithm, voice['operators'],
                                          logical)
            if merged is not None:
                tl = merged
        if logical in _CARRIERS[algorithm]:
            tl += level or 0
        return _law_tl(tl)

    def emit_operator(unit, sample, voice, algorithm, entry, level, form):
        logical, channel, slot, muted = entry
        op = dict(voice['operators'][logical])
        if muted:
            op.update(ar=0, d1r=0, d1l=15, rr=15)
        offset = _OFFSETS[channel % 9] + 3 * slot
        multiple = _law_mul(op.get('mul'))
        # D2R experiment (2026-12-21): an operator with D2R uses
        # EGT=0, so the YMF262 keeps decaying past the sustain
        # level at the rate in the RR field, and that field takes
        # D2R under the same decay law as D1R.  The gate-end
        # rewrite below hands the field back to the true release
        # rate before the key-off, so the cost the December rule
        # carried -- rests filled with the previous note, which
        # GENPEI's gapless driver never showed and Fantasy Zone
        # showed everywhere -- is only paid while the gate runs.
        # Without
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
             total_level(voice, algorithm, logical, muted, level, form),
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
        form, channels, extras = allocation[lane]
        lane_units = []
        for unit in sorted(by_lane[lane],
                           key=lambda u: (u.start_sample, u.unit_id)):
            pitch_values = [_at(unit.pitch_curve, unit.start_sample),
                            *(hz for at, hz in unit.pitch_curve
                              if unit.start_sample <= at < unit.end_sample)]
            if any(hz is None or not math.isfinite(hz) or hz <= 0
                   for hz in pitch_values):
                losses['opl3_4op_unknown_pitch_units_muted'] += 1
                continue
            lane_units.append(unit)
        starts = [u.start_sample for u in lane_units]

        def leaves_idle(position, unit):
            if (performance.song_loop_sample is not None
                    and unit.end_sample == performance.end_sample
                    and dict(unit.parameters).get('termination')
                    == 'source_observation_end'):
                return False
            if any(other is not unit
                   and other.start_sample <= unit.end_sample < other.end_sample
                   for other in lane_units):
                return False
            if unit.end_sample > unit.start_sample:
                following = next((s for s in starts
                                  if s >= unit.end_sample), None)
                return following is None or following - unit.end_sample >= 44
            if position + 1 == len(lane_units):
                return True
            return starts[position + 1] - unit.start_sample >= 44

        # A lane that never rewrites also never needs the loop-point
        # restore below, which is what keeps gapless songs
        # byte-identical rather than merely equivalent.
        lane_rewrites = any(leaves_idle(i, u)
                            for i, u in enumerate(lane_units))
        for position, unit in enumerate(lane_units):
            times = sorted({unit.start_sample,
                            *(at for curve in (unit.pitch_curve,
                                               unit.volume_curve,
                                               unit.voice_curve)
                              for at, _ in curve
                              if unit.start_sample <= at < unit.end_sample)})
            state = {}
            previous = (object(), object(), object())
            counted = False
            sounding = None
            for sample in times:
                voice_id = _at(unit.voice_curve, sample)
                voice = _voice(voices.get(voice_id))
                if voice is None:
                    losses['opl3_4op_missing_voice'] += 1
                    continue
                algorithm = voice.get('algorithm') or 0
                level = _at(unit.volume_curve, sample)
                hz = _at(unit.pitch_curve, sample)
                expand = (unit.end_sample > unit.start_sample
                          and _tl(voice['operators'][0]) < 64)
                layout = _layout(form, channels, algorithm,
                                 voice['operators'], extras, expand)
                # A voice change inside one unit can shrink the
                # layout (algorithm 5's spares have nothing to do
                # in algorithm 3), and a channel the new layout
                # does not mention would otherwise ring at its old
                # pitch until the gate ends.  Key it off where it
                # drops out.
                for dropped in sorted(set(state)
                                      - {v[0] for v in layout}):
                    block, fnum = state.pop(dropped)
                    emit(unit, sample, -0.5, dropped,
                         0xb0 + dropped % 9,
                         (block << 2) | (fnum >> 8),
                         'OPL3 4-op spare channel key off')
                # The gate-end rewrite below answers for the voice
                # and layout actually sounding when the gate ends,
                # not the one the note started with.
                sounding = (voice, layout)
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
                    if (form == '4op' and any(
                            _merged_modulator_tl(algorithm, operators, i)
                            is not None for i in range(4))):
                        losses['opl3_4op_merged_modulator_restored_units'] += 1
                    if algorithm in (1, 2, 3):
                        losses['opl3_4op_front_chain_units'
                               if _front_chain_wins(algorithm, operators)
                               else 'opl3_4op_serial_alg13_units'] += 1
                    if algorithm == 5 and len(layout) > 1:
                        losses['opl3_4op_alg5_fanout_units'] += 1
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
                                          entry, level, form)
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
                # the folded DT2 and multiple belong to the voice,
                # not the pitch curve.  The A0/B0 pair always travels
                # together, which is the natural form for an FM
                # projection and the form the writer protects.
                if hz != previous[2] or voice_id != previous[0]:
                    for pitch_channel, _e, _c, reference in layout:
                        block, fnum = _pitch(
                            hz * _pitch_ratio(voice['operators'][reference]),
                            _CLOCK)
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
            # A note spanning the loop point needs its D2R state
            # written there.  Its setup sits before the loop, so a
            # repeat never replays it, and the final note's
            # gate-end rewrite would otherwise be the state the
            # repeat inherits -- seven key-ons across Fantasy Zone
            # decayed at the true release instead of D2R until the
            # next setup, which the file audit caught.  The writer
            # clears its dedup cache at the loop point, so this
            # write reaches the chip on the first pass too, where
            # it repeats the value already there.  Other registers
            # of a spanning note have the same pre-existing
            # exposure and are not this rule's to repair.
            loop = performance.song_loop_sample
            if (lane_rewrites and loop is not None
                    and unit.start_sample < loop < unit.end_sample):
                voice = _voice(voices.get(_at(unit.voice_curve, loop)))
                if voice is not None:
                    layout = _layout(form, channels,
                                     voice.get('algorithm') or 0,
                                     voice['operators'], extras,
                                     unit.end_sample > unit.start_sample
                                     and _tl(voice['operators'][0]) < 64)
                    for _p, entries, _c, _r in layout:
                        for logical, channel, slot, muted in entries:
                            op = voice['operators'][logical]
                            if muted or not op.get('d2r'):
                                continue
                            emit(unit, loop, -0.75, channel,
                                 0x80 + _OFFSETS[channel % 9] + 3 * slot,
                                 (_law_sl(op.get('d1l')) << 4)
                                 | _law_dr(op['d2r'], op.get('ks')),
                                 'OPL3 4-op second decay at loop point')
            held_loop = (performance.song_loop_sample is not None
                         and unit.end_sample == performance.end_sample
                         and dict(unit.parameters).get('termination')
                         == 'source_observation_end')
            if held_loop or not state:
                continue
            order = -1 if unit.end_sample > unit.start_sample else 1
            # Hand the RR field back to the true release rate
            # just before the key-off (2026-12-22, Fantasy Zone).
            # While the gate ran, EGT=0 with D2R in that field was
            # the second decay; left there, it also became the
            # release, so a D2R3/RR9 carrier rang through rests at
            # about 2.8 dB/s instead of hundreds.  Nothing here is
            # invented: the source had both rates, and the YMF262
            # holds them one at a time, so the projection writes
            # each one for the stretch where it applies.  The next
            # unit always re-emits its full voice, and because the
            # rewrite changed 80h, the writer's dedup lets that
            # setup write through even when the patch never
            # changed -- D2R is back before the next key-on.
            #
            # The rewrite shares the key-off's order and goes in
            # first, so the writer's stable sort keeps each voice's
            # rewrite beside its own key-off.  A separate earlier
            # order would gather every lane's rewrites at the head
            # of the tick, and with EGT=0 the fast rate would be
            # the sounding decay for as long as the rest of the
            # chunk takes to reach the chip.
            #
            # Only a key-off that leaves the lane idle for at least
            # a millisecond gets one.  Drivers put an ordinary
            # articulation one or two samples before the next note
            # (GENPEI and Fantasy Zone both, measured), while a
            # real rest in the same packs runs 5 ms and up, so a
            # millisecond sits in an empty valley between the two
            # rather than on a boundary either kind crowds.  The
            # envelope agrees with that placement: inside a
            # millisecond the melody case that started this
            # (D2R3/RR9, about 730 dB/s against 3) moves under
            # 1 dB, and a gap that short is not realized reliably
            # on hardware anyway, because the same-tick chunk
            # carrying the key-off and the next key-on takes a
            # comparable time to reach the chip.  The fastest
            # releases could move more on paper, but those belong
            # to drum operators already deeply decayed by their
            # key-off.  Keeping articulation untouched also keeps
            # gapless music byte-identical apart from the notes
            # that genuinely leave a lane idle, which is the
            # non-regression evidence that matters here.
            #
            # A zero-length unit that another unit at the same tick
            # supersedes never qualifies -- the trimmed previous
            # performances crushed at time 0 in some packs are
            # hundreds of those per lane, and rewriting each would
            # grow an already huge chunk to change state the next
            # setup overwrites in the same tick.  The last unit at
            # such a tick is different: its key-off is what leaves
            # the lane, and the lane may then sit idle for seconds,
            # so it takes the same millisecond test as any note.  A
            # lane's final note always qualifies, since what follows
            # it is the end of the song or the loop coming round.
            # One more condition came from auditing real files: a
            # lane is not idle while another unit spans this tick.
            # Some packs start a real note at time 0 underneath the
            # crushed performance, and the last phantom's rewrite
            # then landed on that note's registers, where a later
            # pitch change re-keyed it without a voice setup to put
            # D2R back (seven key-ons across Fantasy Zone).
            idle = leaves_idle(position, unit)
            if idle and sounding is not None:
                voice, layout = sounding
                rewritten = False
                for _pitch_channel, entries, _c, _ref in layout:
                    for logical, channel, slot, muted in entries:
                        op = voice['operators'][logical]
                        if muted or not op.get('d2r'):
                            continue
                        # The true release takes the same law as an
                        # operator without D2R -- identity, clamped
                        # 1-15, RR=0 rising to 1 because 0 never
                        # decays on the YMF262 -- so one voice does
                        # not carry two release conventions.
                        release = max(1, min(15, op.get('rr') or 0))
                        if release == _law_dr(op['d2r'], op.get('ks')):
                            continue
                        emit(unit, unit.end_sample, order, channel,
                             0x80 + _OFFSETS[channel % 9] + 3 * slot,
                             (_law_sl(op.get('d1l')) << 4) | release,
                             'OPL3 4-op true release at gate end')
                        rewritten = True
                if rewritten:
                    losses['opl3_4op_release_restored_units'] += 1
            for pitch_channel, (block, fnum) in sorted(state.items()):
                emit(unit, unit.end_sample, order,
                     pitch_channel, 0xb0 + pitch_channel % 9,
                     (block << 2) | (fnum >> 8), 'OPL3 4-op gate end')
    return rows, losses, plan
