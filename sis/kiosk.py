"""Open the full-screen browser once the station answers.

Run with pythonw so it has no console of its own:

    pythonw -m sis.kiosk

Create data/kiosk.off to leave the browser closed.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from sis.config import Settings
from sis.logsetup import configure_logging
from sis.procutil import no_window


def health_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read(200).decode("utf-8", "replace")
        return '"ok": true' in body or '"ok":true' in body
    except Exception:
        return False


def wait_for_health(url: str, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if health_ok(url):
            return True
        time.sleep(0.5)
    return False


def browser_command(url: str) -> list[str] | None:
    if not sys.platform.startswith("win"):
        return None
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    for path in candidates:
        if not path.is_file():
            continue
        if "msedge" in path.name.lower():
            return [str(path), "--kiosk", url, "--edge-kiosk-type=fullscreen", "--no-first-run"]
        return [str(path), f"--app={url}", "--kiosk", "--no-first-run", "--disable-session-crashed-bubble"]
    return None


def spawn_browser(command: list[str]) -> subprocess.Popen:
    extra = 0
    if sys.platform.startswith("win"):
        extra = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    return subprocess.Popen(command, close_fds=True, **no_window(extra))


def main() -> int:
    settings = Settings.from_env()
    configure_logging(settings.data_dir, "kiosk")
    log = logging.getLogger("sis.kiosk")
    off = settings.data_dir / "kiosk.off"
    url = f"http://{settings.host}:{settings.port}/"
    health = url + "api/health"
    if off.is_file():
        log.info("data/kiosk.off is present. Not opening the browser.")
        return 0
    log.info("waiting for %s", health)
    if not wait_for_health(health, timeout=180):
        log.error("The station did not answer %s. Not opening the browser.", health)
        return 1
    while True:
        if off.is_file():
            log.info("data/kiosk.off is present. Leaving the browser closed.")
            return 0
        command = browser_command(url)
        if not command:
            log.error("Neither Microsoft Edge nor Google Chrome was found. The page is %s", url)
            return 1
        log.info("opening %s", command[0])
        try:
            proc = spawn_browser(command)
            proc.wait()
        except Exception:
            log.exception("the browser did not stay open")
            return 1
        time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())
