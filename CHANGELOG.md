# Changelog

## 0.5.3

- Each log line is written once. Uvicorn was given its own copy of the log file and still forwarded the line to the root logger, and a second startup added another handler.
- When U2-Netp is loaded, the status says it is on and names the provider. The old "not downloaded" sentence was left in place whenever the session started cleanly.

## 0.5.2

- If `onnxruntime-gpu` is installed, the updater always reinstalls the pinned CUDA wheels, including cuDNN 9.10.2.21, even when `nvidia-smi` cannot see the card. A missing GPU no longer leaves cuDNN 9.29 in place.
- When the NVIDIA device is phantom or not present, the installer says to power off fully or reseat the card, and it prints the real `nvidia-smi` error instead of claiming the driver is older than 527.41.
- `onnxruntime` is no longer in `requirements.txt`. The GPU script owns that package and falls back to the CPU build only when the GPU wheels fail. A GPU install must not keep the CPU package beside it, and cuDNN must be 9.10.2.21.
- Updates write `data\logs\update.log`.
- The status pill and `/api/health` say why CUDA was skipped: no nvidia-smi, the GPU is not detected, the driver is too old, or the CUDA probe failed.

## 0.5.1

- GPU install pins `onnxruntime-gpu` 1.22.0 and cuDNN 9.10.2.21. Newer cuDNN 9.29 installs on the Quadro P1000 but every convolution fails and ONNX Runtime silently uses the CPU. The CPU `onnxruntime` package is not left installed next to the GPU build. `preload_dlls()` runs at import. The status pill says GPU, or CPU fallback with the reason, after checking the session's first provider.
- DINOv3 ViT-S/16 is the default embedder when `models/dinov3-vits16.onnx` is present (the installer downloads it and checks the checksum). The DINOv3 license allows commercial use by a small business; the text is in `models/DINOv3-LICENSE.md`. DINOv3 ViT-B/16 is the max-accuracy choice in Model lab. FP32 only.
- Each training shot is also embedded at 90, 180, and 270 degrees. A query scores a product by the best cosine in that gallery.
- The mat is masked out of training shots and of query crops before the embedding. SIFT is no longer an identity check. A barcode or QR can still confirm a labelled box. An unsure line says unrecognized, confirm. Check accuracy runs leave-one-out on the gallery with a 5% false-accept target.
- Text from SigLIP or CLIP only suggests a name. It is not stored as a gallery vector.
- MobileSAM, if the file is present, is considered only on a settled crop and only on CUDA. It is not on the per-frame path.

## 0.5.0

- The installer and updater now refuse to finish unless onnxruntime is exactly 1.22.0. An unchanged requirements file no longer skips that check, which is how 1.18.1 could stay installed.
- CUDA 12 is still selected only when the driver is 527.41 or newer. If the GPU wheel does not install or does not import, the CPU pin is restored and the failure is shown.
- Each frame reports stage times: hands, scene, segment, embed, match, verify, and the whole loop.
- Inventory updates from the camera and from the screen share one lock.
- Model lab lists DINOv2 small/base, CLIP, SigLIP, MobileNet, U2-Netp, FastSAM, and MobileSAM. A file that is not in `models/` is not loaded. Choosing one does not change packing until it loads.
- A text description is stored as a prior only when that model's text tower and vocab are present. Otherwise the product still needs a photo, and an unseen item stays unrecognized.
- Confirming an unsure line adds that crop to the product gallery.
- The bench page is a dark, full-screen layout with a live view, inventory, timeline, session stats, a training ring, health chips, and a command palette.
- The live view is a 1920px JPEG at quality 88 (wider when the screen is), encoded off the camera loop and skipped when the browser is still on the previous frame. Tap the picture for a full-resolution still.
- System health shows the capture size, pixel format, and negotiated fps. Those are also written to the log when the camera opens.
- Webcam controls: autofocus, manual focus, exposure, white balance, and Lock settings. DirectShow/V4L2 only; a driver that ignores a control leaves the previous value.

## 0.4.3

- The state poll no longer starts nvidia-smi. Windows subprocesses are hidden.

## 0.4.2

- Live box inventory: add, remove, put back, move, and cover. Packing CSV.

## 0.4.1

- Desktop launch instead of a sign-in task. Python bitness check no longer breaks the updater.
