"""PyInstaller entry point for the zhproof desktop executable.

PyInstaller runs this script as a top-level module (there is no package
context), so only absolute imports are used here. A windowed build
(``console=False``) may start with ``sys.stdin`` / ``sys.stdout`` /
``sys.stderr`` set to ``None``; route them to ``os.devnull`` before importing
the tray code so logging and third-party libraries never fail on a missing
stream.
"""

from __future__ import annotations

import os
import sys


def _ensure_standard_streams() -> None:
    """Make ``sys.stdin`` / ``sys.stdout`` / ``sys.stderr`` usable when frozen."""
    for name, mode in (("stdin", "r"), ("stdout", "w"), ("stderr", "w")):
        stream = getattr(sys, name, None)
        if stream is not None:
            continue
        try:
            setattr(sys, name, open(os.devnull, mode, encoding="utf-8"))
        except OSError:
            # Keep going even if the fallback fails: the tray still works
            # without stdio and tray.main() protects the streams as well.
            pass


_ensure_standard_streams()

from zhproof.desktop.tray import main  # noqa: E402  (must follow stream setup)


if __name__ == "__main__":
    raise SystemExit(main())
