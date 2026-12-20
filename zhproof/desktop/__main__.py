"""``python -m zhproof.desktop`` 入口。"""

from __future__ import annotations

from .tray import main

if __name__ == "__main__":
    raise SystemExit(main())
