"""Hide consoles on Windows.

pythonw has no console of its own. A child started with subprocess still gets
one unless CREATE_NO_WINDOW and SW_HIDE are both set. That flash is what the
packing PC saw on every state poll in 0.4.2.
"""

from __future__ import annotations

import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
SW_HIDE = 0
STARTF_USESHOWWINDOW = 0x00000001


def no_window(extra_flags: int = 0) -> dict:
    """Keyword arguments for subprocess.run and subprocess.Popen."""
    if sys.platform != "win32":
        return {}
    info = subprocess.STARTUPINFO()
    info.dwFlags |= STARTF_USESHOWWINDOW
    info.wShowWindow = SW_HIDE
    return {
        "creationflags": CREATE_NO_WINDOW | extra_flags,
        "startupinfo": info,
    }
