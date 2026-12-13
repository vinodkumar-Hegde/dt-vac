"""Manage API tokens.

    python3 -m dtvox.service.tokens add --subject reviewer1 --roles reviewer --faculty '*'
    python3 -m dtvox.service.tokens list
    python3 -m dtvox.service.tokens disable --id 1a2b3c4d

A new token is printed once and cannot be recovered. Only its hash is stored.
"""
import argparse
import json
import sys

from ..voice.store import _inside_git_checkout
from .auth import ROLES, TokenStore
from .config import Settings


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m dtvox.service.tokens",
                                     description=__doc__.split("\n")[0])
    parser.add_argument("--file", default=Settings.from_env().tokens_file)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("--subject", required=True, help="who holds the token, e.g. reviewer1")
    add.add_argument("--roles", required=True, help="comma separated: " + ", ".join(ROLES))
    add.add_argument("--faculty", required=True, help="comma separated faculty ids, or *")
    commands.add_parser("list")
    disable = commands.add_parser("disable")
    disable.add_argument("--id", required=True)
    args = parser.parse_args(argv)
    if _inside_git_checkout(args.file):
        sys.stderr.write("The token file must be outside any Git checkout.\n")
        return 2
    store = TokenStore(args.file)
    try:
        if args.command == "add":
            token, token_id = store.add(args.subject, args.roles.split(","),
                                        args.faculty.split(","))
            print(json.dumps({"id": token_id, "token": token,
                              "note": "Shown once. Store it safely."}, indent=2))
        elif args.command == "list":
            print(json.dumps(store.listing(), indent=2))
        else:
            if not store.disable(args.id):
                sys.stderr.write("No token with that id.\n")
                return 2
            print(json.dumps({"disabled": args.id}))
    except ValueError as error:
        sys.stderr.write(str(error) + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
