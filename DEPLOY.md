# Put the packing station on a Windows 11 PC

This is for the person setting up the computer. You do not need to be a programmer. The station is a full-screen page on that PC. Packing does not use the internet. The first install does, once, to get Python and (on an NVIDIA PC) the graphics runtime.

The project is public: https://github.com/keberling/shipment-image-system

The target machine is an HP Z2 SFF G4: Windows 11 Pro, Xeon E-2244G, 48 GB RAM, Quadro P1000 (4 GB). The steps are the same on another Windows 11 PC. If there is no NVIDIA GPU, recognition stays on the CPU.

## One command (Windows 11, Administrator)

1. Plug in the keyboard, mouse, and ethernet or Wi-Fi. The webcam can wait until after install.
2. Right-click the Start button, choose **Terminal (Admin)** or **Windows PowerShell (Admin)**. If Windows asks to allow changes, choose Yes.
3. Paste this one line and press Enter. It downloads the public zip, copies it to `C:\sis`, and runs the installer. No token. No git. You do not copy a zip by hand.

```powershell
$ErrorActionPreference='Stop'; $z=Join-Path $env:TEMP 'sis-main.zip'; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip' -OutFile $z; $stage=Join-Path $env:TEMP 'sis-extract'; if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }; Expand-Archive -LiteralPath $z -DestinationPath $stage -Force; $src=(Get-ChildItem -LiteralPath $stage -Directory | Select-Object -First 1).FullName; New-Item -ItemType Directory -Force -Path 'C:\sis' | Out-Null; & robocopy $src 'C:\sis' /E /NFL /NDL /NJH /NJS /nc /ns /np; if ($LASTEXITCODE -ge 8) { throw "Could not copy the program to C:\sis (robocopy $LASTEXITCODE)" }; powershell -NoProfile -ExecutionPolicy Bypass -File 'C:\sis\install.ps1'
```

The same steps are in `bootstrap.ps1` if you would rather save a file than paste one long line.

When it finishes, Edge or Chrome should open the station. If it does not, open Edge and go to `http://127.0.0.1:8741/`.

The installer installs the Visual C++ 2015-2022 x64 runtime, then checks that `import onnxruntime` works. It is pinned to onnxruntime 1.22.0. Version 1.32.0 failed on a PC that still had Visual C++ 14.0.24212 (`DLL load failed while importing onnxruntime_pybind11_state`). If that import still fails, the installer stops with ERROR. It does not leave the station guessing from color alone.

`nvidia-smi` is looked up on PATH, in `C:\Windows\System32`, and in `C:\Program Files\NVIDIA Corporation\NVSMI`. CUDA 12 is installed only when the driver is 527.41 or newer. The P1000's 391.33 driver is too old: the page and Diagnose both say **Update the NVIDIA driver**, and recognition stays on CPU.

The station logs a name only after the hand is gone, the picture has settled, and a saved photo lines up with the new crop. Otherwise the line stays unrecognized. A red banner, **Recognition model not loaded**, means it will not name anything.

The installer starts the station itself, then waits until http://127.0.0.1:8741/api/health answers, then opens Edge or Chrome. You can close the PowerShell window. The program is `pythonw.exe`, which has no console, so closing that window does not stop it. Logs are `C:\sis\data\logs\app.log` and `C:\sis\data\logs\install.log`. If the page does not open, run:

```text
powershell -ExecutionPolicy Bypass -File C:\sis\scripts\Diagnose.ps1
```

That writes `C:\sis\data\logs\diagnose.txt`.

### If the command prints ERROR

Read the ERROR line. The usual causes:

- PowerShell was not Administrator.
- The PC had no internet for the download or for Python. Connect it and paste the line again. Running it a second time is safe. It does not delete `C:\sis\data`.
- The message says Python was not found and mentions the Microsoft Store. That file is a shortcut, not Python. Run the command again. The installer ignores that shortcut and installs Python 3.12 itself.

## The Quadro P1000

The P1000 is a Pascal GPU (compute capability 6.1) with 4 GB of memory. CUDA 13 cannot run Pascal. `install.ps1` sees the card with `nvidia-smi` and installs `onnxruntime-gpu` 1.22.0, which is built with CUDA 12.8, plus the pip packages that contain the CUDA and cuDNN libraries. You do not install the CUDA toolkit by hand.

The app asks for CUDA first, then DirectML, then OpenVINO, then CPU. Each model session is capped at 2.5 GB of graphics memory so the 4 GB card still has room while the camera is at 4K. If the GPU runtime fails, the same models run on the CPU and the Diagnostics page says CPU.

