#!/usr/bin/env bash
# Install the three renderers used by SCCv2 (--scc-v2) fitting:
#
#   ikaOPM_sim    IKAOPM RTL simulator        -> OPM fits
#   vgm2wav       libvgm (ymfm core)          -> OPNA fits
#   render_nuked  Nuked-OPL3 VGM renderer     -> OPL3 fits
#                 (render_nuked.c next to this script, compiled against
#                 the libvgm tree's bundled Nuked core; vgm2wav cannot
#                 select the Nuked core, hence the separate harness)
#
# Everything is cloned and built under one prefix:
#   setup_renderers.sh [--prefix DIR] [--rebuild]
# Default prefix: ~/scc_v2_renderers (or $SCC_V2_PREFIX).  Binaries land
# in <prefix>/bin; components already present there are skipped unless
# --rebuild is given.  At the end the script prints the environment
# variables export_mgs.py reads.
#
# Prerequisites (Debian/Ubuntu): git, cmake, a C/C++ toolchain, make,
# python3, Verilator and zlib headers:
#   sudo apt install -y git cmake build-essential verilator zlib1g-dev
set -euo pipefail

PREFIX="${SCC_V2_PREFIX:-$HOME/scc_v2_renderers}"
REBUILD=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    --rebuild) REBUILD=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

SRC="$PREFIX/src"
BIN="$PREFIX/bin"
mkdir -p "$SRC" "$BIN"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

missing=()
for tool in git cmake gcc g++ make python3 verilator; do
  command -v "$tool" >/dev/null || missing+=("$tool")
done
[[ -f /usr/include/zlib.h ]] || missing+=("zlib.h (zlib1g-dev)")
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "missing prerequisites: ${missing[*]}" >&2
  echo "Debian/Ubuntu: sudo apt install -y git cmake build-essential verilator zlib1g-dev" >&2
  exit 1
fi

clone_or_update() {  # url dir
  if [[ -d "$2/.git" ]]; then
    git -C "$2" pull --ff-only
  else
    git clone --depth 1 "$1" "$2"
  fi
}

have() { [[ $REBUILD -eq 0 && -x "$BIN/$1" ]]; }

# --- IKAOPM simulator ---------------------------------------------------
if have ikaOPM_sim; then
  echo "ikaOPM_sim: already installed, skipping (use --rebuild to redo)"
else
  clone_or_update https://github.com/emef2247/IKAOPM-verilator "$SRC/IKAOPM-verilator"
  cd "$SRC/IKAOPM-verilator"
  if [[ ! -f rtl/src/IKAOPM.v ]]; then
    bash tools/create_rtl_dir.sh --fetch-raw https://github.com/ika-musume/IKAOPM
  fi
  bash build_and_run.sh --build-only
  cp build/obj_dir/ikaOPM_sim "$BIN/ikaOPM_sim"
  echo "ikaOPM_sim: installed"
fi

# --- libvgm / vgm2wav -----------------------------------------------------
if have vgm2wav; then
  echo "vgm2wav: already installed, skipping (use --rebuild to redo)"
else
  clone_or_update https://github.com/ValleyBell/libvgm "$SRC/libvgm"
  # Only the vgm2wav target is built.  The audio-device drivers stay off:
  # vgm2wav renders to a file, and ALSA/PulseAudio dev packages are then
  # not required.  (BUILD_LIBAUDIO=OFF is not used: the player library
  # vgm2wav links against needs its WAV writer.)
  cmake -S "$SRC/libvgm" -B "$SRC/libvgm/build" \
    -DCMAKE_BUILD_TYPE=Release -DAUDIODRV_ALSA=OFF -DAUDIODRV_PULSE=OFF
  cmake --build "$SRC/libvgm/build" --target vgm2wav -j"$(nproc)"
  cp "$SRC/libvgm/build/bin/vgm2wav" "$BIN/vgm2wav"
  echo "vgm2wav: installed"
fi

# --- Nuked OPL3 renderer ----------------------------------------------------
if have render_nuked; then
  echo "render_nuked: already installed, skipping (use --rebuild to redo)"
else
  [[ -d "$SRC/libvgm/emu/cores" ]] || \
    clone_or_update https://github.com/ValleyBell/libvgm "$SRC/libvgm"
  gcc -O2 -DHAVE_STDINT_H -I"$SRC/libvgm/emu/cores" \
    "$SCRIPT_DIR/render_nuked.c" "$SRC/libvgm/emu/cores/nukedopl3.c" \
    -o "$BIN/render_nuked" -lm
  echo "render_nuked: installed"
fi

# --- smoke check --------------------------------------------------------------
SMOKE_VGM="$SRC/IKAOPM-verilator/tests/vgm/ym2151_scale_rom1.vgm"
if [[ -f "$SMOKE_VGM" ]]; then
  "$BIN/ikaOPM_sim" "$SMOKE_VGM" --output "$PREFIX/smoke_opm.wav" >/dev/null
  echo "smoke: ikaOPM_sim rendered $(stat -c%s "$PREFIX/smoke_opm.wav") bytes"
  "$BIN/vgm2wav" --loops 0 --fade 0 "$SMOKE_VGM" "$PREFIX/smoke_vgm2wav.wav" >/dev/null
  echo "smoke: vgm2wav rendered $(stat -c%s "$PREFIX/smoke_vgm2wav.wav") bytes"
fi
echo "smoke: render_nuked runs ($("$BIN/render_nuked" 2>&1 | head -1))"

echo
echo "Done. Add to your shell profile:"
echo "  export MSX_SCCV2_IKAOPM_SIM=\"$BIN/ikaOPM_sim\""
echo "  export MSX_SCCV2_VGM2WAV=\"$BIN/vgm2wav\""
echo "  export MSX_SCCV2_NUKED_RENDER=\"$BIN/render_nuked\""
