"""Project SCC waveform voices to OPL3 4-op units plus 2-op extras.

Each SCC lane takes one YMF262 four-operator unit as its base voice:
the waveform's spectrum is fitted against a fixed candidate family
with a float model of the chip (the routing and pair layout are the
hardware ones, (p, p+3) per bank; the model was verified against
Nuked renders).  When the best fit leaves a concentrated harmonic
residual, spare 2-op channels are allocated as additive carriers for
the strongest residual harmonics (the _extra policy), in benefit
order across lanes.  Selection evidence (fit score, residual) is
reported per waveform in the plan, and unplaced lanes are explicit.
"""
import cmath
import math
from collections import Counter

from musical_opl3_target import _OFFSETS, _command, _pitch
from musical_wave_target import _amplitude, curve_value, times
from psg_scc_opm import carrier_tl

CLOCK = 14318180
_FS = CLOCK / 288.0
_MUL = (0.5, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 12, 12, 15, 15)
_K_MOD = 4.0
# (mod source per slot, output slots) per algorithm, slots in
# hardware chain order (A, B, C, D) = (primary op1, primary op2,
# secondary op1, secondary op2); -1 is the feedback self-input.
_TOPO = {
    0: ((-1, 0, 1, 2), (3,)),
    1: ((-1, 0, None, 2), (1, 3)),
    2: ((-1, None, 1, 2), (0, 3)),
    3: ((-1, None, 1, None), (0, 2, 3)),
}
_CARRIERS = {alg: outs for alg, (_, outs) in _TOPO.items()}
_FIT_HZ = 220.0


def _target_amps(waveform_hex):
    raw = bytes.fromhex(waveform_hex)
    x = [(b if b < 128 else b - 256) / 128 for b in raw]
    dc = sum(x) / 32
    ft = [sum((v - dc) * cmath.exp(-2j * math.pi * k * j / 32)
              for j, v in enumerate(x)) / 32 for k in range(17)]
    return [2 * abs(ft[k]) for k in range(16)]


def _model_harmonics(ops, alg, hz=_FIT_HZ, seconds=0.06):
    """Harmonic amplitudes 0..24 of one sustained 4-op voice."""
    n = int(_FS * seconds)
    gains = [10 ** (-0.75 * tl / 20) for _, tl in ops]
    incs = [_MUL[m] * hz / _FS for m, _ in ops]
    mods, outs = _TOPO[alg]
    phase = [0.0] * 4
    prev = [0.0] * 4
    start = int(_FS * 0.02)
    seg = []
    for i in range(n):
        cur = [0.0] * 4
        for s in range(4):
            src = mods[s]
            m = 0.0 if src is None or src == -1 else prev[src]
            cur[s] = math.sin(2 * math.pi * (phase[s] + _K_MOD * m)) * gains[s]
            phase[s] += incs[s]
        if i >= start:
            seg.append(sum(cur[s] for s in outs))
        prev = cur
    amps = [0.0] * 25
    period = _FS / hz
    cycles = int(len(seg) / period)
    seg = seg[:int(cycles * period)]
    if not seg:
        return amps
    for k in range(1, 25):
        w = complex(math.cos(-2 * math.pi * k * hz / _FS),
                    math.sin(-2 * math.pi * k * hz / _FS))
        acc = 0j
        power = 1 + 0j
        for v in seg:
            acc += v * power
            power *= w
        amps[k] = 2 * abs(acc) / len(seg)
    return amps


def _candidates():
    for alg in (0, 1, 2, 3):
        carriers = _CARRIERS[alg]
        mods = [s for s in range(4) if s not in carriers]
        for ratio in (1, 2, 3, 4, 5, 7):
            for level in (8, 16, 24, 32, 40, 48):
                ops = []
                for slot in range(4):
                    if slot in carriers:
                        ops.append((1, 0))
                    elif slot == mods[0]:
                        ops.append((ratio, level))
                    else:
                        ops.append((1, min(63, level + 8)))
                yield alg, tuple(ops)


