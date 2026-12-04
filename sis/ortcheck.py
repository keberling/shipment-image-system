"""The station only runs onnxruntime 1.22.0.

A packing PC was found with 1.18.1 still installed. The requirements file
pins 1.22.0, but an update that saw an unchanged requirements file skipped
pip, and the installer treated a successful import as a successful pin.
"""

from __future__ import annotations

PIN = "1.22.0"
CUDNN_PIN = "9.10.2.21"


def pin_ok(version: str | None) -> bool:
    return (version or "") == PIN


def package_version(name: str) -> str:
    import importlib.metadata as metadata

    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return ""


def gpu_pin_problem(gpu_version: str, cpu_version: str, cudnn_version: str) -> str:
    """Empty when a GPU build is allowed to stay. CPU-only installs return empty too."""
    if not gpu_version:
        return ""
    if cpu_version:
        return "CPU onnxruntime is installed next to onnxruntime-gpu. Remove the CPU package."
    if cudnn_version != CUDNN_PIN:
        seen = cudnn_version or "missing"
        return f"nvidia-cudnn-cu12 is {seen}. This GPU needs {CUDNN_PIN}."
    if not pin_ok(gpu_version):
        return f"onnxruntime-gpu is {gpu_version}. This station requires {PIN}."
    return ""


def installed_builds() -> list[tuple[str, str]]:
    import importlib.metadata as metadata

    found: list[tuple[str, str]] = []
    for name in ("onnxruntime-gpu", "onnxruntime", "onnxruntime-directml"):
        try:
            found.append((name, metadata.version(name)))
        except metadata.PackageNotFoundError:
            continue
    return found


def runtime_report() -> dict:
    builds = installed_builds()
    gpu = next((row for row in builds if row[0] == "onnxruntime-gpu"), None)
    cpu = next((row for row in builds if row[0] == "onnxruntime"), None)
    chosen = gpu or cpu or (builds[0] if builds else ("", ""))
    distribution, version = chosen
    providers: list[str] = []
    import_error = ""
    try:
        import onnxruntime as ort

        providers = list(ort.get_available_providers())
        if not version:
            version = str(getattr(ort, "__version__", ""))
    except Exception as exc:
        import_error = str(exc)
    cudnn = package_version("nvidia-cudnn-cu12")
    pin_problem = gpu_pin_problem(gpu[1] if gpu else "", cpu[1] if cpu else "", cudnn)
    ok = (not import_error) and (not pin_problem) and (pin_ok(version) or bool(gpu and pin_ok(gpu[1])))
    if gpu and not pin_ok(gpu[1]):
        ok = False
    if not gpu and not pin_ok(version):
        ok = False
    if import_error:
        message = "onnxruntime failed to import."
        action = "install-cpu" if not gpu else "pin-gpu"
    elif pin_problem:
        message = pin_problem
        action = "pin-gpu"
    elif not gpu and not pin_ok(version):
        seen = version or "missing"
        message = f"onnxruntime is {seen}. This station requires {PIN}."
        action = "install-cpu"
    else:
        message = f"onnxruntime {PIN} is installed."
        action = "ok"
    return {
        "distribution": distribution,
        "version": version,
        "builds": [{"name": name, "version": ver} for name, ver in builds],
        "providers": providers,
        "cuda_wheel": "CUDAExecutionProvider" in providers,
        "cudnn": cudnn,
        "ok": ok,
        "pin": PIN,
        "cudnn_pin": CUDNN_PIN,
        "action": action,
        "message": message,
    }


def main() -> int:
    report = runtime_report()
    print(f"distribution={report['distribution']}")
    print(f"version={report['version']}")
    print("providers=" + ",".join(report["providers"]))
    print(f"cuda_wheel={report['cuda_wheel']}")
    print(f"cudnn={report['cudnn']}")
    print(f"action={report['action']}")
    print(report["message"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
