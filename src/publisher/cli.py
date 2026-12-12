"""Publisher command-line entry point (TZ sections 9.1 and 9.4).

Scaffold: every command is registered with its final name and currently
reports ``not implemented``. Implementations land per TZ section 12 stages;
mode names must stay exactly the fixed TZ section 9.1 enumeration.
"""

from __future__ import annotations

import argparse
import sys

MODES: tuple[str, ...] = (
    "full",
    "dry-run",
    "event",
    "fallback",
    "rollover",
    "telegram-only",
    "facebook-only",
    "feed-only",
    "graphic-only",
)


def _not_implemented(command: str) -> int:
    print(f"publisher {command}: not implemented yet (scaffold)", file=sys.stderr)
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="publisher",
        description="Publisher-SvitloSk-2 command line (modes per TZ section 9.1).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for mode in MODES:
        subparsers.add_parser(mode, help=f"run mode: {mode}")
    subparsers.add_parser("status", help="regenerate status/index.html without publishing")
    state_parser = subparsers.add_parser("state", help="inspect publication state")
    state_subparsers = state_parser.add_subparsers(dest="state_command", required=True)
    state_subparsers.add_parser("dump", help="print current state (no secrets)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "state":
        return _not_implemented(f"state {args.state_command}")
    return _not_implemented(str(args.command))


if __name__ == "__main__":
    raise SystemExit(main())
