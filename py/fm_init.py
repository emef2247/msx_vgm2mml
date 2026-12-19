"""File-head initialization content and pacing, shared by every VGM writer.

Two writers serialize cartridge VGMs -- the musical variant
writer (``musical_variants._write``) and the native target
writer (``opn2_target_vgm.write_vgm``, which also serves the
OPM/OPNA/DCSG converters) -- and the preparation a chip needs
before musical zero does not depend on which of them is writing.
This module decides what the preparation contains and where its
writes stand in file time; each writer only adapts its own row
shape around that, so the measured form cannot drift between
routes the way it did when the target writer had no preparation
at all.

The init is preparation before the song, not silence added to
it (owner, 2026-12-18): VGM has no negative time, so the writes
come first in file time and musical zero is where they end.
Spacing matched to the playback route's measured supply rate
(3-4 samples) still lost the final YMF262 104h on hardware
twice in five trials, always at the file head and never in the
music, so the owner chose real margin over writing 104h several
times and hoping one lands: every init write now stands 1 ms
from its neighbours, about eleven times the supply-rate
spacing, and the final 104h gets 50 ms of quiet on each side.
File spacing only stretches the gap between writes, not the
symbol time inside one, so this may not be the fix -- but a
failure at this spacing would let us say the file interval
isn't it, and the only cost is time before musical zero.  NEW
keeps its smaller isolation: bank 1 has worked in every
recording, so NEW has never been seen to drop, and 50 ms around
it too would push the preparation past 0.4 s for no measured
reason.  The OPNA's 29h (six-channel enable) gets the same
50 ms as 104h, by the same reasoning: it is the one mode write
whose loss would silence half the chip while every other write
lands, and it used to sit unpaced at sample 0, exactly the
file-head position where 104h was seen to drop.  The head wait
lets the player's own initialization drain first -- about 19 ms
for one cartridge beside the PSG at measured supply, roughly
13 ms more when other cartridges share the stream -- which is
about the first note landing at its musical time, not about
survival.
"""

DRAIN = 838          # ~19 ms of player initialization
DRAIN_EXTRA = 574    # ~13 ms more with other cartridges
GAP = 45             # 1.02 ms between init writes (44 is under 1 ms)
NEW_ISOLATION = 89   # ~2 ms around NEW
MODE_ISOLATION = 2205  # exactly 50 ms around 29h and the final 104h

# Which VGM commands belong to which cartridge chip, for the drain
# estimate above.  The PSG (0xa0) rides along in the base drain and
# data blocks (0x67) are not a chip at all.
COMMAND_CHIP = {0x54: 'opm', 0x56: 'opna', 0x57: 'opna', 0x5e: 'opl3',
                0x5f: 'opl3', 0x51: 'opll', 0x5c: 'y8950', 0xac: 'y8950_2',
                0xd2: 'scc'}

# Two dummy writes come first in every preparation: if a receiver
# was left mid-frame by a previous song's stop, one write resyncs
# it deterministically and the second covers the two-byte handler
# case, so no meaningful write is the sacrifice.  The dummies
# belong to whichever chip initializes first, and each chip's
# dummy is an idempotent documented write its own init is about
# to make anyway (a test register at zero, the OPNA's timer-flag
# reset, the OPLL's rhythm stop), so a dummy that does land
# changes nothing.
RESYNC_DUMMY = {'opm': bytes((0x54, 0x01, 0)),
                'opna': bytes((0x56, 0x27, 0x30)),
                'y8950': bytes((0x5c, 0x01, 0)),
                'y8950_2': bytes((0xac, 0x01, 0)),
                'opll': bytes((0x51, 0x0e, 0)),
                'opl3': bytes((0x5e, 0x01, 0))}


