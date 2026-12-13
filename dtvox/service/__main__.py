"""Run the service on this machine: python3 -m dtvox.service [--host] [--port]."""
import argparse
import sys

import uvicorn

from .app import create_app


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m dtvox.service")
    parser.add_argument("--host", default="127.0.0.1",
                        help="bind address. Keep 127.0.0.1 unless a TLS proxy sits in front.")
    parser.add_argument("--port", type=int, default=8600)
    args = parser.parse_args(argv)
    # The service writes its own redacted request log.
    uvicorn.run(create_app(), host=args.host, port=args.port, access_log=False,
                log_config=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
