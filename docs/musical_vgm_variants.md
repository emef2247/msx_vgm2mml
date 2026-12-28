# Musical-layer cartridge VGM variants

`export_mgs.py --vgm-variants` adds independent target VGM products. The
ordinary MML/MGS, native reference VGM and score blueprint keep their existing
roles. An unavailable MGS mapping does not prevent the variant pass from
running. Normal MGS status and variant status are reported separately.

Example:

```sh
python scripts/export_mgs.py INPUT --outdir OUTPUT --vgm-variants --force
```

The input-relative parent directory is retained. Within each output package:

```text
tracks/<stem>.mml, <stem>.mgs, <stem>.vgm
blueprint/<stem>.mml, <stem>.midi
vgm-variants/sfg01/<stem>.vgm
vgm-variants/makoto/<stem>.vgm
vgm-variants/sfg01/makoto/<stem>.vgm
vgm-variants/sfg01/msxaudio/<stem>.vgm
vgm-variants/layered/<stem>.vgm
vgm-variants/sfg01/scc/<stem>.vgm
vgm-variants/makoto/scc/<stem>.vgm
vgm-variants/layered/scc/<stem>.vgm
_diagnostics/<stem>/vgm_variants/
```

Only applicable, successful profiles are published. Composition profiles
live under their base profile's folder, in a subfolder named by the added
element alone: the second or later cartridge (`makoto`, `msxaudio`, `opl3`,
`misato`), the kept native chip (`scc`, `psg`) or the rhythm source
(`opllrhythm`). A composition whose output is byte-identical to
its base profile's output is not published; the diagnostics record it as
`identical_to_parent`. The two auxiliary SFG01 compositions are OPM, or
OPM + PCM when the source carries PCM.
PCM-bearing sources can use makoto, layered, and the two auxiliary SFG01
compositions; plain sfg01 cannot play their PCM, so like misato and opl3
it omits the PCM content under --force (recorded as a loss) and is
unavailable without it. Native OPNA rhythm can
also use the Makoto auxiliary composition. Unsupported profiles have explicit
reasons in `_diagnostics/<stem>/vgm_variants.json`.

Two rhythm-source variants subdivide the base compositions:
`sfg01_opllrhythm` keeps the plain `sfg01` melody projection but
does not project the OPLL rhythm at all: the percussion stays on
the native YM2413 lane.  `sfg01_opl3` keeps the plain `sfg01`
melody projection and plays the OPLL rhythm on the OPL3 (YMF262)
rhythm unit instead of the FM one-shot table.

