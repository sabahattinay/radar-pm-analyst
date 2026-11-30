"""Double-click / shortcut entry point (pythonw: no console window)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from preflight.launcher import main  # noqa: E402

sys.exit(main())
