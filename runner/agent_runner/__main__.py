"""`python -m agent_runner`: read the configuration and serve the API."""
from __future__ import annotations

import logging
import sys

import uvicorn

from .api import create_app
from .config import ConfigError, load
from .workplace import why_not


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        config = load()
        if reason := why_not(config):
            raise ConfigError(reason)
        app = create_app(config)
    except ConfigError as err:
        print(f"agent-runner: {err}", file=sys.stderr)
        return 2
    uvicorn.run(app, host=config.host, port=config.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