_candidate_spectra = None


def _spectra():
    global _candidate_spectra
    if _candidate_spectra is None:
        _candidate_spectra = [(alg, ops, _model_harmonics(ops, alg))
                              for alg, ops in _candidates()]
    return _candidate_spectra


_fit_cache = {}


def fit_waveform(waveform_hex):
    """Best 4-op fit for one SCC waveform, with its harmonic residual.

    Returns dict(alg, ops, score, residual) where residual maps
    harmonic -> amplitude still missing, in the target's absolute
    DFT amplitude scale (the scale carrier_tl expects).
    """
    if waveform_hex in _fit_cache:
        return _fit_cache[waveform_hex]
    target = _target_amps(waveform_hex)
    t = target[1:16]
    tnorm = math.sqrt(sum(v * v for v in t)) or 1.0
    best = None
    for alg, ops, spectrum in _spectra():
        total = math.sqrt(sum(v * v for v in spectrum[1:])) or 1.0
        score = math.sqrt(sum((t[k] / tnorm - spectrum[k + 1] / total) ** 2
                              for k in range(15)))
        if best is None or score < best[0]:
            best = (score, alg, ops, spectrum, total)
    score, alg, ops, spectrum, total = best
    scale = tnorm / total
    residual = {}
    for k in range(1, 16):
        missing = target[k] - spectrum[k] * scale
        if missing > 0.02:
            residual[k] = missing
    result = dict(alg=alg, ops=ops, score=score, residual=residual)
    _fit_cache[waveform_hex] = result
    return result


def _scc_lanes(performance):
    by_id = {d.device_id: d for d in performance.devices}
    lanes = sorted({(u.device_id, u.channel) for u in performance.units
                    if by_id[u.device_id].chip == 'scc'})
    return lanes


def _record(unit, sample, command, reason, order=0):
    return dict(sample=sample, order=order, command=command,
                unit_id=unit.unit_id if unit else '',
                device_id=unit.device_id if unit else '',
                source_indices=unit.source_indices if unit else (),
                reason=reason)


_PAIR_PRIMARIES = (0, 1, 2, 9, 10, 11)


