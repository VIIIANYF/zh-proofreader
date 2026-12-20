"""Generate the zhproof application icon (``assets/zhproof.ico``).

Usage::

    python -X utf8 packaging/generate_icon.py
    python -X utf8 packaging/generate_icon.py --output path/to/zhproof.ico

The script only depends on ``zhproof.desktop.icon.save_app_ico``; it puts the
repository root on ``sys.path`` so it can be run directly from any directory.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from zhproof.desktop.icon import save_app_ico  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate the zhproof application icon (.ico).",
    )
    parser.add_argument(
        "--output",
        default=str(REPO_ROOT / "assets" / "zhproof.ico"),
        help="Output .ico path (default: <repo>/assets/zhproof.ico).",
    )
    args = parser.parse_args(argv)

    output = Path(args.output)
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    result = Path(save_app_ico(output))
    print(f"Generated icon: {result}")
    print(f"Size: {result.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
