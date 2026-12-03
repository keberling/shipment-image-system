"""Windows PowerShell 5.1 must be able to parse every .ps1 file.

5.1 reads a file with no UTF-8 BOM using the ANSI code page. The UTF-8 bytes
of an em dash (E2 80 94) become the characters a-circumflex, euro, and a
right double quote. PowerShell treats that quote as a string terminator, so
install.ps1 then fails before it runs. Keeping these scripts pure ASCII
prevents that, and the PowerShell parser checks the rest of the syntax.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _windows_scripts() -> list[Path]:
    found = []
    for path in ROOT.rglob("*"):
        if ".venv" in path.parts or not path.is_file():
            continue
        if path.suffix.lower() in {".ps1", ".bat", ".cmd"}:
            found.append(path)
    return found


def test_windows_scripts_are_pure_ascii():
    scripts = _windows_scripts()
    assert scripts, "expected install.ps1 and the other Windows scripts"
    offenders = []
    for path in scripts:
        data = path.read_bytes()
        if any(byte > 127 for byte in data):
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, (
        "These files contain bytes above 127. Windows PowerShell 5.1 will "
        "mis-read a BOM-less file and may fail to parse it: " + ", ".join(offenders)
    )


def test_em_dash_bytes_become_a_powershell_quote_on_windows_1252():
    """The exact byte sequence that broke install.ps1 on Windows PowerShell 5.1."""
    decoded = "\u2014".encode("utf-8").decode("cp1252")
    assert "\u201d" in decoded
    assert decoded.encode("cp1252") == b"\xe2\x80\x94"


def test_python_resolver_rejects_store_stub():
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        return
    script = ROOT / "tests" / "test_resolve_python.ps1"
    completed = subprocess.run(
        [pwsh, "-NoProfile", "-File", str(script)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "Python resolution tests passed." in completed.stdout


def test_powershell_parser_accepts_every_script():
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        # The ASCII check above is the 5.1 regression. Parsing needs pwsh.
        return
    script = ROOT / "scripts" / "check-powershell.ps1"
    completed = subprocess.run(
        [pwsh, "-NoProfile", "-File", str(script)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "PARSE" not in completed.stdout or "ERROR" not in completed.stdout
    assert "All Windows scripts parsed." in completed.stdout
