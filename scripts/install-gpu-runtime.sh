#!/usr/bin/env bash
# Same choice as Install-GpuRuntime.ps1. CUDA 12 pin for Pascal. No toolkit.
install_gpu_runtime() {
  local py="$1"
  if ! command -v nvidia-smi >/dev/null 2>&1; then
    echo "No nvidia-smi. Recognition stays on CPU."
    return 0
  fi
  local line
  line=$(nvidia-smi --query-gpu=name,compute_cap,memory.total --format=csv,noheader 2>/dev/null | head -1 || true)
  if [[ -z "$line" ]]; then
    echo "nvidia-smi did not list a GPU. Recognition stays on CPU."
    return 0
  fi
  echo "NVIDIA GPU: $line"
  echo "Installing ONNX Runtime for CUDA 12 (Pascal / Quadro P1000 needs this; CUDA 13 dropped it)."
  "$py" -m pip uninstall -y onnxruntime onnxruntime-gpu onnxruntime-directml >/dev/null 2>&1 || true
  if ! "$py" -m pip install \
      "onnxruntime-gpu==1.22.0" \
      nvidia-cuda-runtime-cu12 \
      nvidia-cublas-cu12 \
      nvidia-cudnn-cu12 \
      nvidia-cuda-nvrtc-cu12 \
      nvidia-cufft-cu12 \
      nvidia-curand-cu12; then
    echo "The GPU runtime did not install. Restoring the CPU runtime."
    "$py" -m pip install "onnxruntime==1.22.0" || true
  fi
}
