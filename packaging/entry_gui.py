"""PyInstaller entry point for the window.

Frozen builds need a script rather than a console entry point, and the package has to be importable
from the repository root, which the spec sets as `pathex`.
"""
import sys

from quarry.gui import main

if __name__ == "__main__":
    sys.exit(main())