Fast (the default) is MobileNetV3-Small plus a color descriptor, about 5 ms on CPU for one crop. Accurate is DINOv2-small (about 85 MB, downloaded once). On this build machine it was about 52 ms on CPU and was not more accurate than Fast, so it is not the default. Switch it in Diagnostics if you want it. A GPU timing was not measured here; there is no NVIDIA GPU on the build machine.

U2-Netp background removal is about 175 ms on CPU, so the live path does not use it on CPU. It turns on only when it is actually on a GPU and a probe is under 80 ms.

The palm detector is included in the download (about 4 MB) and is about 5 ms on CPU. An arm coming in from the edge of the picture is also caught, so a hand is not decided from skin color alone.

## After install: webcam, box, first product

1. Plug the webcam into a USB port on the computer itself if you can.
2. Press **Cameras**. Windows lines say `dshow` (DirectShow). Ubuntu lines say `v4l2`.
3. Click the overhead camera. If the picture is the wrong one, try the next number.
4. Pick a size. Auto asks for MJPG 4K, then 1440p, then 1080p. The preview on screen is scaled down. The match uses a crop of the full frame, not the tiny motion image. If the preview stutters, choose 1440 or 1080.
5. Press **Mark box region**. Drag a rectangle on the inside floor of the carton. Leave the flaps outside.
6. Press **Training**, then **New product**. Leave **Place it down** selected. Set the product on the floor, take your hand fully out, and hold still. The line on the picture says `Hand detected, waiting...`, then `Hold still`, then `Captured 12/30` with the exact crop that was stored. Eight photos is the minimum. About twenty is a good set. Press **Finish product**.
7. Use **Hold it up** only when the product cannot sit by itself. The hand is painted out of the crop. Place it down recognizes better, because packing also sees the product with no hand.
8. Press **Test recognition** to see the top matches for the current view.
9. Press **Packing**, then **Start new box**. Put the product in and take your hand out. If the line says unrecognized, the top three names are on the row. One tap assigns that name and keeps the crop.
10. Press **Finish setup** when the camera, the rectangle, and one product are done.

The station does not start when Windows signs in. Double-click **Shipment Image System** on the desktop. That opens Edge. Close the Edge window and the station stops. **Update Shipment Image System** asks for Administrator, stops the app, then updates.

Old sign-in tasks named ShipmentImageSystem, ShipmentImageSystemKiosk, and ShipmentImageSystemUpdateOnce are removed if they are still there.

## Updates

The station checks https://github.com/keberling/shipment-image-system for a new `VERSION` file. When one exists, the page says `Update available: old -> new`.

Press **Install update**, or in PowerShell:

```text
cd C:\sis
powershell -ExecutionPolicy Bypass -File .\update.ps1
```

You can point the update at a different address, or at a zip already on the PC, in that same window. The default address is:

```text
https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip
```

What it does, in order:

1. Stops the station.
2. Copies the database, training photos, and settings into `C:\sis\backups\` with the date in the folder name. It does not delete the live copy.
3. Downloads the public zip (or uses the zip you named). Git is not required.
4. Installs Python packages only when `requirements.txt` changed.
5. Downloads a recognition file only when its checksum does not match. Unchanged files are left in place.
6. Updates the database shape if the new version needs it. If the recognition model changed, saved photos are embedded again. The photos are not deleted.
7. Starts the station and checks that it answers.
8. If that check fails, it puts the previous program back and restores the backup. It prints the old version and the new version either way.

Do not unplug the computer while this is running. Do not delete the `backups` folder unless the station still knows your products and you are short on disk.

## Uninstall

This removes the sign-in tasks. It does not delete photos.

```text
cd C:\sis
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```

To delete the photos too, delete `C:\sis\data` yourself after that.

## Back up by hand

Copy the whole `C:\sis\data` folder to a USB stick. That folder is the database plus every training photo. Putting it back restores what the station has learned.

## Ubuntu 24.04

From the project folder:

```text
./install.sh
```

`./update.sh` uses the same public zip. A local zip is `./update.sh --zip /path/to/shipment-image-system.zip`. The page is `http://127.0.0.1:8741/`. The service is named `sis`.

```text
sudo systemctl status sis
sudo journalctl -u sis -n 50 --no-pager
```

## What was not run on the Quadro

The build machine has no NVIDIA GPU. CPU times in the project notes are measured. The CUDA install command, the 2.5 GB cap, and the fallback to CPU are in the code and the installer. They were not timed on a P1000.