def project_scc_opl3_base(performance, reserved, *, force=False):
    """Place SCC lanes on 4-op pairs and emit their base voices.

    Returns (rows, losses, placements, used_channels); placements
    maps each placed lane to its primary channel.  Lanes that find
    no free pair are counted in the losses and left to the caller
    (which raises unless force).
    """
    voices = {v.voice_id: v for v in performance.voices}
    devices = {d.device_id: d for d in performance.devices}
    lanes = _scc_lanes(performance)
    rows, losses = [], Counter()
    used = set(reserved)
    placements = {}
    for lane in lanes:
        for primary in _PAIR_PRIMARIES:
            if primary not in used and primary + 3 not in used:
                placements[lane] = primary
                used.add(primary)
                used.add(primary + 3)
                break
        else:
            losses['scc_opl3_lanes_omitted_capacity'] += 1
    if placements:
        mask = 0
        for primary in placements.values():
            bank, local = divmod(primary, 9)
            mask |= 1 << (bank * 3 + local)
        rows.append(dict(sample=0, order=-2,
                         command=bytes((0x5f, 0x04, mask)),
                         unit_id='', device_id='', source_indices=(),
                         reason='OPL3 four-op pair enable (SCC)'))
    fits = {}

    def fit_of(voice):
        p = dict(voice.parameters) if voice else {}
        whex = p.get('waveform_hex')
        if not whex:
            return None
        if whex not in fits:
            fits[whex] = fit_waveform(whex)
        return fits[whex]

    for unit in performance.units:
        lane = (unit.device_id, unit.channel)
        if lane not in placements:
            continue
        device = devices[unit.device_id]
        primary = placements[lane]
        owners = [(primary, 0), (primary, 1), (primary + 3, 0), (primary + 3, 1)]

        def emit(at, ch, reg, val, reason, order=0):
            rows.append(_record(unit, at, _command(ch, reg, val), reason, order))

        started = False
        last_pitch = None
        last_fit = None
        last_level = None
        for at in times(unit):
            voice = voices.get(curve_value(unit.voice_curve, at))
            fit = fit_of(voice)
            if fit is None:
                losses['scc_opl3_waveform_missing'] += 1
                continue
            hz = curve_value(unit.pitch_curve, at)
            if not hz or not math.isfinite(hz) or hz <= 0:
                losses['scc_opl3_unknown_pitch_muted'] += 1
                continue
            level = _amplitude(unit, device,
                               curve_value(unit.volume_curve, at))
            block, fnum = _pitch(hz, CLOCK)
            last_pitch = (block, fnum)
            if fit is not last_fit:
                alg, ops = fit['alg'], fit['ops']
                for slot, (mul, tl) in enumerate(ops):
                    ch, oslot = owners[slot]
                    off = _OFFSETS[ch % 9] + 3 * oslot
                    emit(at, ch, 0x20 + off, 0x20 | mul, 'SCC 4-op operator flags', -0.5)
                    emit(at, ch, 0x60 + off, 0xf0, 'SCC 4-op operator attack/decay', -0.5)
                    emit(at, ch, 0x80 + off, 0x04, 'SCC 4-op operator sustain/release', -0.5)
                    emit(at, ch, 0xe0 + off, 0, 'SCC 4-op operator waveform', -0.5)
                    if slot not in _CARRIERS[alg]:
                        emit(at, ch, 0x40 + off, tl,
                             'SCC 4-op modulator level', -0.5)
                emit(at, primary, 0xc0 + primary % 9,
                     0x30 | ((alg >> 1) & 1), 'SCC 4-op connection (primary)', -0.5)
                emit(at, primary + 3, 0xc0 + (primary + 3) % 9,
                     0x30 | (alg & 1), 'SCC 4-op connection (secondary)', -0.5)
                last_fit = fit
                last_level = None
            if level != last_level:
                atten = max(0, min(63, carrier_tl(level))) if level > 0 else 63
                for slot in _CARRIERS[fit['alg']]:
                    ch, oslot = owners[slot]
                    off = _OFFSETS[ch % 9] + 3 * oslot
                    base_tl = fit['ops'][slot][1]
                    emit(at, ch, 0x40 + off,
                         min(63, base_tl + atten) if level > 0 else 63,
                         'SCC 4-op carrier level', -0.5)
                last_level = level
            emit(at, primary, 0xa0 + primary % 9, fnum & 255, 'SCC 4-op pitch low')
            emit(at, primary, 0xb0 + primary % 9,
                 (1 << 5) | (block << 2) | (fnum >> 8), 'SCC 4-op pitch and gate')
            started = True
        if started and last_pitch is not None:
            block, fnum = last_pitch
            emit(unit.end_sample, primary, 0xb0 + primary % 9,
                 (block << 2) | (fnum >> 8), 'SCC 4-op gate end',
                 -1 if unit.end_sample > unit.start_sample else 1)
        losses['scc_four_op_spectrum_approximation'] += 1
    plan = dict(scc_opl3_allocation={str(k): v for k, v in placements.items()},
                scc_opl3_fits={whex[:16]: dict(alg=f['alg'], score=round(f['score'], 4),
                                               residual=sorted(f['residual']))
                               for whex, f in fits.items()})
    return rows, losses, placements, used, plan


