"""Project SCC waveform voices to FM by fitting parameters (SCCv2).

The established SCC-to-FM routes copy the waveform's spectrum with
additive carriers or a fixed 4-op fit family.  This opt-in route
instead builds, per song, an FM voice that behaves like the SCC
voice: the waveform's harmonic spectrum is covered by two parallel
2-op stacks whose multiples come from an analytic Bessel-atom
cover, the stack levels and waveform/feedback seasoning are fitted
against renders of the target core, and the Konami driver's
software envelope (Attack / 1st Decay / 2nd Decay / Sustain /
Release) is read from each note's volume trajectory and fitted as
FM envelope rates against renders of a representative note.  A
note's peak volume sets its carrier level once; the fitted
envelope does the rest, with no per-frame level chasing.

Segmentation, fitting and emission follow the SALAMD01 experiment
of 2026-11-25/26 (field note 2026-11-26_scc_to_fm_parametric_
envelope).  Envelope classes are per waveform: on the SCC the
software envelope program belongs to the instrument, so one
envelope is fitted per distinct waveform from its most exemplary
note, plus a fixed class for flat sustained notes.

Fitting renders use the designated cores: Nuked for OPL3, the
IKAOPM RTL simulator for OPM, libvgm/ymfm for OPNA (the final
judgement is the owner's listening, as with the experiment).
Renderer locations come from the environment variables
MSX_SCCV2_NUKED_RENDER, MSX_SCCV2_IKAOPM_SIM and MSX_SCCV2_VGM2WAV
(the MSX_SCCFM_* spellings are accepted as legacy aliases), falling
back to this machine's development paths; a target whose renderer is
missing makes the projection unavailable with that reason.
tools/scc_v2/setup_renderers.sh installs the three renderers.
The conversion path stays standard-library only.

The fitting machinery (waveform analysis, patch and envelope
fits, emission) is shared with the HuC6280 route in
huc6280_v2.py: segmentation, fits and the projectors are
parameterized by the source's waveform/volume extraction and its
label, and the SCC entry points below keep their established
behavior.
"""
import cmath
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import wave
from collections import Counter

from musical_opl3_target import _OFFSETS as _OPL3_OFFSETS, _command as _opl3_command, _pitch as _opl3_pitch
from musical_wave_target import curve_value, record as _wave_record
from opm_target_vgm import _opna_pitch
from psg_scc_opm import opm_pitch

TICK = 735  # source samples per 1/60 s tick at 44.1 kHz
OPL3_CLOCK = 14318180
OPM_CLOCK = 3579545
OPNA_FIT_CLOCK = 7987200  # probe clock for OPNA fits (song clock is the variant's)
RR_OFF = 14  # OPL3 key-off release rewrite (the in-note RR stays the sustain decay)

_RENDERER_ENV = {
    'opl3': ('MSX_SCCV2_NUKED_RENDER', 'MSX_SCCFM_NUKED_RENDER',
             '/home/hatch/workspace/opl3_preset_explore/render_nuked'),
    'opm': ('MSX_SCCV2_IKAOPM_SIM', 'MSX_SCCFM_IKAOPM_SIM',
            '/home/hatch/workspace/IKAOPM-verilator_dev/build/obj_dir/ikaOPM_sim'),
    'opna': ('MSX_SCCV2_VGM2WAV', 'MSX_SCCFM_VGM2WAV',
             '/home/hatch/workspace/libvgm_src/build/bin/vgm2wav'),
}


def _renderer(target):
    env, legacy_env, fallback = _RENDERER_ENV[target]
    path = os.environ.get(env) or os.environ.get(legacy_env) or fallback
    if not Path(path).is_file():
        raise ValueError(
            f'SCCv2 {target} renderer not available: {path} '
            f'(set {env} to the renderer executable)')
    return path


