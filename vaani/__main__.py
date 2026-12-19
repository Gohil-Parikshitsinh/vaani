"""Entry point for `python -m vaani`.

With no subcommand this keeps starting the existing wake-word assistant exactly as
before (`vaani.main.run()`). `python -m vaani dictate [options]` starts the Phase 2
dictation app (`vaani.desktop.app.main`). Any other subcommand prints a usage message
and exits with status 2.
"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:]) if argv is None else list(argv)

    if not argv:
        from . import main as _assistant

        _assistant.run()
        return 0

    subcommand, rest = argv[0], argv[1:]
    if subcommand == "dictate":
        from .desktop.app import main as _dictate_main

        return _dictate_main(rest)

    print(f"usage: python -m vaani [dictate] ...\nunknown subcommand: {subcommand!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
