"""Process entry point: `cd src && python -m main run heartbeat` (the image's ENTRYPOINT)."""

import asyncio
import sys

from runner import cli

if __name__ == "__main__":
    sys.exit(asyncio.run(cli.main(sys.argv[1:])))