def opm_commands():
    """The minimal documented YM2151 initialization, once per file.

    Unlike the YMF262, whose map the init clears whole because
    its mode state had been seen to bite, the OPM and OPNA get
    only what a previous song could leave sounding or gating
    wrongly: timers and CSM off, noise off, every key off, every
    total level muted, and the LFO depths and rate at zero so a
    song that never touches the LFO does not inherit the last
    song's vibrato.  Voice, pitch and pan registers need no
    clear: every projector writes a channel's full voice before
    its first key-on, and a muted, keyed-off channel cannot
    sound whatever else it holds.  19h takes both latch values
    (bit 7 selects PMD, clear selects AMD) because one write
    would leave the other depth standing.  1Bh stays untouched:
    its CT bits drive cartridge pins, and the LFO waveform is
    set by whoever uses the LFO.  No LFO reset bit either --
    depth zero already means no modulation, and a reset phase
    is not something any projector assumes.
    """
    writes = [(0x14, 0x30), (0x14, 0x00),   # timer flags reset, CSM/timers off
              (0x0f, 0x00)]                 # noise off
    writes += [(0x08, ch) for ch in range(8)]          # every key off
    writes += [(reg, 0x7f) for reg in range(0x60, 0x80)]  # every TL muted
    writes += [(0x19, 0x00), (0x19, 0x80),  # AMD and PMD both zero
               (0x18, 0x00),                # LFO rate zero
               (0x01, 0x00)]                # test/LFO-reset register normal
    return [bytes((0x54, reg, value)) for reg, value in writes]


def opna_commands(*, adpcm_level=True):
    """The minimal documented YM2608 initialization, once per file.

    The same minimal shape as the OPM's (see opm_commands),
    plus the units only this chip has: the rhythm unit dumped,
    the ADPCM-B level at zero, and the SSG muted with its mixer
    at 3Fh, which is exactly the state the SSG projector's own
    mixer tracking starts from.  The six-channel enable (29h)
    comes early, right after the timer stop, because the manual
    makes it a prerequisite: channels 4-6 do not even accept
    their key-offs until 29h=80h has landed.  The writer still
    gives it 50 ms of quiet on each side, so the rest of the
    init simply follows its trailing isolation -- one write in
    a measured-good quiet form, not several writes hoping one
    lands.

    The rhythm total level (11h) goes to maximum, which the
    owner decided on 2026-12-18 after the init first left it
    alone for want of a neutral value: a native OPNA song that
    never writes 11h was playing its rhythm at whatever level
    the previous song happened to leave, and maximum at least
    makes that song deterministic and audible.  The YM2608
    application manual (chapter 4, RTL) gives 11h six bits,
    D5-D0, with D7/D6 unassigned: 64 steps of 0.75 dB, all
    ones at 0 dB and all zeros at -47.25 dB, so the documented
    maximum is 3Fh, not FFh.  That agrees with what the
    converters already assume -- the Misato rhythm counts its
    correction down from 3Fh as the unattenuated value.  The
    write follows the rhythm dump rather than preceding it, so
    raising the level cannot briefly unmute a previous song's
    rhythm tail at full volume.  It also goes in whenever the
    OPNA sounds at all, rhythm or not, because that is how the
    rest of this section already works: the dump, the ADPCM-B
    limit and the SSG mute are all unconditional shared state,
    and only the chip's presence is content-triggered.  A song
    that writes 11h itself still wins, since its write stands
    in the music after the preparation and 11h is not a
    deduplicated register in either writer.

    Two deliberate omissions remain.  The ADPCM-B gets no 00h
    reset: the RAM image rides in the prefix before the
    preparation, and while a reset should not erase loaded RAM
    (every PCM trigger in the music resets before it starts, so
    the route plainly tolerates it), 0Bh=0 alone already
    guarantees the unit is silent, and the init does not need
    the stronger claim.  LSI test (21h/12h), the ADPCM memory
    mode (01h) and the SSG I/O ports (0Eh/0Fh) are not ours to
    touch.

    The ADPCM-B limit (0Ch/0Dh) does get its reset value FFh,
    because it is the mirror of the level problem: a previous
    song that narrowed the limit leaves it narrow, and native
    packets that never write the limit then stop early.
    Projected PCM rewrites both registers per trigger either
    way.  ``adpcm_level=False`` drops only the 0Bh=0 write, for
    the case adpcm_b_without_level() describes.

    The prescaler select (2Dh, /6) closes the init: addressing
    2Dh alone selects /6 whatever the data, and /6 is what the
    projections already assume -- the SSG projector computes
    its periods for a 2 MHz SSG clock, which is /6's.  Some
    players may drop a write with no data meaning; the file is
    correct regardless, which is the standard the owner set for
    the YMF262 init.
    """
    writes = [(0x56, 0x27, 0x30), (0x56, 0x27, 0x00),  # flags reset, CSM/CH3/timers off
              (0x56, 0x29, 0x80),                       # six FM channels on
              (0x56, 0x10, 0xbf),                       # rhythm dump, all instruments
              (0x56, 0x11, 0x3f)]                       # rhythm total level maximum (D5-D0)
    if adpcm_level:
        writes.append((0x57, 0x0b, 0x00))               # ADPCM-B silent
    writes += [(0x57, 0x0c, 0xff), (0x57, 0x0d, 0xff)]  # limit at reset
    writes += [(0x56, 0x28, ch) for ch in (0, 1, 2, 4, 5, 6)]  # every key off
    # Every TL muted: 40h-4Eh per port, skipping the holes at
    # 43h/47h/4Bh (and 4Fh, which does not exist either).
    writes += [(cmd, reg, 0x7f) for cmd in (0x56, 0x57)
               for reg in range(0x40, 0x4f) if reg % 4 != 3]
    writes += [(0x56, 0x08, 0), (0x56, 0x09, 0), (0x56, 0x0a, 0),  # SSG volumes
               (0x56, 0x07, 0x3f),                                  # SSG mixer, all off
               (0x56, 0x22, 0),                                     # LFO off
               (0x56, 0x24, 0), (0x56, 0x25, 0), (0x56, 0x26, 0),  # timer values
               (0x56, 0x2d, 0x00)]                                  # prescaler /6
    return [bytes(write) for write in writes]


