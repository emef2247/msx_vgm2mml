# Setting up the tools for batch MGS generation

To generate MML and MGS files in batch from VGM/VGZ with `msx_vgm2mml`, you need the JavaScript version of MGSC (`mgsc-js`) and `libkss-js` for playback verification. The MSX (real hardware) version of MGSC does not need to be installed. If a native executable version of `mgsc` is on your PATH, the existing batch processing prefers it (this script does not change that setting).

## Prerequisites

- Python 3
- Node.js and npm (both runnable as commands)
- The full `msx_vgm2mml` repository
- An internet connection for the first install

Run the following from the **repository root**, in PowerShell on Windows or a shell on Linux/WSL. On WSL, install Node.js/npm inside WSL.

## Installation

```sh
python scripts/setup_mgs_tools.py
```

This command installs the following npm packages inside the repository:

- `mgsc-js@2.0.0`: compiles MML to MGS
- `libkss-js`: MGS playback and Key-On verification

It uses `npm install --no-save --package-lock=false`, so it does not install anything globally or generate a `package-lock.json`. It may affect existing npm dependencies, so check the state of your working tree if needed. The `libkss-js` version is not pinned.

## Checking the environment only

```sh
python scripts/setup_mgs_tools.py --check
```

This installs nothing and only checks Node.js/npm, MGSC initialization, and that `libkss-js` loads. **This check does not guarantee that actual playback results from libkss are correct.**

## Generating MGS files in batch

```sh
python scripts/export_mgs.py INPUT_DIR --outdir OUTPUT_DIR --force
```

A single `.vgm`/`.vgz` file can also be given as input. The output contains per-song `tracks/` (MML/MGS) and `_diagnostics/` (reports and logs). To skip Key-On verification, add `--skip-keyon-counts`.

```sh
python scripts/export_mgs.py INPUT_DIR --outdir OUTPUT_DIR --force --skip-keyon-counts
```

For the default normalization settings of `export_mgs.py`, the limits of `--force`, and how errors are judged, see the [batch conversion documentation](batch_mgs.md). A successful MGS compile alone does not guarantee playback equivalent to the source VGM.

## Common problems

- **`node` or `npm` not found**: install Node.js/npm and check your PATH.
- **Cannot load `mgsc-js`**: re-run the setup from the repository root. The npm environments of WSL and Windows are separate.
- **Cannot load `libkss-js`**: likewise, re-run the setup. If you do not need verification, use `--skip-keyon-counts` when converting.
- **npm permission or network errors**: check the npm logs and your network settings. Do not casually run `sudo npm install`.
- **The native mgsc takes precedence**: this is the existing batch behavior. To explicitly use the JS version, consider `--mgsc-module`. See the [batch conversion documentation](batch_mgs.md) for details.

This script does not install Python, Node.js, or npm themselves. For the distribution terms of MGSC and libkss, see `THIRD_PARTY_NOTICES.md` in the repository.
