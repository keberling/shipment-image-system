"""The station only runs onnxruntime 1.22.0.

A packing PC was found with 1.18.1 still installed. The requirements file
pins 1.22.0, but an update that saw an unchanged requirements file skipped
pip, and the installer treated a successful import as a successful pin.
"""

from __future__ import annotations

PIN = "1.22.0"


def pin_ok(version: str | None) -> bool:
    return (version or "") == PIN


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
    ok = pin_ok(version) and not import_error
    if import_error:
        message = "onnxruntime failed to import."
    elif not pin_ok(version):
        seen = version or "missing"
        message = f"onnxruntime is {seen}. This station requires {PIN}."
    elif gpu and cpu and gpu[1] != cpu[1]:
        message = "Both onnxruntime and onnxruntime-gpu are installed at different versions."
        ok = False
    else:
        message = f"onnxruntime {PIN} is installed."
    return {
        "distribution": distribution,
        "version": version,
        "builds": [{"name": name, "version": ver} for name, ver in builds],
        "providers": providers,
        "cuda_wheel": "CUDAExecutionProvider" in providers,
        "ok": ok,
        "pin": PIN,
        "message": message,
    }


def main() -> int:
    report = runtime_report()
    print(f"distribution={report['distribution']}")
    print(f"version={report['version']}")
    print("providers=" + ",".join(report["providers"]))
    print(f"cuda_wheel={report['cuda_wheel']}")
    print(report["message"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
