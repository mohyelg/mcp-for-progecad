"""Command line entry point. With no arguments it is the stdio MCP server."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from . import __version__

EXIT_NOT_CONFIRMED = 3


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if sys.stdin and sys.stdin.isatty():
        try:
            return input(f"{question} [y/N] ").strip().lower() in {"y", "yes", "s", "si", "sì"}
        except EOFError:  # the Windows NUL device claims to be a terminal
            print()
    print("Not changed: confirmation is needed. Ask the user, then run the same command with --yes.")
    return False


def _typelib(action: str, assume_yes: bool, dry_run: bool, **kwargs: Any) -> int:
    from . import typelib

    try:
        st = typelib.status(**kwargs)
        print(f"progeCAD library : {st['dll']}")
        print(f"Library id       : {st['libid']} v{st['version']}")
        print(f"Current user     : {st['user_path'] or 'not registered'}")
        print(f"All users        : {st['machine_path'] or 'not registered'}")
        if action == "register":
            if st["registered"]:
                print("Already registered. Nothing to do.")
                return 0
            question = "Register this library for the current Windows user (HKCU, no administrator rights)?"
        else:
            if not st["user_path"]:
                print("No registration for the current user. Nothing to do.")
                return 0
            question = "Remove the current user's registration? progeCAD automation may stop working."
        if dry_run:
            print(f"Dry run: would {action}. Nothing was changed.")
            return 0
        if not _confirm(question, assume_yes):
            return EXIT_NOT_CONFIRMED
        getattr(typelib, action)(**kwargs)
    except typelib.TypeLibError as exc:
        print(f"Failed: {exc}")
        return 1
    print("Registered. Undo with: progecad-mcp unregister-typelib" if action == "register" else "Registration removed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="progecad-mcp", description="Unofficial MCP server for progeCAD Professional. "
                                "Without a command it runs the stdio server, which is what an MCP client starts.")
    p.add_argument("--version", action="version", version=f"progecad-mcp {__version__}")
    p.add_argument("--doctor", action="store_true", help="same as the 'doctor' command")
    p.add_argument("--json", action="store_true", help="machine-readable doctor output")
    sub = p.add_subparsers(dest="command", metavar="command")
    sub.add_parser("serve", help="run the stdio MCP server (default)")
    d = sub.add_parser("doctor", help="read-only check of this PC")
    d.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    for name, text in (("register-typelib", "register progeCAD's own automation library for the current user"),
                       ("unregister-typelib", "remove that per-user registration")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--yes", action="store_true", help="the user has already agreed; do not prompt")
        s.add_argument("--dry-run", action="store_true", help="show what would happen and change nothing")
    sub.add_parser("validate", add_help=False, help="test every tool on a disposable drawing and calibrate the adapter profile")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["validate"]:
        from .validate_live import main as validate

        return validate(argv[1:])
    args = build_parser().parse_args(argv)
    if args.doctor or args.command == "doctor":
        from .doctor import main as doctor

        return doctor(as_json=args.json)
    if args.command in ("register-typelib", "unregister-typelib"):
        return _typelib(args.command.split("-")[0], args.yes, args.dry_run)
    from .server import main as serve

    serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
