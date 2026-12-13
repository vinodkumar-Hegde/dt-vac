"""python3 -m dtvox.studio [--port 8700]. Loopback only."""
import argparse
import sys

import uvicorn

from .. import log
from .app import create_app


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m dtvox.studio")
    parser.add_argument("--port", type=int, default=8700)
    args = parser.parse_args(argv)
    log.configure("WARNING")
    print("DT-VOX Studio: http://127.0.0.1:%d  (this machine only)" % args.port)
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, access_log=False,
                log_config=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
