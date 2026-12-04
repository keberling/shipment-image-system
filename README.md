# Shipment Image System

A packing station for one mini PC. A webcam looks down into an open box. You teach it a product by showing the package (no long training run). When someone puts that product in a box, the station adds it to the list.

Recognition stays on the PC. The first install may download Python and, if this PC has an NVIDIA GPU, a CUDA 12 runtime. After that, packing does not need the internet.

Public source: <https://github.com/keberling/shipment-image-system>

## Install on Windows 11 (Administrator PowerShell)

Paste this one line. It downloads the public project, puts it in `C:\sis`, and installs it. No token and no git.

```powershell
$ErrorActionPreference='Stop'; $z=Join-Path $env:TEMP 'sis-main.zip'; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip' -OutFile $z; $stage=Join-Path $env:TEMP 'sis-extract'; if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }; Expand-Archive -LiteralPath $z -DestinationPath $stage -Force; $src=(Get-ChildItem -LiteralPath $stage -Directory | Select-Object -First 1).FullName; New-Item -ItemType Directory -Force -Path 'C:\sis' | Out-Null; & robocopy $src 'C:\sis' /E /NFL /NDL /NJH /NJS /nc /ns /np; if ($LASTEXITCODE -ge 8) { throw "Could not copy the program to C:\sis (robocopy $LASTEXITCODE)" }; powershell -NoProfile -ExecutionPolicy Bypass -File 'C:\sis\install.ps1'
```

Then open `http://127.0.0.1:8741/`. The longer setup notes, including the HP Z2 / Quadro P1000, are in [DEPLOY.md](DEPLOY.md).

## Day to day

- **Place it down** (the default) when you train. Set the product on the box floor and take your hand away. The station waits, then saves the crop you see in the thumbnail.
- **Hold it up** if you have to keep hold of it. The hand is painted out of the crop before the photo is saved.
- **Test recognition** shows the top matches for the current view.
- An unrecognized line lists the top three names. One tap assigns that name and keeps the crop as training.
- **Install update** checks the public repo and shows `Update available: old -> new` when the VERSION file moved. Photos and settings are backed up first and restored if the new version does not start.

The version is `0.5.1`, in `VERSION` and in `CHANGELOG.md`. DINOv3 ViT-S/16 is the default embedder when its ONNX has been downloaded. The DINOv3 license allows commercial use; a copy is in `models/DINOv3-LICENSE.md`. The GPU install pins cuDNN 9.10.2.21 so the Quadro P1000 does not silently fall back to CPU. The page refresh does not start nvidia-smi or any other program, so a console window does not flash. The live picture is encoded at 1920 pixels and JPEG quality 88, off the camera loop. Tap it for the full frame. Health shows the real capture size, format, and fps. Model lab can switch to a dropped-in ONNX file. CLIP or SigLIP text is used only when that text file and vocab are in `models/`. Confirming an unsure line adds the photo to the gallery. The open box keeps a live list: added, removed, put back, moved, and covered. Closing the box writes that list. A CSV of the session is at `/api/boxes/<id>/packing.csv`. Updates compare that file on the public repo. Nothing starts at sign-in. After install, double-click **Shipment Image System** on the desktop. Close the Edge window to stop it. **Update Shipment Image System** asks for Administrator, stops the app, and updates. If the page does not open, run `powershell -ExecutionPolicy Bypass -File C:\sis\scripts\Diagnose.ps1` and read `C:\sis\data\logs`.

A name is logged only when the neural model is loaded, the hand is out of the box, the picture has settled, the embedding clears a margin, and a saved photo lines up (or a barcode matches). If any of that fails, the line says unrecognized and shows the closest names. It does not guess. If the red banner says **Recognition model not loaded**, nothing is identified: that means ONNX Runtime did not import, which on the first test PC was a missing Visual C++ update, not a bad camera. Color and HOG are not used as a silent substitute.

DINOv2-small (about 85 MB) is the recognition model. The installer downloads it from Hugging Face and checks the checksum. It is not in the git repo. On this build machine one 224px embedding is about 45 ms on CPU. Five views plus the photo check stay under a couple of seconds here. It was not timed on the Quadro P1000. CUDA 12 is used only when the NVIDIA driver is 527.41 or newer. Driver 582.99 on the packing PC qualifies. An older driver stays on CPU and the page says to update it. `nvidia-smi` is also checked in `C:\Program Files\NVIDIA Corporation\NVSMI` because it is often not on PATH. `onnxruntime` is pinned to 1.22.0. The installer and the updater both run `python -m sis.ortcheck` and stop if the installed build is anything else, including an older 1.18.1 that a skipped pip step could leave behind. With driver 582.99 the Quadro uses the CUDA 12 wheel (`onnxruntime-gpu` plus the pip CUDA 12 runtime packages, no toolkit install). If that wheel fails, the station goes back to the CPU build of 1.22.0 and says so. Version 1.32.0 failed to import on this PC (`DLL load failed` against Visual C++ 14.0.24212). The installer installs the current Visual C++ 2015-2022 x64 runtime and refuses to finish if `import onnxruntime` still fails.

## Develop

```text
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/fetch_model.py --ensure
.venv/bin/python -m sis
.venv/bin/pytest
```

The page is `http://127.0.0.1:8741/`. Tests do not need a webcam. The small MobileNet file and the palm detector are in `models/`. DINOv2-small and U2-Netp download on install if you want the Accurate setting; the checksum skips them when they are already correct.
