"""Project HuC6280 waveform voices to FM by fitting parameters (HuC6280v2).

The HuC6280 counterpart of the SCCv2 route (scc_v2.py): per
waveform, an FM voice is built whose harmonic spectrum covers the
waveform's and whose envelope follows the note's observed volume
trajectory, fitted against renders of the target core.  The
fitting machinery (waveform analysis, Bessel-atom cover, patch
and envelope fits, emission) is shared with scc_v2.py; this
module supplies the HuC6280 source adaptation:

- Waveforms arrive as 32 unsigned 5-bit cells (waveform_u5).
  They are mapped to the signed-byte form the shared analysis
  uses with the established (x - 15.5) * 8 scaling of
  musical_wave_target._spectrum, so waveform identity and
  spectrum match what the additive route sees.  A waveform whose
  cells were never all observed (waveform_known) is not fitted:
  its notes are omitted with huc6280_v2_waveform_missing, since
  the retained values are then only the decode's reset
  assumption, not source evidence.
- There is no single driver grammar to read the envelope from
  (PC Engine drivers differ per game), so the envelope target
  is the observed trajectory itself: each unit's (register
  level, left/right attenuation) values fold to mono amplitude
  exactly as musical_wave_target._amplitude does, and the
  trajectory is read on the same 0..15 ladder the SCC route
  uses.  Stereo balance differences fold away with
  huc6280_v2_stereo_balance_folded_to_mono, as in the additive
  route.
- Only wave / melody units take part.  Noise units keep their
  AY route and DDA units keep the PCM route.  Wave units whose
  pitch the decode leaves unknown (LFO-coupled channels) are
  muted by the shared emission with
  huc6280_v2_unknown_pitch_muted.

Renderer resolution is shared with SCCv2 (the MSX_SCCV2_*
variables; tools/scc_v2/setup_renderers.sh installs the three
renderers).  The conversion path stays standard-library only.
"""
from types import SimpleNamespace

from musical_wave_target import _amplitude
from scc_v2 import _project_fm_v2, _project_opl3_v2, _segment_notes

_DEVICE = SimpleNamespace(chip='huc6280')


def _wave_hex(voice):
    if voice is None:
        return None
    p = dict(voice.parameters)
    wave = p.get('waveform_u5')
    if not wave:
        return None
    known = p.get('waveform_known', ())
    if known and not all(known):
        return None
    values = [round((x - 15.5) * 8) for x in wave]
    return bytes(max(-128, min(127, v)) & 255 for v in values).hex()


def _volume_step(value):
    return int(round(15 * _amplitude(None, _DEVICE, value)))


def _segment_notes_huc6280(performance):
    notes, losses = _segment_notes(
        performance, chip='huc6280', wave_of=_wave_hex,
        volume_of=_volume_step, prefix='huc6280_v2',
        unit_filter=lambda u: u.section == 'wave' and u.role == 'melody')
    devices = {d.device_id: d for d in performance.devices}
    for u in performance.units:
        if devices[u.device_id].chip != 'huc6280':
            continue
        if u.section != 'wave' or u.role != 'melody':
            continue
        if any(isinstance(v, (tuple, list)) and len(v) >= 3 and v[1] != v[2]
               for _, v in u.volume_curve):
            losses['huc6280_v2_stereo_balance_folded_to_mono'] += 1
    return notes, losses


def project_huc6280_opl3_v2(performance, reserved, *, force=False):
    """HuC6280 wave lanes as HuC6280v2 OPL3 4-op voices.

    Same contract as scc_v2.project_scc_opl3_v2: (rows, losses,
    placements, used_channels, plan).
    """
    notes, losses = _segment_notes_huc6280(performance)
    return _project_opl3_v2(performance, reserved, notes, losses,
                            label='HuC6280v2', prefix='huc6280_v2',
                            force=force)


def project_huc6280_fm_v2(performance, target_chip, clock, reserved, *,
                          force=False):
    """HuC6280 wave lanes as HuC6280v2 OPM / OPNA 4-op voices.

    Same contract as scc_v2.project_scc_fm_v2: (rows, losses,
    allocation, plan).
    """
    notes, losses = _segment_notes_huc6280(performance)
    return _project_fm_v2(performance, target_chip, clock, reserved,
                          notes, losses, label='HuC6280v2',
                          prefix='huc6280_v2', force=force)