def opll_commands():
    """Silence the YM2413 at the head of the preparation.

    The OPLL is an FM chip, and it rode through the preparation
    uninitialized: a layered file spent up to 575 ms initializing
    the other cartridges while a previous song's OPLL could still
    be ringing, because nothing touched it until its first
    musical write.  Channels the song never uses were worse --
    a rhythm-only lane never keys the melody off at all, so a
    previous melody could sound through the whole file.

    Nineteen documented writes close both: the rhythm register
    at zero (mode and every rhythm key off), every key and
    sustain bit off, and every volume at full attenuation.
    30h-38h take FFh rather than 0Fh because the same registers
    carry two rhythm volumes each in rhythm mode -- 0Fh would
    leave the HH and TOM nibbles at maximum -- while FFh is
    muted under either interpretation.  The custom patch
    (00h-07h) stays: FFh selects a preset, so the patch is inert
    until a lane selects instrument 0, and a lane that does
    writes the patch bytes it observed.  Unobserved patch bytes
    can therefore still leak, which is the same partial-writer
    shape as the Y8950's native rhythm and wants reset defaults
    in the projector, not a bigger init.  The test register the
    datasheet doesn't document isn't touched.
    """
    writes = [(0x0e, 0x00)]                            # rhythm mode/keys off
    writes += [(0x20 + ch, 0x00) for ch in range(9)]   # keys, sustain off
    writes += [(0x30 + ch, 0xff) for ch in range(9)]   # every volume muted
    return [bytes((0x51, reg, value)) for reg, value in writes]


def psg_mute_commands():
    """Mute the AY while the FM cartridges initialize.

    This one goes past FM initialization, and it's here because
    the preparation created the problem: before it existed the
    PSG's first musical write came almost immediately, and its
    mixer write carries full channel state, so nothing rang for
    long.  A layered file now spends up to 575 ms preparing FM
    chips, which is plenty of time to hear the previous song's
    PSG through it.  Volumes go to zero before the mixer closes,
    because an AY channel with tone and noise both disabled
    still outputs its volume as DC.  A file with no preparation
    doesn't get these writes at all -- its first musical write
    already does the job, and its bytes shouldn't change.
    """
    return [bytes((0xa0, reg, value)) for reg, value in
            ((8, 0), (9, 0), (10, 0), (7, 0x3f))]