| Profile | FM / auxiliary sound hardware |
| --- | --- |
| **Base profiles** | |
| sfg01 | YM2151 at 3,579,545 Hz, plus native YM2413 and AY PSG |
| makoto | YM2608 at 8 MHz, plus native YM2413 and AY PSG |
| misato | The makoto composition on the Misato (OPN3) cartridge: YM2608 at 8 MHz with no ADPCM unit, so PCM content has no destination and percussion plays on the native rhythm unit, plus native YM2413 and AY PSG |
| msxaudio | Y8950 FM as the main target: YM2413 projected to Y8950 FM (the commercially observed conversion table) and its native rhythm unit, native Y8950 retained, Y8950 Delta-T for PCM, plus PSG. NES APU / FDS and HuC6280 waveform voices project through the four-harmonic wave projection; the nine FM channels hold two four-carrier voices, so further waveform lanes are an explicit omission under `--force` only |
| opl3 | YMF262 FM as the main target: YM2413 projected to OPL3 FM (the commercially observed conversion table) and its rhythm unit, native Y8950 and YMF262 retained (4-op pairs included), plus PSG. OPM and OPNA four-operator FM project to the YMF262 four-operator pairs (OPNA rhythm and ADPCM-B have no destination in this profile). Each SCC, NES APU / FDS and HuC6280 waveform lane takes one 4-op pair in algorithm 3, with its component balance, feedback and modulation depth derived from the measured waveform spectrum; an APU lane doubles onto a pair still free after every lane is placed (WS0 left, WS4 on the twin's sounding operators right), and waveform lanes beyond the six pairs are an explicit omission under `--force` only. No PCM destination |
| layered | YM2151 and YM2608 FM in parallel, plus the YMF262 and Y8950 FM projections where the source admits them, YM2608 ADPCM-B / native rhythm, YM2413 and PSG |
| **PCM complements: a second or later cartridge adds PCM playback** | |
| sfg01_makoto | YM2151 FM, YM2608 ADPCM-B / native rhythm, YM2413 and PSG |
| sfg01_msxaudio | YM2151 FM, Y8950 Delta-T, YM2413 and PSG |
| makoto_msxaudio | The makoto composition plus an MSX-AUDIO: decoded PCM splits across the YM2608 ADPCM-B and the Y8950 Delta-T, 256 KiB each |
| makoto_msxaudio_msxaudio | The makoto/msxaudio composition plus a second MSX-AUDIO: decoded PCM splits across the ADPCM-B and two Delta-T units (the second written as the VGM dual-chip Y8950), 256 KiB each |
| msxaudio_msxaudio | Two MSX-AUDIO cartridges: the first unit's FM and Delta-T plus the second unit's Delta-T as a second PCM voice, written as the VGM dual-chip Y8950; 256 KiB per unit |
| misato_msxaudio | The misato composition plus Y8950 Delta-T for PCM content. There is no misato_makoto: Misato and Makoto are both OPNA cartridges and their I/O ports collide |
| opl3_makoto | The opl3 composition plus YM2608 ADPCM-B for PCM content |
| opl3_msxaudio | The opl3 composition plus Y8950 Delta-T for PCM content |
| **Rhythm complements: a second or later cartridge adds a rhythm unit** | |
| sfg01_misato | YM2151 FM, YM2608 native rhythm and SSG on Misato (no ADPCM-B), YM2413 and PSG |
| sfg01_opl3 | sfg01 with the OPLL rhythm on the YMF262 rhythm unit |
| **Native chip kept** | |
| sfg01_opllrhythm | sfg01 with the OPLL rhythm left native on the YM2413 |
| scc_layered | Real SCC plus both FM layers |
| psg_layered | Native AY PSG plus the FM doublings |

## Layered FM

`layered` projects the same musical FM voices independently to SFG01 at
3,579,545 Hz and Makoto at 8 MHz. Waveform voices approximated by FM also use
both targets. Each chip has its own allocation and approximation diagnostics
under `plan.fm_layers`; the Makoto layer retains its six-channel limit even
though SFG01 has eight. Without force, a required capacity omission blocks the
profile; with force, omissions are reported separately for each FM layer.

The OPL3 (YMF262) and MSX-AUDIO (Y8950) projections join as further layers
(owner, 2026-11-25) for the sources their base profiles support, with the
same per-layer entries in `plan.fm_layers`. A layer whose gate or capacity
does not admit the source (an OPM source, for example, has no Y8950
projection) is recorded there with its reason instead of failing the whole
profile. The OPL layers carry their base profiles' rhythm-unit projection
of OPLL percussion; the shared PSG/OPLL auxiliary lanes and the PCM path
are still projected once, as below.

PSG, OPLL, native rhythm, and PCM are projected once. PCM uses Makoto's existing
256 KiB ADPCM-B path, including representative reuse where supported. For an
OPLL source the native YM2413 lane joins the stack as a third FM layer (owner,
2026-11-14: every FM source is a layering target): its melody and its rhythm
play natively, and the PCM rhythm substitute is not derived. There is
no additional MSX-Audio bank or automatic FM gain reduction in this profile.
Both FM layers retain the ordinary mapping levels, so listening balance may
differ from a single-chip profile. Song timing and loop positions are shared.

## Real SCC with FM companions

SCC-bearing sources additionally publish `scc_layered`: real SCC plus
both FM approximations.
The real SCC lane is reconstructed from the same NativePerformance pitch,
volume and waveform curves, without reopening the source file. Its original
clock/level are retained.
PSG, OPLL, noise and PCM are not duplicated. The composition
retains its existing single PCM bank and 256 KiB budget.

The additional profiles require sounding SCC units on one primary cartridge.
Ordinary SCC channel 4/5 wave sharing is checked; incompatible simultaneous
waveforms are unavailable rather than silently overwritten. SCC+ independent
wave banks retain the native chip-type flag. Extended test/phase controls,
unknown waveforms or unrepresentable pitch also yield explicit unavailable
reasons. This does not add HuC/APU/FDS-to-SCC mapping. Musical time is unchanged;
the SCC loop boundary reasserts its enable mask and active voice state.
Per-profile write CSVs and `plan.real_scc` make the additional lane inspectable.
No detune is added and relative loudness still needs user listening checks.

## Native PSG with FM companions

PSG-only sources additionally publish `psg_layered`: the native AY lanes stay exactly as in the base profiles,
and the PSG tone voices are doubled by the FM additive projection
(square spectrum) on the FM layers. Noise-only
intervals rest on the FM side and stay on the native AY; a hardware
envelope shape is not reproduced by the doubling. Both facts are
recorded as losses. The profiles require a PSG-only source: any
other sounding chip makes them unavailable. Per-profile write CSVs
and `plan.psg_fm_doubling` make the additional lanes inspectable.

## Representation boundary

The pipeline is source analysis -> `NativePerformance` -> target projection
-> VGM serialization. Target projectors do not open the source VGM or invoke
Segment/event-based conversion choreography. Authored performances without a
source file are valid inputs. Native controls preserve the original register
semantics and event order; they are not an alternative owner of editable
pitch, volume, voice, gate or percussion curves.

Native FM units group complete gates and retain mid-gate voice changes,
partial operator key transitions and shared effects. Carrier attenuation is
separated from native voice TL and recombined at projection, including after
an algorithm change. OPN-family FNUM high/low writes remain atomic.

All times are original integer VGM samples (44,100 per second). Target
frequency encoders use physical Hz and the clock actually stamped into the
output. No 60 Hz grid replaces source timing. Native pattern descriptions do
not duplicate or retime source controls. VGM song loops retain the native
loop time; serializer compaction keeps first register assignments within the
loop even when their values match the introduction. Decoded PCM runs crossing
the song-loop entry are partitioned there, so continuation triggers are inside
the repeat rather than only in the introduction.

## Sources and approximations

- OPN2, OPNA and OPM FM use musical pitch, volume and voice curves. Existing
  measured conversion helpers and LFO depth tables are reused. Native FM
  channel limits are applied only to the target. Excess lanes require force
  for explicit omission.
- SCC, HuC6280 waveform voices, NES pulse/triangle and FDS waves use a
  four-operator additive approximation. Four selected harmonics are retained;
  phase and analog transfer are not reproduced. FDS's 64 cells are reduced to
  32 for this approximation. HuC LFO-dependent pitches currently use the
  retained base pitch and report the omission of phase modulation.
- HuC/NES noise and DCSG use available AY/SSG generators. Shared noise periods,
  range clamping, spectrum and volume approximations are diagnosed. There
  are at most three AY voices, plus three OPNA SSG voices where present.
- Native PSG/SSG and OPLL retain their own target chip families. PSG shared
  hardware envelope controls remain distinct from the score's sounding gates.
  Native OPLL/OPNA percussion attacks, stops and levels come from percussion
  records; oscillator/global/pan effects remain separate controls.
- On the PCM-capable compositions (Makoto ADPCM-B, MSX-Audio Delta-T and
  their SFG01 combinations) OPLL percussion is played as PCM:
  the IKAOPLL-rendered hit library in `data/presets/rhythm_pcm/` becomes
  one asset per percussion event, at the event's level.  The library is
  staged with one uniform gain per library (loudest hit at -1 dBFS);
  the raw IKAOPLL renders peak near -32 dBFS and left the PCM voice
  buried under the FM lanes.  In `layered`, an OPLL source's rhythm
  instead plays on the native YM2413 lane (see Layered FM).  Only the TOM
  tracks its oscillator pitch (measured); the other four instruments
  are fixed timbres.  Simultaneous hits are mixed and a later hit cuts
  a tail still playing, matching the OPLL retrigger behaviour; repeated
  hits deduplicate, so the DRAM cost is the song's unique hits.
  Plain `sfg01` has no PCM lane, so its OPLL rhythm is projected to
  fitted OPM FM one-shot voices (the `data/presets/sfg01/
  rhythm_fm_opll.json` table, fitted to the same IKAOPLL hits with
  IKAOPM in the loop) on at most two channels: at one instant the
  two loudest hits sound and a later hit cuts a ringing tail.
  `sfg01_opllrhythm` selects no FM rhythm table so the musical
  rhythm projection emits the percussion on the native YM2413 lane
  (mode, oscillator pitch, level curves and key masks).
- `NativePCM` retains decoded signed16 source content independently of opaque
  original PCM packets. OPN2 DAC, NES DPCM and HuC DDA are decoded. OPN2 uses
  the inherited shared decoded-supply renderer, including run splitting,
  rate clustering, deduplication and ADPCM-B/Y8950 encoding. Edited amplitudes
  are taken from PCM samples, never from a copied source payload.
- Generic decoded PCM overlaps are mixed at target projection because a
  cartridge has one Delta-T voice. Makoto and MSX-Audio each have a 256 KiB
  (262,144-byte) PCM budget. These profiles do not combine them into a 512 KiB
  pool; joint allocation across both cartridges is future work. Clipping and DRAM-capacity omissions are
  reported. Native OPNA ADPCM is preserved only on Makoto; a Y8950 relocation
  of that opaque transport is not implemented.

Within one source sample, voice/level writes after key-on currently project
the final onset curve state before target key-on. Original control order is
retained in native evidence and these cases have an explicit onset-order loss.

Cross-chip CH3 special mode, CSM, noise/SSG-EG, post-gate channel effects and
clock-dependent envelope/timer differences have explicit loss records where
not implemented exactly. NES DPCM memory uses the source data-block image;
missing bytes and mid-play rate/level changes are diagnosed. Analog filtering
and cross-chip acoustic equivalence are not claimed. These are experimental
playback projections; source evidence is retained for improved future maps.

## Inspection and publication

Each variant has a `.writes.csv` and `.projection.json` in its diagnostic
profile directory, alongside native JSON/CSVs. The write CSV retains musical
unit/device/source identities, exact samples, target bytes and whether a
redundant assignment was emitted. PCM inventory/rate/DRAM statistics and
projection losses are recorded in JSON. A successful write/framing check does
not establish acoustic equivalence.

Publication uses the existing ownership hashes and atomic bundle rollback.
Failed or disabled profiles remove their owned old products; user-modified
files are protected. The previous underscore layout (`vgm_variants/<stem>/`)
is recognized for owned-file migration/removal, not used for new products.
Generated folders from either layout are excluded from recursive inputs.

## Byte-budget representative reuse

The OPN2 musical route first keeps exact payload/run sharing and the established
rate clustering. If the unique encoded bank still exceeds the cartridge budget,
a separate target-only policy selects existing representatives using playback
demand and coarse normalized-envelope/duration/zero-crossing features. Every
playback is mapped; DC-only or delayed-onset assets cannot replace an active
onset. The result has no 96-slot constraint, remains within 256 KiB, and records
source-to-representative distances, counts and playback rate changes. These
features are capacity heuristics, not a claim of perceptual equivalence. No
source PCM content or event time is changed. If no feasible audible
representative exists, the failure is explicit rather than silently dropping
playbacks. The generic NES/HuC renderer has not yet adopted this policy.

## MSM6258 musical PCM

Eligible primary MSM6258 ADPCM4 / 10-bit-output playback is decoded into source-native signed16
assets before cartridge projection. Encoded bytes, original controls, timing,
reset evidence and source identities remain available in native diagnostics.
ADPCM3, 12-bit output, mid-play pan changes, unknown reset/rate and incomplete supply remain explicit
source decisions; they must not silently become FM-only success.

OPM + MSM6258 inputs use the existing Makoto, SFG01 + Makoto,
SFG01 + MSX-Audio and layered profiles. PCM is re-encoded as target ADPCM-B,
with one 256 KiB budget per cartridge. Standalone SFG01 has no PCM destination.
Exact encoded payloads are shared first. Capacity windows and song-loop cuts
preserve the source sample origin and scheduled playback endpoints. Padding
is included in the budget. There is no MDX/PDX 96-slot constraint.

When the bank exceeds capacity, `--force` enables the existing representative
selection policy. Every eligible playback receives a sample; substitutions,
source/representative identities, rate changes and any rate clamping are
reported in projection JSON alongside the target write CSV. Source assets
are unchanged. This is lossy capacity fitting, not perceptual equivalence.
Without force, over-budget banks and unresolved source evidence are rejected.
Force can omit unresolved source assets, with explicit loss counts.

MSM pan and mute are retained per playback, independently of payload sharing.
MSX-Audio folds stereo routing to mono with a loss record. Overlapping MSM
assets or a mixture with another decoded PCM family require an explicit mix
policy and currently fail. Fresh target predictors at packaging cuts,
linear resampling and finite decoded coverage are reported limitations.
Hardware playback and private-fixture regression remain separate validation.

The first source decoder uses the established x68k 10-bit MSM transition,
low nibble first, known reset predictor -2/index 0 and signed16 scaling.
The 12-bit output mode is explicitly unresolved, not silently decoded as 10-bit.
Blocking native analysis issues conservatively invalidate all its decoded assets;
observations do not. At most one VGM tick of fractional finite-exhaustion
rounding can be clipped downward, with exact rational exhaustion and the
original gate endpoint retained in asset metadata and source decisions. Larger
overruns remain unresolved; no extra samples or last-value hold are invented.

## SegaPCM musical PCM

The native SegaPCM trace retains write-observed configuration intervals
only; audible gates are not part of that evidence. A separate playback
reconstruction re-executes the channel runtime under the
VGMPlay-compatible model documented across the project family: channel
RAM resets to FF (every channel disabled), samples are unsigned bytes
centred at 0x80, each output frame (clock / 128) advances a 16.8
fixed-point address by the programmed delta, the end page is checked
before the fetch and stops the channel or wraps it to the loop
address (a natural stop clears the address fraction), and the control
register's bank bits select the ROM window. Uncovered ROM bytes read
as 0x80 and are counted in the source decisions. Only the first chip
instance is decoded.

Each gate becomes a decoded asset at its own byte rate
(clock * delta / 32768); a mid-gate delta change starts a new asset,
and an asset starts when bytes actually flow, so a gate keyed on with
delta still zero does not stretch its byte sequence over the silent
setup span. Stereo volumes fold to mono by their mean.

OPM + SegaPCM inputs use the Makoto, MSX-AUDIO-stacking and layered
profiles, and the OPL3 profiles. The OPM part projects through the
four-operator OPL3 route established for OPM sources: the plain
opl3 profile has no PCM destination, so its PCM content is an
explicit omission under `--force` (counted as
`pcm_content_omitted_no_opl3_destination`), while opl3_makoto and
opl3_msxaudio carry the PCM on their paired cartridge, and the
opl3 layer of layered carries the OPM part beside the stack's own
PCM lane. Each cartridge PCM unit is a single voice: overlapping
assets mix into it, identical encoded windows are shared, and windows
over the unit's 256 KiB budget are omitted under `--force` with
explicit loss counts. The makoto/msxaudio and
makoto/msxaudio/msxaudio compositions split overlapping assets
across two or three units (256 KiB each), which removes most of the
mixing. A single unit is therefore an approximation for this family:
the data usually fits, but the polyphony does not.
