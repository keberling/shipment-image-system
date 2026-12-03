"""python -m sis"""

from __future__ import annotations

import uvicorn

from sis.config import Settings


def main() -> None:
    settings = Settings.from_env()
    uvicorn.run(
        "sis.api:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