def scc_mute_commands():
    """Mute the SCC while the FM cartridges initialize.

    The same reasoning as psg_mute_commands, and the same limit:
    only a file that already has a preparation gets these.  The
    enable mask closes first, since that alone silences every
    channel, and the volumes follow so a lost mask write doesn't
    leave the previous song audible.
    """
    return [bytes((0xd2, 3, 0, 0))] + \
        [bytes((0xd2, 2, ch, 0)) for ch in range(5)]


# Recorded when the preparation leaves the ADPCM-B level alone
# (see adpcm_b_without_level).
ADPCM_LEVEL_LOSS = 'opna_adpcm_level_not_observed_init_level_omitted'


def adpcm_b_without_level(commands):
    """Does the music play ADPCM-B without ever setting its level?

    Projected PCM rewrites the full trigger including 0Bh every
    time, so only preserved native packets (or a passthrough
    lane) can look like this.  Under reset semantics such a song
    was already silent, so the case that matters is a rip that
    relied on the cartridge's prior state -- exactly the state
    the init exists to remove.  Silently muting it with 0Bh=0
    is still the one wrong option: the caller records
    ADPCM_LEVEL_LOSS and leaves the level unwritten, so the
    evidence stays visible instead of becoming a quiet file
    nobody can explain.  The rhythm total level (11h) has the
    same inheritance shape and gets the opposite treatment on
    purpose (see opna_commands): maximum keeps an unobserved
    rhythm audible and deterministic, where the only safe
    invented ADPCM level would be one that mutes it.
    """
    adpcm = [c for c in commands if c[0] == 0x57 and c[1] <= 0x0d]
    return bool(adpcm) and not any(c[1] == 0x0b for c in adpcm)