def _render(target, vgm_path, wav_path):
    exe = _renderer(target)
    if target == 'opl3':
        cmd = [exe, str(vgm_path), str(wav_path), '1.0']
    elif target == 'opm':
        cmd = [exe, str(vgm_path), '--output', str(wav_path)]
    else:
        cmd = [exe, '--loops', '0', '--fade', '0', str(vgm_path), str(wav_path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=600)


def _read_wav_mono(path):
    with wave.open(str(path), 'rb') as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    x = struct.unpack(f'<{len(raw) // 2}h', raw)
    if channels > 1:
        x = x[0::channels]
    return rate, [float(v) for v in x]


def _harmonic_amps(rate, samples, f0, count=16):
    """Hann-windowed harmonic magnitudes of the sustained segment."""
    seg = samples[int(0.15 * rate):int(0.33 * rate)]
    n = len(seg)
    hann = [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]
    norm = sum(hann)
    amps = []
    for k in range(1, count + 1):
        acc = 0j
        step = cmath.exp(-2j * math.pi * k * f0 / rate)
        power = 1 + 0j
        for i, v in enumerate(seg):
            acc += v * hann[i] * power
            power *= step
        amps.append(abs(acc) * 2 / norm)
    rms = math.sqrt(sum(v * v for v in seg) / n) if n else 0.0
    return amps, rms


def _tick_rms_db(rate, samples, ticks):
    """Per-tick RMS in dB relative to the peak tick, floored at -55 dB."""
    per_tick = rate / 60.0
    rms = []
    for k in range(ticks):
        seg = samples[int(k * per_tick):int((k + 1) * per_tick)]
        rms.append(math.sqrt(sum(v * v for v in seg) / len(seg)) if seg else 0.0)
    peak = max(rms) if rms else 0.0
    if peak <= 0:
        return [-55.0] * ticks
    return [20 * math.log10(max(v / peak, 10 ** (-55 / 20))) for v in rms]


def _dist(fit, target):
    """Per-harmonic dB distance with a penalty on excess harmonics."""
    fmax = max(fit) or 1.0
    gmax = max(target) or 1.0
    total = 0.0
    excess = 0.0
    for f, g in zip(fit, target):
        d = (20 * math.log10(max(f / fmax, 10 ** (-48 / 20)))
             - 20 * math.log10(max(g / gmax, 10 ** (-48 / 20))))
        total += d * d
        if d > 3:
            excess += (d - 3) ** 2
    return total + 2 * excess


# ---- waveform analysis: harmonic spectrum and the Bessel-atom cover ----

def _bessel_j(n, x):
    """Bessel function J_n(x) for integer n (either sign), series form."""
    if n < 0:
        return (-1) ** (-n) * _bessel_j(-n, x)
    total = 0.0
    term = (x / 2) ** n / math.factorial(n)
    k = 0
    while abs(term) > 1e-18 or k < 4:
        total += term
        k += 1
        term *= -(x * x / 4) / (k * (k + n))
        if k > 200:
            break
    return total


def _atom_vec(c, m, beta):
    v = [0.0] * 16
    for k in range(-12, 13):
        h = c + k * m
        if h == 0:
            continue
        a = _bessel_j(k, beta)
        if h < 0:
            h = -h
            if k % 2:
                a = -a
        if 1 <= h <= 16:
            v[h - 1] += a
    return [abs(x) for x in v]


_ATOMS = None


def _atoms():
    global _ATOMS
    if _ATOMS is None:
        _ATOMS = []
        for c in range(1, 7):
            for m in range(1, 9):
                for bi in range(21):
                    beta = round(bi * 0.3, 2)
                    vec = _atom_vec(c, m, beta)
                    norm = math.sqrt(sum(x * x for x in vec))
                    if norm > 1e-9:
                        _ATOMS.append((c, m, beta, [x / norm for x in vec]))
    return _ATOMS


def _lstsq(columns, target):
    """Least squares for a handful of columns via normal equations."""
    n = len(columns)
    a = [[sum(columns[i][r] * columns[j][r] for r in range(len(target)))
          for j in range(n)] for i in range(n)]
    b = [sum(columns[i][r] * target[r] for r in range(len(target))) for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        a[col], a[pivot] = a[pivot], a[col]
        b[col], b[pivot] = b[pivot], b[col]
        if abs(a[col][col]) < 1e-12:
            continue
        for r in range(n):
            if r != col and a[r][col]:
                factor = a[r][col] / a[col][col]
                for cc in range(col, n):
                    a[r][cc] -= factor * a[col][cc]
                b[r] -= factor * b[col]
    return [b[i] / a[i][i] if abs(a[i][i]) > 1e-12 else 0.0 for i in range(n)]


def _atom_cover(amps, max_atoms=4):
    """Greedy cover of a harmonic spectrum by FM atoms (the grouping probe)."""
    atoms = _atoms()
    norm = math.sqrt(sum(x * x for x in amps)) or 1.0
    t = [x / norm for x in amps]
    resid = list(t)
    chosen = []
    for _ in range(max_atoms):
        best_j, best_v = None, -1.0
        for j, (_, _, _, vec) in enumerate(atoms):
            proj = abs(sum(vec[r] * resid[r] for r in range(16)))
            if proj > best_v:
                best_j, best_v = j, proj
        chosen.append(best_j)
        coef = _lstsq([atoms[j][3] for j in chosen], t)
        resid = [t[r] - sum(coef[i] * atoms[j][3][r]
                             for i, j in enumerate(chosen)) for r in range(16)]
    return [(atoms[j][0], atoms[j][1], atoms[j][2]) for j in chosen]


def _wave_harmonics(waveform_hex):
    raw = bytes.fromhex(waveform_hex)
    x = [b if b < 128 else b - 256 for b in raw]
    amps = []
    for k in range(1, 17):
        acc = sum(v * cmath.exp(-2j * math.pi * k * j / 32) for j, v in enumerate(x)) / 16
        amps.append(abs(acc))
    amps[15] *= 0.5  # the Nyquist partial is not doubled
    return amps


def _wave_rms(waveform_hex):
    raw = bytes.fromhex(waveform_hex)
    x = [b if b < 128 else b - 256 for b in raw]
    return math.sqrt(sum(v * v for v in x) / len(x)) if x else 0.0


def _is_sine(amps):
    return bool(amps) and amps[0] > 0 and max(amps[1:]) <= 0.02 * amps[0]


# ---- probe VGM construction ----

def _wait_bytes(n):
    out = bytearray()
    while n > 0:
        c = min(n, 65535)
        out += bytes((0x61, c & 0xFF, c >> 8))
        n -= c
    return out


def _vgm_bytes(clock_off, clock, total, stream):
    hdr = bytearray(0x100)
    hdr[0:4] = b'Vgm '
    struct.pack_into('<I', hdr, 0x08, 0x171)
    struct.pack_into('<I', hdr, clock_off, clock)
    struct.pack_into('<I', hdr, 0x18, total)
    struct.pack_into('<I', hdr, 0x34, 0x100 - 0x34)
    struct.pack_into('<I', hdr, 0x04, 0x100 + len(stream) - 4)
    return bytes(hdr) + bytes(stream)


_OPL3_OFF = dict(A=0, B=3, C=8, D=11)
_OPL3_FNUM, _OPL3_BLOCK = 580, 4
_OPL3_F0 = _OPL3_FNUM * (OPL3_CLOCK / 288) / 2 ** (20 - _OPL3_BLOCK)
_FM_BANKS = ('M1', 'M2', 'C1', 'C2')
_FM_STACKS = (('M1', 'C1'), ('M2', 'C2'))
_FM_CARRIERS = ('C1', 'C2')


def _opl3_patch_probe(ops, path):
    w = []

    def W(bank, reg, val):
        w.append(bytes((0x5E if bank == 0 else 0x5F, reg, val)))
    W(1, 0x05, 0x01)
    W(1, 0x04, 0x01)
    W(0, 0x01, 0x20)
    for name, off in _OPL3_OFF.items():
        mult, tl, ws = ops[name]
        W(0, 0x20 + off, 0x20 | mult)
        W(0, 0x40 + off, tl)
        W(0, 0x60 + off, 0xF0)
        W(0, 0x80 + off, 0x08)
        W(0, 0xE0 + off, ws)
    W(0, 0xC0, 0x30)
    W(0, 0xC3, 0x31)
    W(0, 0xA0, _OPL3_FNUM & 0xFF)
    W(0, 0xB0, 0x20 | (_OPL3_BLOCK << 2) | (_OPL3_FNUM >> 8))
    s = bytearray()
    for x in w:
        s += x
    s += _wait_bytes(15435)
    s += bytes((0x5E, 0xB0, (_OPL3_BLOCK << 2) | (_OPL3_FNUM >> 8)))
    s += _wait_bytes(4410)
    s += bytes((0x66,))
    path.write_bytes(_vgm_bytes(0x5C, OPL3_CLOCK, 19845, s))


def _fm_patch_probe(target, ops, fb, path):
    w = []
    if target == 'opm':
        def W(reg, val):
            w.append(bytes((0x54, reg, val)))
        W(0x20, 0xC0 | (fb << 3) | 4)
        for i, bank in enumerate(_FM_BANKS):
            mul, tl = ops[bank]
            off = i * 8
            W(0x40 + off, mul)
            W(0x60 + off, tl)
            W(0x80 + off, 31)
            W(0xA0 + off, 0)
            W(0xC0 + off, 0)
            W(0xE0 + off, 0x0F)
        kc, kf, actual = opm_pitch(440.0, OPM_CLOCK)
        W(0x28, kc)
        W(0x30, kf)
        keyon = bytes((0x54, 0x08, 0x78))
        keyoff = bytes((0x54, 0x08, 0x00))
        clock_off, clock = 0x30, OPM_CLOCK
    else:
        def W(reg, val):
            w.append(bytes((0x56, reg, val)))
        W(0xB0, (fb << 3) | 4)
        W(0xB4, 0xC0)
        for i, bank in enumerate(_FM_BANKS):
            mul, tl = ops[bank]
            off = i * 4
            W(0x30 + off, mul)
            W(0x40 + off, tl)
            W(0x50 + off, 31)
            W(0x60 + off, 0)
            W(0x70 + off, 0)
            W(0x80 + off, 0x0F)
        block, fnum, actual = _opna_pitch(440.0, OPNA_FIT_CLOCK)
        W(0xA4, (block << 3) | (fnum >> 8))
        W(0xA0, fnum & 0xFF)
        keyon = bytes((0x56, 0x28, 0xF0))
        keyoff = bytes((0x56, 0x28, 0x00))
        clock_off, clock = 0x48, OPNA_FIT_CLOCK
    s = bytearray()
    for x in w:
        s += x
    s += keyon
    s += _wait_bytes(19845)
    s += keyoff
    s += _wait_bytes(4410)
    s += bytes((0x66,))
    path.write_bytes(_vgm_bytes(clock_off, clock, 24255, s))
    return actual


# ---- spectral patch fits (per waveform, per target) ----

def _carrier_balance(av, target):
    tnorm = math.sqrt(sum(x * x for x in target)) or 1.0
    cols = []
    for a in av:
        anorm = math.sqrt(sum(x * x for x in a)) or 1.0
        cols.append([x / anorm for x in a])
    coef = _lstsq(cols, [x / tnorm for x in target])
    return int(round(20 * math.log10(max(coef[0], 1e-4) / max(coef[1], 1e-4)) / 0.75))


def _fit_patch_opl3(tmp, amps, atoms):
    probe_vgm = tmp / 'patch_probe.vgm'
    probe_wav = tmp / 'patch_probe.wav'

    def render_amps(ops):
        _opl3_patch_probe(ops, probe_vgm)
        _render('opl3', probe_vgm, probe_wav)
        rate, samples = _read_wav_mono(probe_wav)
        return _harmonic_amps(rate, samples, _OPL3_F0)

    if _is_sine(amps):
        ops = dict(A=(1, 63, 0), B=(1, 0, 0), C=(1, 63, 0), D=(1, 63, 0))
        _, rms = render_amps(ops)
        return dict(ops=ops, dist=0.0, rms=rms)
    (c1, m1, _), (c2, m2, _) = atoms[0], atoms[1]
    av = [_atom_vec(*a) for a in atoms[:2]]
    dtl = _carrier_balance(av, amps)
    car_tl = [0, max(0, dtl)] if dtl >= 0 else [max(0, -dtl), 0]
    ops = dict(A=(m1, 20, 0), B=(c1, car_tl[0], 0), C=(m2, 20, 0), D=(c2, car_tl[1], 0))
    for si, (mod, _car) in enumerate((('A', 'B'), ('C', 'D'))):
        best = None
        for tl in list(range(0, 48, 2)):
            trial = dict(ops)
            trial[mod] = (trial[mod][0], tl, 0)
            for other_mod, other_car in (('A', 'B'), ('C', 'D')):
                if other_mod != mod:
                    trial[other_car] = (trial[other_car][0], 63, 0)
            got, _ = render_amps(trial)
            d = _dist(got, av[si])
            if best is None or d < best[1]:
                best = (tl, d)
        for cand in (best[0] - 1, best[0] + 1):
            if 0 <= cand <= 47:
                trial = dict(ops)
                trial[mod] = (trial[mod][0], cand, 0)
                for other_mod, other_car in (('A', 'B'), ('C', 'D')):
                    if other_mod != mod:
                        trial[other_car] = (trial[other_car][0], 63, 0)
                got, _ = render_amps(trial)
                d = _dist(got, av[si])
                if d < best[1]:
                    best = (cand, d)
        ops[mod] = (ops[mod][0], best[0], 0)
    cur, _ = render_amps(ops)
    curd = _dist(cur, amps)
    for _ in range(2):
        for mod in ('A', 'C'):
            for tl in range(max(0, ops[mod][1] - 4), min(47, ops[mod][1] + 4) + 1):
                if tl == ops[mod][1]:
                    continue
                trial = dict(ops)
                trial[mod] = (trial[mod][0], tl, trial[mod][2])
                got, _ = render_amps(trial)
                d = _dist(got, amps)
                if d < curd:
                    ops, curd = trial, d
            for ws in (1, 2, 3):
                trial = dict(ops)
                trial[mod] = (trial[mod][0], trial[mod][1], ws)
                got, _ = render_amps(trial)
                d = _dist(got, amps)
                if d < curd:
                    ops, curd = trial, d
        for car in ('B', 'D'):
            for ws in (1, 2, 3):
                trial = dict(ops)
                trial[car] = (trial[car][0], trial[car][1], ws)
                got, _ = render_amps(trial)
                d = _dist(got, amps)
                if d < curd:
                    ops, curd = trial, d
    _, rms = render_amps(ops)
    return dict(ops=ops, dist=curd, rms=rms)


def _fit_patch_fm(target, tmp, amps, atoms):
    probe_vgm = tmp / f'patch_probe_{target}.vgm'
    probe_wav = tmp / f'patch_probe_{target}.wav'

    def render_amps(ops, fb=0):
        f0 = _fm_patch_probe(target, ops, fb, probe_vgm)
        _render(target, probe_vgm, probe_wav)
        rate, samples = _read_wav_mono(probe_wav)
        return _harmonic_amps(rate, samples, f0)

    if _is_sine(amps):
        ops = dict(M1=(1, 127), M2=(1, 127), C1=(1, 0), C2=(1, 127))
        _, rms = render_amps(ops)
        return dict(ops=ops, fb=0, dist=0.0, rms=rms)
    (c1, m1, _), (c2, m2, _) = atoms[0], atoms[1]
    av = [_atom_vec(*a) for a in atoms[:2]]
    dtl = _carrier_balance(av, amps)
    car_tl = [0, max(0, min(127, dtl))] if dtl >= 0 else [max(0, min(127, -dtl)), 0]
    ops = dict(M1=(m1, 40), M2=(m2, 40), C1=(c1, car_tl[0]), C2=(c2, car_tl[1]))
    for si, (mod, _car) in enumerate(_FM_STACKS):
        other_car = _FM_STACKS[1 - si][1]
        best = None
        for tl in range(0, 97, 3):
            trial = dict(ops)
            trial[mod] = (trial[mod][0], tl)
            trial[other_car] = (trial[other_car][0], 127)
            got, _ = render_amps(trial)
            d = _dist(got, av[si])
            if best is None or d < best[1]:
                best = (tl, d)
        for cand in range(max(0, best[0] - 2), min(96, best[0] + 2) + 1):
            trial = dict(ops)
            trial[mod] = (trial[mod][0], cand)
            trial[other_car] = (trial[other_car][0], 127)
            got, _ = render_amps(trial)
            d = _dist(got, av[si])
            if d < best[1]:
                best = (cand, d)
        ops[mod] = (ops[mod][0], best[0])
    cur, _ = render_amps(ops)
    curd = _dist(cur, amps)

    def descend(ops, curd, fb, rounds):
        for _ in range(rounds):
            for bank in _FM_BANKS:
                for tl in range(max(0, ops[bank][1] - 5), min(127, ops[bank][1] + 5) + 1):
                    if tl == ops[bank][1]:
                        continue
                    trial = dict(ops)
                    trial[bank] = (trial[bank][0], tl)
                    got, _ = render_amps(trial, fb)
                    d = _dist(got, amps)
                    if d < curd:
                        ops, curd = trial, d
        return ops, curd

    fb = 0
    ops, curd = descend(ops, curd, fb, 2)
    for cand_fb in range(1, 8):
        got, _ = render_amps(ops, cand_fb)
        d = _dist(got, amps)
        if d < curd:
            fb, curd = cand_fb, d
    if fb:
        ops, curd = descend(ops, curd, fb, 1)
    _, rms = render_amps(ops, fb)
    return dict(ops=ops, fb=fb, dist=curd, rms=rms)


# ---- envelope fits (per waveform class, per target) ----

def _att_steps(peak):
    return int(round((-20 * math.log10(peak / 15)) / 0.75))


def _target_db(traj):
    peak = max(traj)
    return [20 * math.log10(max(v, 0.3) / peak) for v in traj]


def _opl3_eg_probe(patch, trim, eg, hz, dur_ticks, peak, path):
    att = _att_steps(peak)
    block, fnum = _opl3_pitch(hz, OPL3_CLOCK)
    w = []

    def W(bank, reg, val):
        w.append(bytes((0x5E if bank == 0 else 0x5F, reg, val)))
    W(1, 0x05, 0x01)
    W(1, 0x04, 0x01)
    W(0, 0x01, 0x20)
    for name, off in _OPL3_OFF.items():
        mult, tl, ws = patch['ops'][name]
        if name in ('B', 'D'):
            tl = max(0, min(63, tl + trim + att))
        W(0, 0x20 + off, (eg['s'] << 5) | mult)
        W(0, 0x40 + off, tl)
        W(0, 0x60 + off, (eg['ar'] << 4) | eg['dr'])
        W(0, 0x80 + off, (eg['sl'] << 4) | eg['rr'])
        W(0, 0xE0 + off, ws)
    W(0, 0xC0, 0x30)
    W(0, 0xC3, 0x31)
    W(0, 0xA0, fnum & 0xFF)
    W(0, 0xB0, 0x20 | (block << 2) | (fnum >> 8))
    s = bytearray()
    for x in w:
        s += x
    s += _wait_bytes(dur_ticks * TICK)
    for off in _OPL3_OFF.values():
        s += bytes((0x5E, 0x80 + off, (eg['sl'] << 4) | RR_OFF))
    s += bytes((0x5E, 0xB0, (block << 2) | (fnum >> 8)))
    s += _wait_bytes(6 * TICK)
    s += bytes((0x66,))
    total = dur_ticks * TICK + 6 * TICK
    path.write_bytes(_vgm_bytes(0x5C, OPL3_CLOCK, total, s))


def _fm_eg_probe(target, patch, trim, eg, hz, dur_ticks, peak, path):
    att = _att_steps(peak)
    w = []
    if target == 'opm':
        def W(reg, val):
            w.append(bytes((0x54, reg, val)))
        W(0x20, 0xC0 | (patch.get('fb', 0) << 3) | 4)
        for i, bank in enumerate(_FM_BANKS):
            mul, tl = patch['ops'][bank]
            if bank in _FM_CARRIERS:
                tl = max(0, min(127, tl + trim + att))
            off = i * 8
            W(0x40 + off, mul)
            W(0x60 + off, tl)
            W(0x80 + off, 31)
            W(0xA0 + off, eg['d1r'])
            W(0xC0 + off, eg['d2r'])
            W(0xE0 + off, (eg['d1l'] << 4) | eg['rr'])
        kc, kf, _ = opm_pitch(hz, OPM_CLOCK)
        W(0x28, kc)
        W(0x30, kf)
        keyon = bytes((0x54, 0x08, 0x78))
        keyoff = bytes((0x54, 0x08, 0x00))
        clock_off, clock = 0x30, OPM_CLOCK
    else:
        def W(reg, val):
            w.append(bytes((0x56, reg, val)))
        W(0xB0, (patch.get('fb', 0) << 3) | 4)
        W(0xB4, 0xC0)
        for i, bank in enumerate(_FM_BANKS):
            mul, tl = patch['ops'][bank]
            if bank in _FM_CARRIERS:
                tl = max(0, min(127, tl + trim + att))
            off = i * 4
            W(0x30 + off, mul)
            W(0x40 + off, tl)
            W(0x50 + off, 31)
            W(0x60 + off, eg['d1r'])
            W(0x70 + off, eg['d2r'])
            W(0x80 + off, (eg['d1l'] << 4) | eg['rr'])
        block, fnum, _ = _opna_pitch(hz, OPNA_FIT_CLOCK)
        W(0xA4, (block << 3) | (fnum >> 8))
        W(0xA0, fnum & 0xFF)
        keyon = bytes((0x56, 0x28, 0xF0))
        keyoff = bytes((0x56, 0x28, 0x00))
        clock_off, clock = 0x48, OPNA_FIT_CLOCK
    s = bytearray()
    for x in w:
        s += x
    s += keyon
    s += _wait_bytes(dur_ticks * TICK)
    s += keyoff
    s += _wait_bytes(6 * TICK)
    s += bytes((0x66,))
    total = dur_ticks * TICK + 6 * TICK
    path.write_bytes(_vgm_bytes(clock_off, clock, total, s))


def _fit_eg_opl3(tmp, patch, trim, rep):
    probe_vgm = tmp / 'eg_probe.vgm'
    probe_wav = tmp / 'eg_probe.wav'
    dur = int(round(rep['dur_ticks']))
    tgt = _target_db(rep['traj'][:dur])

    def score(eg):
        _opl3_eg_probe(patch, trim, eg, rep['hz'], dur, rep['peak'], probe_vgm)
        _render('opl3', probe_vgm, probe_wav)
        rate, samples = _read_wav_mono(probe_wav)
        got = _tick_rms_db(rate, samples, dur + 6)
        return (sum(abs(got[k] - tgt[k]) for k in range(dur)) / dur), got

    best = (1e9, None)
    for s_ in (0, 1):
        for dr in range(4, 16, 2):
            for sl in range(0, 16, 2):
                for rr in range(0, 12, 2):
                    eg = dict(ar=15, dr=dr, sl=sl, rr=rr, s=s_)
                    sc, _ = score(eg)
                    if sc < best[0]:
                        best = (sc, eg)
    eg = dict(best[1])
    cur = best[0]
    improved = True
    while improved:
        improved = False
        for param in ('dr', 'sl', 'rr'):
            for delta in (1, -1):
                cand = dict(eg)
                cand[param] = max(0, min(15, eg[param] + delta))
                if cand[param] == eg[param]:
                    continue
                sc, _ = score(cand)
                if sc < cur - 1e-9:
                    eg, cur = cand, sc
                    improved = True
        cand = dict(eg)
        cand['s'] = 1 - eg['s']
        sc, _ = score(cand)
        if sc < cur - 1e-9:
            eg, cur = cand, sc
            improved = True
    return eg, cur


def _fit_eg_fm(target, tmp, patch, trim, rep):
    probe_vgm = tmp / f'eg_probe_{target}.vgm'
    probe_wav = tmp / f'eg_probe_{target}.wav'
    dur = int(round(rep['dur_ticks']))
    tgt = _target_db(rep['traj'][:dur])

    def score(eg):
        _fm_eg_probe(target, patch, trim, eg, rep['hz'], dur, rep['peak'], probe_vgm)
        _render(target, probe_vgm, probe_wav)
        rate, samples = _read_wav_mono(probe_wav)
        got = _tick_rms_db(rate, samples, dur + 6)
        return (sum(abs(got[k] - tgt[k]) for k in range(dur)) / dur), got

    if target == 'opm':
        grid = ((8, 16, 24, 30), (0, 3, 6, 9), (0, 4, 8, 13), (8, 12))
    else:
        grid = ((4, 8, 12, 16, 20, 24, 28), (0, 2, 4, 6, 8, 10, 12),
                (0, 2, 4, 6, 8, 12), (8, 12, 15))
    best = (1e9, None)
    for d1r in grid[0]:
        for d1l in grid[1]:
            for d2r in grid[2]:
                for rr in grid[3]:
                    eg = dict(d1r=d1r, d1l=d1l, d2r=d2r, rr=rr)
                    sc, _ = score(eg)
                    if sc < best[0]:
                        best = (sc, eg)
    eg = dict(best[1])
    cur = best[0]
    improved = True
    while improved:
        improved = False
        for param, hi in (('d1r', 31), ('d1l', 15), ('d2r', 31), ('rr', 15)):
            for delta in (1, -1, 3, -3):
                cand = dict(eg)
                cand[param] = max(0, min(hi, eg[param] + delta))
                if cand[param] == eg[param]:
                    continue
                sc, _ = score(cand)
                if sc < cur - 1e-9:
                    eg, cur = cand, sc
                    improved = True
    return eg, cur


_C_EG = {
    'opl3': dict(ar=15, dr=0, sl=0, rr=15, s=1),
    'opm': dict(d1r=0, d1l=0, d2r=0, rr=15),
    'opna': dict(d1r=0, d1l=0, d2r=0, rr=15),
}


# ---- note segmentation (the experiment's rules, on musical-layer units) ----

def _scc_wave_hex(voice):
    return dict(voice.parameters).get('waveform_hex') if voice else None


def _segment_notes(performance, chip='scc', wave_of=None, volume_of=None,
                   prefix='scc_v2', unit_filter=None):
    """Split one source chip's waveform units into fitted notes.

    The note shape is shared by the SCC and HuC6280 routes: the
    source supplies its waveform identity (wave_of), the scalar
    volume ladder its trajectory is read on (volume_of) and which
    units take part (unit_filter).  Trajectories are read on the
    0..15 ladder either way.
    """
    if wave_of is None:
        wave_of = _scc_wave_hex
    if volume_of is None:
        volume_of = lambda v: v
    if unit_filter is None:
        unit_filter = lambda u: u.section != 'noise' and u.role != 'unpitched'
    devices = {d.device_id: d for d in performance.devices}
    voices = {v.voice_id: v for v in performance.voices}
    units = [u for u in performance.units
             if devices[u.device_id].chip == chip and u.pitch_curve
             and unit_filter(u)]
    units.sort(key=lambda u: (u.start_sample, u.device_id, u.channel))
    losses = Counter()
    notes = []

    def vol_at(curve, t):
        v = curve[0][1]
        for tt, vv in curve:
            if tt > t:
                break
            v = vv
        return v

    for u in units:
        bounds = {u.start_sample, u.end_sample}
        for t, _hz in u.pitch_curve:
            if u.start_sample < t < u.end_sample:
                bounds.add(t)
        vc = [(t, volume_of(v)) for t, v in u.volume_curve]
        for i in range(1, len(vc)):
            t, v = vc[i]
            if v - vc[i - 1][1] >= 3 and u.start_sample < t < u.end_sample:
                bounds.add(t)
        bounds = sorted(bounds)
        for a, b in zip(bounds, bounds[1:]):
            dur_ticks = (b - a) / TICK
            if dur_ticks < 1.5:
                continue
            n_ticks = int(round(dur_ticks))
            traj = [vol_at(vc, a + k * TICK) for k in range(n_ticks + 1)]
            peak = max(traj)
            if peak is None or peak <= 1:
                continue
            voice = voices.get(curve_value(u.voice_curve, a))
            whex = wave_of(voice)
            if not whex:
                losses[f'{prefix}_waveform_missing'] += 1
                continue
            if len({v for at, v in u.voice_curve if a <= at < b}) > 1:
                losses[f'{prefix}_waveform_change_within_note'] += 1
            etype = 'C' if max(traj) - min(traj) <= 1 and dur_ticks >= 10 else 'W'
            notes.append(dict(lane=(u.device_id, u.channel), unit=u, a=a, b=b,
                              hz=curve_value(u.pitch_curve, a), wave=whex,
                              peak=peak, traj=traj, dur_ticks=dur_ticks,
                              etype=etype))
    return notes, losses


def _representative(cands):
    """The waveform's most exemplary decaying note for the envelope fit.

    A decay-through program (a constant -1 step per tick) is best
    measured on a high, clean note: pitch first.  A two-stage
    program needs a note long enough to exhibit both decays and
    the sustain: duration first, capped so an extreme outlier (a
    minutes-long sustain) cannot dominate the fit or its render
    cost.
    """
    if not cands:
        return None
    pool = [n for n in cands if n['dur_ticks'] >= 5 and n['peak'] >= 6] or list(cands)

    def run_len(n):
        tr = n['traj']
        i0 = tr.index(max(tr))
        run = 0
        while i0 + run + 1 < len(tr) and tr[i0 + run + 1] - tr[i0 + run] == -1:
            run += 1
        return run

    def starts_at_peak(n):
        return n['traj'][0] == max(n['traj'])

    def monotone(n):
        tr = n['traj']
        post = tr[tr.index(max(tr)):]
        return all(post[i + 1] <= post[i] for i in range(len(post) - 1))

    pure = [n for n in pool if run_len(n) >= 6]
    if pure:
        return max(pure, key=lambda n: (starts_at_peak(n), monotone(n),
                                        n['hz'], min(n['dur_ticks'], 40)))
    return max(pool, key=lambda n: (starts_at_peak(n), monotone(n),
                                    min(n['dur_ticks'], 40), n['hz']))


_fit_cache = {}


def _song_fits(performance, target, notes, cache_tag='scc'):
    """Fit patches and envelopes for one song and target (cached per song)."""
    key = (target, performance.source_sha256, cache_tag)
    if key in _fit_cache:
        return _fit_cache[key]
    waves = {}
    for n in notes:
        waves.setdefault(n['wave'], []).append(n)
    result = dict(waves={}, egs={}, c_eg=_C_EG[target])
    with tempfile.TemporaryDirectory(prefix='scc_v2_') as td:
        tmp = Path(td)
        patches = {}
        for whex in waves:
            amps = _wave_harmonics(whex)
            atoms = [] if _is_sine(amps) else _atom_cover(amps)[:2]
            while 0 < len(atoms) < 2:
                atoms.append(atoms[0])
            if target == 'opl3':
                patch = _fit_patch_opl3(tmp, amps, atoms)
            else:
                patch = _fit_patch_fm(target, tmp, amps, atoms)
            patches[whex] = (patch, atoms, amps)
        durations = {w: sum(n['dur_ticks'] for n in ns) for w, ns in waves.items()}
        base_wave = max(durations, key=durations.get)
        base_rms = patches[base_wave][0]['rms']
        base_db = (20 * math.log10(_wave_rms(base_wave) / base_rms)
                   if base_rms > 0 else None)
        for whex, (patch, atoms, amps) in patches.items():
            trim = 0
            if base_db is not None and patch['rms'] > 0:
                trim = int(round((20 * math.log10(_wave_rms(whex) / patch['rms'])
                                  - base_db) / 0.75))
            result['waves'][whex] = dict(patch=patch, atoms=atoms, trim=trim)
        for whex, ns in waves.items():
            rep = _representative([n for n in ns if n['etype'] != 'C'])
            if rep is None:
                result['egs'][whex] = None
                continue
            patch = patches[whex][0]
            trim = result['waves'][whex]['trim']
            if target == 'opl3':
                eg, score = _fit_eg_opl3(tmp, patch, trim, rep)
            else:
                eg, score = _fit_eg_fm(target, tmp, patch, trim, rep)
            result['egs'][whex] = dict(
                eg=eg, score=round(score, 3),
                representative=dict(hz=round(rep['hz'], 1),
                                    dur_ticks=rep['dur_ticks'],
                                    peak=rep['peak']))
            # The fitted envelope's realized per-tick level curve at the
            # representative note.  Projections bend this curve onto each
            # note's own volume trajectory with carrier level writes.
            ticks = int(round(rep['dur_ticks']))
            if target == 'opl3':
                _opl3_eg_probe(patch, trim, eg, rep['hz'], ticks,
                               rep['peak'], tmp / 'eg_curve.vgm')
            else:
                _fm_eg_probe(target, patch, trim, eg, rep['hz'], ticks,
                             rep['peak'], tmp / 'eg_curve.vgm')
            _render(target, tmp / 'eg_curve.vgm', tmp / 'eg_curve.wav')
            rate, samples = _read_wav_mono(tmp / 'eg_curve.wav')
            result['waves'][whex]['eg_curve'] = _tick_rms_db(
                rate, samples, ticks + 6)[:ticks]
    _fit_cache[key] = result
    return result


def _fits_plan(fits, prefix='scc_v2'):
    waves = {}
    for whex, w in fits['waves'].items():
        patch = w['patch']
        entry = dict(atoms=[list(a) for a in w['atoms']],
                     dist=round(patch['dist'], 1), trim=w['trim'],
                     ops={k: list(v) for k, v in patch['ops'].items()})
        if 'fb' in patch:
            entry['fb'] = patch['fb']
        waves[whex[:16]] = entry
    egs = {}
    for whex, e in fits['egs'].items():
        egs[whex[:16]] = e
    return {f'{prefix}_waves': waves, f'{prefix}_envelopes': egs}


def _note_eg(fits, note):
    if note['etype'] == 'C':
        return fits['c_eg']
    entry = fits['egs'].get(note['wave'])
    return entry['eg'] if entry else fits['c_eg']


def _traj_steps(fits, note, ticks):
    """Carrier level corrections (0.75 dB steps) bending the fitted
    envelope's realized curve onto this note's own volume trajectory.

    Returns [(tick, steps)] change points, empty when the note already
    follows the fitted envelope.  The reference is the fitted envelope
    rendered at the waveform's representative note (the wave's
    'eg_curve'); constant-envelope notes use a flat reference.
    """
    if ticks < 1 or not note['traj']:
        return []
    curve = None
    if note['etype'] != 'C':
        curve = (fits['waves'].get(note['wave']) or {}).get('eg_curve')
    tgt = _target_db(note['traj'])
    out = []
    prev = 0
    for k in range(ticks):
        ref = curve[min(k, len(curve) - 1)] if curve else 0.0
        want = tgt[min(k, len(tgt) - 1)]
        steps = max(-16, min(40, int(round((ref - want) / 0.75))))
        if steps != prev:
            out.append((k, steps))
            prev = steps
    return out


def _record(unit, sample, command, reason, order=0):
    return dict(sample=sample, order=order, command=command,
                unit_id=unit.unit_id if unit else '',
                device_id=unit.device_id if unit else '',
                source_indices=unit.source_indices if unit else (),
                reason=reason)


# ---- projections (variants row format) ----

_PAIR_PRIMARIES = (0, 1, 2, 9, 10, 11)


def project_scc_opl3_v2(performance, reserved, *, force=False):
    """SCC lanes as SCCv2 OPL3 4-op voices.

    Mirrors musical_opl3_scc.project_scc_opl3_base's contract:
    (rows, losses, placements, used_channels, plan).  There are no
    2-op extras: the SCCv2 voice is the whole projection.
    """
    notes, losses = _segment_notes(performance)
    return _project_opl3_v2(performance, reserved, notes, losses,
                            label='SCCv2', prefix='scc_v2', force=force)


def _project_opl3_v2(performance, reserved, notes, losses, *, label,
                     prefix, force=False):
    lanes = sorted({n['lane'] for n in notes})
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
            losses[f'{prefix}_lanes_omitted_capacity'] += 1
    rows = []
    if not placements:
        return rows, losses, placements, used, {}
    fits = _song_fits(performance, 'opl3', notes, prefix)
    mask = 0
    for primary in placements.values():
        bank, local = divmod(primary, 9)
        mask |= 1 << (bank * 3 + local)
    rows.append(dict(sample=0, order=-2, command=bytes((0x5F, 0x04, mask)),
                     unit_id='', device_id='', source_indices=(),
                     reason=f'OPL3 four-op pair enable ({label})'))
    rows.append(dict(sample=0, order=-2, command=bytes((0x5E, 0x01, 0x20)),
                     unit_id='', device_id='', source_indices=(),
                     reason=f'OPL3 waveform select enable ({label})'))
    by_lane = {}
    for n in notes:
        by_lane.setdefault(n['lane'], []).append(n)
    for lane, ns in sorted(by_lane.items()):
        if lane not in placements:
            continue
        primary = placements[lane]
        owners = [(primary, 0), (primary, 1), (primary + 3, 0), (primary + 3, 1)]
        ns.sort(key=lambda n: n['a'])
        for i, n in enumerate(ns):
            end = n['b']
            if i + 1 < len(ns):
                end = min(end, ns[i + 1]['a'])
            if end <= n['a']:
                continue
            hz = n['hz']
            if not hz or not math.isfinite(hz) or hz <= 0:
                losses[f'{prefix}_unknown_pitch_muted'] += 1
                continue
            wave = fits['waves'][n['wave']]
            patch = wave['patch']
            eg = _note_eg(fits, n)
            att = _att_steps(n['peak'])
            block, fnum = _opl3_pitch(hz, OPL3_CLOCK)
            unit = n['unit']

            def emit(at, ch, reg, val, reason, order=0):
                rows.append(_record(unit, at, _opl3_command(ch, reg, val),
                                    reason, order))
            carrier_tl = []
            for slot, name in enumerate(('A', 'B', 'C', 'D')):
                ch, oslot = owners[slot]
                off = _OPL3_OFFSETS[ch % 9] + 3 * oslot
                mult, tl, ws = patch['ops'][name]
                if name in ('B', 'D'):
                    tl = max(0, min(63, tl + wave['trim'] + att))
                    carrier_tl.append((ch, 0x40 + off, tl))
                emit(n['a'], ch, 0x20 + off, (eg['s'] << 5) | mult,
                     f'{label} operator flags', -0.5)
                emit(n['a'], ch, 0x40 + off, tl,
                     f'{label} operator level', -0.5)
                emit(n['a'], ch, 0x60 + off, (eg['ar'] << 4) | eg['dr'],
                     f'{label} operator attack/decay', -0.5)
                emit(n['a'], ch, 0x80 + off, (eg['sl'] << 4) | eg['rr'],
                     f'{label} operator sustain/release', -0.5)
                emit(n['a'], ch, 0xE0 + off, ws,
                     f'{label} operator waveform', -0.5)
            emit(n['a'], primary, 0xC0 + primary % 9, 0x30,
                 f'{label} connection (primary)', -0.5)
            emit(n['a'], primary + 3, 0xC0 + (primary + 3) % 9, 0x31,
                 f'{label} connection (secondary)', -0.5)
            emit(n['a'], primary, 0xA0 + primary % 9, fnum & 255,
                 f'{label} pitch low')
            emit(n['a'], primary, 0xB0 + primary % 9,
                 0x20 | (block << 2) | (fnum >> 8), f'{label} pitch and gate')
            ticks = int(round((end - n['a']) / TICK))
            for k, steps in _traj_steps(fits, n, ticks):
                for ch, reg, base in carrier_tl:
                    emit(n['a'] + k * TICK, ch, reg,
                         max(0, min(63, base + steps)),
                         f'{label} envelope tracking', -0.4)
            for slot in range(4):
                ch, oslot = owners[slot]
                off = _OPL3_OFFSETS[ch % 9] + 3 * oslot
                emit(end, ch, 0x80 + off, (eg['sl'] << 4) | RR_OFF,
                     f'{label} release rate', -1)
            emit(end, primary, 0xB0 + primary % 9, (block << 2) | (fnum >> 8),
                 f'{label} gate end', -1)
    plan = _fits_plan(fits, prefix)
    plan[f'{prefix}_allocation'] = {str(k): v for k, v in placements.items()}
    return rows, losses, placements, used, plan


def project_scc_fm_v2(performance, target_chip, clock, reserved, *,
                              force=False):
    """SCC lanes as SCCv2 OPM / OPNA 4-op voices (algorithm 4).

    Returns (rows, losses, allocation, plan) with allocation in
    musical_wave_target.project_waves' shape.
    """
    notes, losses = _segment_notes(performance)
    return _project_fm_v2(performance, target_chip, clock, reserved,
                          notes, losses, label='SCCv2', prefix='scc_v2',
                          force=force)


def _project_fm_v2(performance, target_chip, clock, reserved, notes,
                   losses, *, label, prefix, force=False):
    lanes = sorted({n['lane'] for n in notes})
    capacity = 8 if target_chip == 'opm' else 6
    free = [i for i in range(capacity) if i not in set(reserved)]
    allocation = {}
    for lane in lanes:
        if free:
            allocation[lane] = free.pop(0)
        else:
            losses[f'{prefix}_lanes_omitted_capacity'] += 1
    rows = []
    if not allocation:
        return rows, losses, allocation, {}
    fits = _song_fits(performance, target_chip, notes, prefix)
    by_lane = {}
    for n in notes:
        by_lane.setdefault(n['lane'], []).append(n)
    for lane, ns in sorted(by_lane.items()):
        if lane not in allocation:
            continue
        t = allocation[lane]
        ns.sort(key=lambda n: n['a'])
        for i, n in enumerate(ns):
            end = n['b']
            if i + 1 < len(ns):
                end = min(end, ns[i + 1]['a'])
            if end <= n['a']:
                continue
            hz = n['hz']
            if not hz or not math.isfinite(hz) or hz <= 0:
                losses[f'{prefix}_unknown_pitch_muted'] += 1
                continue
            wave = fits['waves'][n['wave']]
            patch = wave['patch']
            fb = patch.get('fb', 0)
            eg = _note_eg(fits, n)
            att = _att_steps(n['peak'])
            unit = n['unit']
            if target_chip == 'opm':
                def emit(at, reg, val, reason, order=0):
                    rows.append(_wave_record(unit, at, bytes((0x54, reg, val & 255)),
                                             reason, order))
                emit(n['a'], 0x20 + t, 0xC0 | (fb << 3) | 4,
                     f'{label} connection', -0.5)
                carrier_tl = []
                for bi, bank in enumerate(_FM_BANKS):
                    mul, tl = patch['ops'][bank]
                    if bank in _FM_CARRIERS:
                        tl = max(0, min(127, tl + wave['trim'] + att))
                    off = bi * 8 + t
                    if bank in _FM_CARRIERS:
                        carrier_tl.append((0x60 + off, tl))
                    emit(n['a'], 0x40 + off, mul, f'{label} operator multiple', -0.5)
                    emit(n['a'], 0x60 + off, tl, f'{label} operator level', -0.5)
                    emit(n['a'], 0x80 + off, 31, f'{label} operator attack', -0.5)
                    emit(n['a'], 0xA0 + off, eg['d1r'], f'{label} operator first decay', -0.5)
                    emit(n['a'], 0xC0 + off, eg['d2r'], f'{label} operator second decay', -0.5)
                    emit(n['a'], 0xE0 + off, (eg['d1l'] << 4) | eg['rr'],
                         f'{label} operator decay level/release', -0.5)
                kc, kf, _ = opm_pitch(hz, clock, clamp=True)
                emit(n['a'], 0x28 + t, kc, f'{label} pitch')
                emit(n['a'], 0x30 + t, kf, f'{label} pitch fraction')
                emit(n['a'], 0x08, 0x78 | t, f'{label} gate start')
                ticks = int(round((end - n['a']) / TICK))
                for k, steps in _traj_steps(fits, n, ticks):
                    for reg, base in carrier_tl:
                        emit(n['a'] + k * TICK, reg,
                             max(0, min(127, base + steps)),
                             f'{label} envelope tracking', -0.4)
                emit(end, 0x08, t, f'{label} gate end', -1)
            else:
                port, local = divmod(t, 3)
                opcode = 0x56 + port

                def emit(at, reg, val, reason, order=0):
                    rows.append(_wave_record(unit, at, bytes((opcode, reg, val & 255)),
                                             reason, order))
                emit(n['a'], 0xB0 + local, (fb << 3) | 4,
                     f'{label} connection', -0.5)
                emit(n['a'], 0xB4 + local, 0xC0, f'{label} stereo', -0.5)
                carrier_tl = []
                for bi, bank in enumerate(_FM_BANKS):
                    mul, tl = patch['ops'][bank]
                    if bank in _FM_CARRIERS:
                        tl = max(0, min(127, tl + wave['trim'] + att))
                    off = bi * 4 + local
                    if bank in _FM_CARRIERS:
                        carrier_tl.append((0x40 + off, tl))
                    emit(n['a'], 0x30 + off, mul, f'{label} operator multiple', -0.5)
                    emit(n['a'], 0x40 + off, tl, f'{label} operator level', -0.5)
                    emit(n['a'], 0x50 + off, 31, f'{label} operator attack', -0.5)
                    emit(n['a'], 0x60 + off, eg['d1r'], f'{label} operator first decay', -0.5)
                    emit(n['a'], 0x70 + off, eg['d2r'], f'{label} operator second decay', -0.5)
                    emit(n['a'], 0x80 + off, (eg['d1l'] << 4) | eg['rr'],
                         f'{label} operator decay level/release', -0.5)
                block, fnum, *_ = _opna_pitch(hz, clock)
                emit(n['a'], 0xA4 + local, (block << 3) | (fnum >> 8),
                     f'{label} pitch high atomic')
                emit(n['a'], 0xA0 + local, fnum & 255,
                     f'{label} pitch low commit')
                chbits = (t % 3) | ((t // 3) << 2)
                emit(n['a'], 0x28, 0xF0 | chbits, f'{label} gate start')
                ticks = int(round((end - n['a']) / TICK))
                for k, steps in _traj_steps(fits, n, ticks):
                    for reg, base in carrier_tl:
                        emit(n['a'] + k * TICK, reg,
                             max(0, min(127, base + steps)),
                             f'{label} envelope tracking', -0.4)
                emit(end, 0x28, chbits, f'{label} gate end', -1)
    plan = _fits_plan(fits, prefix)
    plan[f'{prefix}_allocation'] = {str(k): v for k, v in allocation.items()}
    return rows, losses, allocation, plan
