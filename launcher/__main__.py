"""Top-level launcher entrypoint (`python -m launcher` / `pythonw -m launcher`)."""

from __future__ import annotations

from launcher.gui.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