def y8950_commands(command=0x5c):
    """The minimal documented Y8950 initialization, once per unit.

    This chip played through the previous song in every profile
    until 2026-12-18, and its shared state bites harder than the
    OPM's: a leaked 08h DA/AD bit replaces the music output with
    DAC data until a PCM trigger happens to clear it, which a
    melody-only song never does; SP-OFF disconnects the speaker;
    a rhythm mode left standing steals channels 6-8 from the
    melody; CSM with a running timer fights every key; and NOTE
    SEL moves the keyboard split a step away from what the
    fitting assumed, which is exactly the kind of invisible
    detail that contaminates a listening judgement.  PCM-only
    compositions were the worst shape, because the FM section
    was never written at all, so whatever the previous song left
    keyed on kept sounding through the whole file.

    The shape follows the OPM and OPNA rather than the OPL3's
    full map clear.  There is no NEW bit and no waveform select
    here -- the FM section is YM3526-compatible sine only and
    the map ends at C8h -- and every FM, wave and rhythm
    template path writes a channel's full voice before its first
    key, so a muted, keyed-off channel cannot sound whatever
    else it holds.  01h is TEST, not a waveform-select enable
    (that bit is YM3812-only, the same carry-over the YMF262
    init already corrected), and it clears first because
    nothing else is guaranteed normal while it is nonzero.
    08h goes last so the chip is silent before music output is
    restored; its zero also states the 256Kbit DRAM, RAM memory
    type every PCM trigger already assumes.

    One point differs from the OPNA, and it is worth stating
    plainly: the ADPCM unit does get its reset here.  SP-OFF
    forces a 07h write anyway, and every PCM trigger in the
    music already writes 07h=01h after that same RAM load, so
    the reset is not a stronger claim than the music itself
    makes on its first trigger.  The level goes to zero first,
    so clearing SP-OFF cannot briefly unmute a leaked loop.

    Deliberate omissions, following the OPNA precedent: the
    keyboard ports (05h/06h), the 4-bit I/O ports (18h/19h,
    which the MSX-AUDIO standard uses for cartridge functions
    like filter switching, so they are not ours), DAC data
    (15h-17h, inert once DA/AD is zero), PCM-DATA (1Ah), the
    prescale (0Dh/0Eh, AD/DA only), ADPCM-DATA (0Fh, a memory
    buffer whose write could access external memory), and the
    start/stop/delta-N registers (09h-11h), which are inert
    while the unit is stopped and written in full by every
    trigger.  No isolation either: 104h and 29h earn their
    50 ms because the music needs them set, while every value
    here is a clear that our own files never set nonzero, so a
    lost write only matters when a previous song leaked that
    exact state.

    Two adjacent problems stay open on purpose, because both
    are listening-relevant.  Rhythm songs still jump DAM/DVB
    from zero to one at the first hit, since the projector
    writes BDh only at hit actions; the init makes that
    deterministic without deciding where the depths belong.
    Native rhythm re-emits only observed registers, so
    unobserved rhythm voice registers can still leak under
    muted TLs -- better fixed with reset defaults in the
    projector than by paying about 110 extra writes in every
    file.
    """
    writes = [(0x01, 0x00),                 # TEST clear, before anything else
              (0xbd, 0x00)]                 # rhythm mode, keys and depths off
    writes += [(0xb0 + ch, 0x00) for ch in range(9)]  # every key off
    # Every TL muted, KSL zero: the 18 assigned slots only, since
    # the holes between slot groups do not exist.
    writes += [(0x40 + slot, 0x3f)
               for slot in (*range(6), *range(8, 14), *range(16, 22))]
    writes += [(0x12, 0x00),                # ADPCM level zero
               (0x07, 0x01), (0x07, 0x00),  # ADPCM/memory reset, then release
               (0x02, 0x00), (0x03, 0x00),  # timer presets zero
               (0x04, 0x80),                # IRQ flags reset (its own write)
               (0x04, 0x78),                # timers stopped, all four masks set
               (0x08, 0x00)]                # CSM/NOTE SEL/DA-AD off, RAM 256K
    return [bytes((command, reg, value)) for reg, value in writes]


def pace(commands, cartridge_chips, *, final_104h=False):
    """Where each preparation write stands; also the total length.

    The player's own initialization drains once, then one write
    per millisecond, with isolation attached to the register
    rather than the file position: 29h and (when the YMF262
    closes the preparation) the final 104h each keep 50 ms of
    quiet on both sides, NEW keeps its 2 ms, and when no OPL3
    follows the music starts a millisecond after the last init
    write, because 29h already had its quiet.
    """
    cursor = DRAIN + (DRAIN_EXTRA if len(cartridge_chips) > 1 else 0)
    final = len(commands) - 1 if final_104h else None

    def isolation(index):
        command = commands[index]
        if command[:2] == bytes((0x5f, 0x05)):
            return NEW_ISOLATION
        if command[:2] == bytes((0x56, 0x29)) or index == final:
            return MODE_ISOLATION
        return GAP

    times = []
    for index in range(len(commands)):
        times.append(cursor)
        gap = isolation(index)
        if index + 1 < len(commands):
            gap = max(gap, isolation(index + 1))
        cursor += gap
    return times, cursor


def preparation(sections, present):
    """Dummies plus sections, paced: (commands, times, length).

    ``sections`` is [(name, commands)] in preparation order and
    ``present`` the VGM command bytes the music itself uses,
    which is what the drain estimate counts cartridges from.
    The resync dummies belong to the first chip that
    initializes, so a head mute never owns them.
    """
    sections = [(name, list(commands)) for name, commands in sections
                if commands]
    if not sections:
        return [], [], 0
    first = next(name for name, _ in sections if name in RESYNC_DUMMY)
    commands = [RESYNC_DUMMY[first]] * 2
    for _, section in sections:
        commands += section
    chips = {COMMAND_CHIP[c] for c in present if c in COMMAND_CHIP}
    times, total = pace(commands, chips,
                        final_104h=sections[-1][0] == 'opl3')
    return commands, times, total