def project_scc_opl3_extras(performance, placements, used, *, force=False):
    """Add 2-op additive carriers for concentrated fit residuals.

    A lane wants extras when its best fit is not already tight and
    the missing energy concentrates in a few harmonics; grants are
    benefit-ordered (residual energy x sounding duration) while
    free channels remain, at most two carriers per lane.
    """
    voices = {v.voice_id: v for v in performance.voices}
    devices = {d.device_id: d for d in performance.devices}
    rows, losses = [], Counter()
    fits = {}
    wants = []
    for lane, primary in placements.items():
        units = [u for u in performance.units
                 if (u.device_id, u.channel) == lane]
        duration = sum(u.end_sample - u.start_sample for u in units)
        best_score, resid_energy, resid = None, 0.0, {}
        for u in units:
            voice = voices.get(curve_value(u.voice_curve, u.start_sample))
            p = dict(voice.parameters) if voice else {}
            whex = p.get('waveform_hex')
            if not whex:
                continue
            if whex not in fits:
                fits[whex] = fit_waveform(whex)
            f = fits[whex]
            energy = sum(v * v for v in f['residual'].values())
            if best_score is None or f['score'] > best_score:
                best_score, resid_energy, resid = f['score'], energy, f['residual']
        if best_score is None or best_score <= 0.08 or resid_energy <= 0:
            continue
        top = sorted(resid.items(), key=lambda kv: -kv[1])[:2]
        share = sum(v * v for _, v in top) / resid_energy
        if share < 0.35:
            continue
        wants.append((-(resid_energy * duration), lane, top))
    wants.sort()
    granted = {}
    free = [ch for ch in range(18) if ch not in used]
    for _, lane, top in wants:
        take = []
        for harmonic, amp in top:
            if not free:
                break
            take.append((free.pop(0), harmonic, amp))
        if take:
            granted[lane] = take
        else:
            losses['scc_opl3_extra_channels_unavailable'] += 1
    for unit in performance.units:
        lane = (unit.device_id, unit.channel)
        if lane not in granted:
            continue
        device = devices[unit.device_id]
        started = set()

        def emit(at, ch, reg, val, reason, order=0):
            rows.append(_record(unit, at, _command(ch, reg, val), reason, order))

        last_pitch = None
        for at in times(unit):
            hz = curve_value(unit.pitch_curve, at)
            if not hz or not math.isfinite(hz) or hz <= 0:
                continue
            level = _amplitude(unit, device,
                               curve_value(unit.volume_curve, at))
            block, fnum = _pitch(hz, CLOCK)
            last_pitch = (block, fnum)
            for ch, harmonic, amp in granted[lane]:
                off = _OFFSETS[ch % 9]
                if ch not in started:
                    for reg, val in ((0x20 + off, 0x21), (0x40 + off, 63),
                                     (0x60 + off, 0xf0), (0x80 + off, 0x0f),
                                     (0xe0 + off, 0),
                                     (0x20 + off + 3, 0x20 | harmonic),
                                     (0x60 + off + 3, 0xf0),
                                     (0x80 + off + 3, 0x0f),
                                     (0xe0 + off + 3, 0)):
                        emit(at, ch, reg, val, 'SCC extra carrier setup', -0.5)
                    emit(at, ch, 0xc0 + ch % 9, 0x30, 'SCC extra carrier stereo', -0.5)
                    started.add(ch)
                tl = max(0, min(63, carrier_tl(level * amp))) if level > 0 else 63
                emit(at, ch, 0x40 + off + 3, tl, 'SCC extra carrier level', -0.5)
                emit(at, ch, 0xa0 + ch % 9, fnum & 255, 'SCC extra pitch low')
                emit(at, ch, 0xb0 + ch % 9,
                     (1 << 5) | (block << 2) | (fnum >> 8), 'SCC extra pitch and gate')
        if last_pitch is not None:
            block, fnum = last_pitch
            for ch, _, _ in granted[lane]:
                emit(unit.end_sample, ch, 0xb0 + ch % 9,
                     (block << 2) | (fnum >> 8), 'SCC extra gate end',
                     -1 if unit.end_sample > unit.start_sample else 1)
    plan = dict(scc_opl3_extras={str(k): [list(t) for t in v]
                                 for k, v in granted.items()})
    return rows, losses, plan
